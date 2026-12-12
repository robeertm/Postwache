#!/usr/bin/env python3
"""Target „EV tracker": read the invoice mails, hand the sessions on.

The Postwache already reads the owner's mailbox. This module lets it look for
the monthly invoices of charging providers, read the PDF with the readers of
`rechnung.py` and send the sessions to an EV tracker's invoice import
(`POST <address>/api/import/charging-invoice`, schema version 1, see the
tracker's `docs/charging-invoice-import.md`).

🔑 THREE THINGS THAT ARE EASY TO GET WRONG, AND HOW THEY ARE HANDLED

1. READ-ONLY, ALL THE WAY. The mailbox is opened with `schreiben=False` (every
   folder with EXAMINE, every part with BODY.PEEK). Looking at an invoice marks
   nothing read, moves nothing, deletes nothing. `anhaenge_lesen()` and
   `anhang_peek()` are the whole attachment access; they are used here and are
   deliberately NOT behind the reading door for outside programs
   (`lesezugang.py`): an attachment is more than a subject line.

2. NO TIME WINDOW. The reading door answers „the last N days, at most M hits"
   out of the watchman's own notebook — fast, and blind to everything the
   watchman never saw. An import needs the opposite: ALL invoices of a sender.
   So this path asks the server itself (`SEARCH FROM`) in every folder, page by
   page, with no date limit. The first run is a review of everything that is
   there (`ruecklick`), later runs ask only for mail since the last good run.

3. REPEATING IS HARMLESS. Every invoice is identified by provider + the SHA-256
   of its number (`rechnung.nummer_hash`). The notebook `rechnungen.json` knows
   which invoices went out in which mode, and the tracker itself answers
   `duplicate` for one it has. A dry run (`trockenlauf`, the default) sends with
   `dry_run` and writes nothing at the tracker; only a REAL run counts as done
   for real.

🔴 THE TOKEN: it is the key to the tracker's import. It lives in its own file
(`rechnungsziel_token`, 0600, never in the settings file), the page gets only
„set: yes/no", it goes into one HTTP header and nowhere else — not into a log,
not into an argument list, not into an error text.

🔴 THE MAIL AND THE PDF ARE FOREIGN TEXT. Nothing in them is ever followed as an
instruction. Only the fields of the schema leave this module, as numbers,
times and short identifiers; the sender patterns and the provider names are the
owner's private configuration, never part of the program.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

try:
    import postwache as W
except Exception:          # pragma: no cover
    W = None
try:
    import klient as KL
except Exception:          # pragma: no cover
    KL = None
import rechnung as R

DATEI = "rechnungsziel.json"            # settings (no secret in it)
TOKEN_DATEI = "rechnungsziel_token"     # the tracker's token, 0600
HEFT = "rechnungen.json"                # which invoice went out, in which mode
STAND = "rechnungsziel_stand.json"      # the last run, for the page
PFAD = "/api/import/charging-invoice"
SEITE = 40                              # mails looked at per page of a folder
ZEIT_BUDGET = 8 * 60                    # seconds one run may take; the rest next beat
ANTWORT_MAX = 1024 * 1024               # largest answer read from the tracker
HEFT_MAX = 5000                         # entries kept in the notebook
PAUSE = 0.4                             # seconds between two invoices handed to the tracker
KEINE_ORDNER = ("papierkorb", "spam", "entwuerfe")      # roles never searched
STANDARD_DATEI = r"rechnung|invoice|inv_|bill"
MONATE_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_SCHLOSS = threading.Lock()             # guards the files below
_LAUF_SCHLOSS = threading.Lock()        # one run at a time
_LAUF = {"faden": None, "seit": 0.0, "art": ""}


# ── Files ─────────────────────────────────────────────────────────────────────
def _pfad(name: str) -> str:
    return os.path.join(W.STATE, name)


def _lesen(name: str, vorgabe):
    try:
        with open(_pfad(name), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return vorgabe


def _schreiben(name: str, daten, modus: int = 0o600) -> None:
    ziel = _pfad(name)
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    tmp = ziel + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modus)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        if isinstance(daten, str):
            fh.write(daten)
        else:
            json.dump(daten, fh, ensure_ascii=False, indent=1)
    try:                                  # same owner as the state folder (see lesezugang)
        if os.geteuid() == 0:
            st = os.stat(os.path.dirname(ziel))
            os.chown(tmp, st.st_uid, st.st_gid)
    except (OSError, AttributeError):
        pass
    os.replace(tmp, ziel)


# ── Settings ──────────────────────────────────────────────────────────────────
STANDARD = {"aktiv": False, "adresse": "", "trockenlauf": True, "alle_min": 60,
            "ruecklick_offen": False, "regeln": []}

_ABSENDER = re.compile(r"[A-Za-z0-9@._-]{3,80}")


def _regel_sauber(r) -> dict | None:
    """One sender rule, cleaned — or None when it cannot be used.

    `absender` is a substring the server searches in the From line: it goes into
    an IMAP command, so only a small, safe alphabet is let through. `anbieter`
    is the provider name as the tracker should show it; `leser` pins a layout
    (empty = try all); `ordner` limits the folders (as shown on the page);
    `datei` is a pattern for the attachment's file name; `fahrzeug` is the
    tracker's car id new charges belong to; `nur_trocken` keeps THIS rule on dry
    runs even when the setting is switched to real (a new layout is looked at
    first, the others keep going)."""
    if not isinstance(r, dict):
        return None
    absender = str(r.get("absender") or "").strip()
    anbieter = " ".join(str(r.get("anbieter") or "").split())[:64]
    if not _ABSENDER.fullmatch(absender) or not anbieter:
        return None
    leser = str(r.get("leser") or "").strip()
    if leser and leser not in R.LESER:
        return None
    ordner = [str(o)[:200] for o in (r.get("ordner") or []) if isinstance(o, str) and o.strip()
              and not re.search(r"[\x00-\x1f\"\\]", o)][:20]
    datei = str(r.get("datei") or "").strip()[:80] or STANDARD_DATEI
    try:
        re.compile(datei)
    except re.error:
        return None
    raus = {"absender": absender.lower(), "anbieter": anbieter, "leser": leser,
            "ordner": ordner, "datei": datei}
    if r.get("nur_trocken"):
        raus["nur_trocken"] = True
    try:
        f = int(r.get("fahrzeug"))
        if 1 <= f <= 9999:
            raus["fahrzeug"] = f
    except (TypeError, ValueError):
        pass
    return raus


def konfig() -> dict:
    k = dict(STANDARD)
    gelesen = _lesen(DATEI, {})
    if isinstance(gelesen, dict):
        for name in STANDARD:
            if name in gelesen:
                k[name] = gelesen[name]
    k["regeln"] = [x for x in (_regel_sauber(r) for r in (k.get("regeln") or [])) if x][:20]
    try:
        k["alle_min"] = max(15, min(1440, int(k.get("alle_min") or 60)))
    except (TypeError, ValueError):
        k["alle_min"] = 60
    k["aktiv"] = bool(k.get("aktiv"))
    k["trockenlauf"] = bool(k.get("trockenlauf", True))
    k["ruecklick_offen"] = bool(k.get("ruecklick_offen"))
    k["adresse"] = str(k.get("adresse") or "")
    return k


def token() -> str:
    """The tracker's token: the environment wins (a container secret), then the
    file. Never handed to the page, never logged."""
    t = os.environ.get("POSTWACHE_RECHNUNGSZIEL_TOKEN") or ""
    if not t:
        try:
            with open(_pfad(TOKEN_DATEI), encoding="utf-8") as fh:
                t = fh.read()
        except OSError:
            t = ""
    return t.strip()


def im_container() -> bool:
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def adresse_pruefen(adresse: str) -> tuple:
    """(clean base address, reason) — reason empty means fine.

    The token travels to this address, so HTTPS is required. Exceptions, as for
    DocuSort: this machine itself, and a name without a dot when we run in a
    container (a service of the same compose file). The path of the import may
    be pasted along; it is cut off, the module adds it itself."""
    a = (adresse or "").strip().rstrip("/")
    if a.endswith(PFAD):
        a = a[:-len(PFAD)].rstrip("/")
    a = a.split("?")[0].split("#")[0]
    if not a:
        return "", ""
    if re.search(r"[\s\x00-\x1f\"'<>\\]", a) or len(a) > 200:
        return "", "adresse_form"
    if a.startswith("https://"):
        wirt = a[8:].split("/")[0]
        return (a, "") if wirt and "@" not in wirt else ("", "adresse_form")
    if not a.startswith("http://"):
        return "", "adresse_https"
    wirt = a[7:].split("/")[0]
    if "@" in wirt:
        return "", "adresse_form"
    ohne_tor = wirt.rsplit(":", 1)[0] if wirt.count(":") == 1 else wirt
    ohne_tor = ohne_tor.strip("[]").lower()
    if ohne_tor in ("localhost", "127.0.0.1", "::1"):
        return a, ""
    if "." not in ohne_tor and ":" not in ohne_tor and im_container():
        return a, ""
    return "", "adresse_https"


def speichern(d: dict) -> dict:
    """Change the settings. Only the keys present change. `token` (non-empty)
    replaces the token, `token_loeschen` removes it. Answers {"ok", "code"}."""
    k = konfig()
    with _SCHLOSS:
        if "adresse" in d:
            a, grund = adresse_pruefen(str(d.get("adresse") or ""))
            if grund:
                return {"ok": False, "code": grund}
            k["adresse"] = a
        for name in ("aktiv", "trockenlauf"):
            if name in d:
                k[name] = bool(d[name])
        if "alle_min" in d:
            try:
                k["alle_min"] = max(15, min(1440, int(d["alle_min"])))
            except (TypeError, ValueError):
                return {"ok": False, "code": "zahl"}
        if "regeln" in d:
            if not isinstance(d["regeln"], list):
                return {"ok": False, "code": "regeln"}
            # The page edits sender, provider, layout and car only; folders, the
            # file-name pattern and the dry-run-only mark of a rule it knows by
            # sender stay as they were.
            alt = {r["absender"]: r for r in k["regeln"]}
            neu = []
            for r in d["regeln"][:20]:
                if isinstance(r, dict):
                    vorher = alt.get(str(r.get("absender") or "").strip().lower(), {})
                    r = dict({n: vorher[n] for n in ("ordner", "datei", "nur_trocken") if n in vorher}, **r)
                neu.append(_regel_sauber(r))
            if any(x is None for x in neu):
                return {"ok": False, "code": "regel"}
            k["regeln"] = neu
        wort = str(d.get("token") or "").strip()
        if wort:
            if len(wort) > 300 or re.search(r"[^\x21-\x7e]", wort):
                return {"ok": False, "code": "token_form"}
            _schreiben(TOKEN_DATEI, wort + "\n")
        if d.get("token_loeschen"):
            try:
                os.remove(_pfad(TOKEN_DATEI))
            except OSError:
                pass
        _schreiben(DATEI, {n: k[n] for n in STANDARD})
    return {"ok": True, "code": "gespeichert"}


# ── The notebook of invoices ──────────────────────────────────────────────────
def _heft() -> dict:
    h = _lesen(HEFT, {})
    if not isinstance(h, dict):
        h = {}
    h.setdefault("rechnungen", {})
    h.setdefault("anhaenge", {})
    return h


def _heft_sichern(h: dict) -> None:
    for name in ("rechnungen", "anhaenge"):
        d = h[name]
        if len(d) > HEFT_MAX:
            alt = sorted(d.items(), key=lambda kv: kv[1].get("zeit", ""))
            h[name] = dict(alt[len(d) - HEFT_MAX:])
    _schreiben(HEFT, h)


def rechnungs_schluessel(anbieter: str, number_sha256: str) -> str:
    return "%s|%s" % (" ".join(anbieter.lower().split()), number_sha256)


def zaehlung() -> dict:
    """{provider: {year: {"rechnungen", "posten", "summe", "kwh"}}} out of the
    notebook — the plausibility check against the tracker's charges. Only
    invoices that were READ count, whether or not they were sent."""
    raus: dict = {}
    for e in _heft()["rechnungen"].values():
        if not e.get("gelesen"):
            continue
        z = raus.setdefault(e.get("anbieter") or "?", {}).setdefault(
            e.get("jahr") or "?", {"rechnungen": 0, "posten": 0, "summe": 0.0, "kwh": 0.0})
        z["rechnungen"] += 1
        z["posten"] += int(e.get("posten") or 0)
        z["summe"] = round(z["summe"] + float(e.get("summe") or 0), 2)
        z["kwh"] = round(z["kwh"] + float(e.get("kwh") or 0), 3)
    return raus


# ── Reading the mailbox: attachments, PEEK only ───────────────────────────────
def anhaenge_lesen(k, ordner: str, uid: int) -> list:
    """The attachments of ONE mail: [{"teil", "name", "bytes", "typ", "kodierung"}].

    Asks only for the mail's blueprint (BODYSTRUCTURE). No byte of an attachment
    is fetched, nothing is flagged, nothing is moved: `k` must be a read-only
    connection (`Briefkasten(zug, schreiben=False)`)."""
    k.waehle(ordner)
    struct = k.strukturen([uid]).get(uid)
    return _anhang_liste(struct)


def _anhang_liste(struct) -> list:
    raus = []
    for a in (W.anhaenge_der_mail(struct) if struct else []):
        raus.append({"teil": a["t"], "name": a["n"], "bytes": int(a.get("b") or 0),
                     "typ": a.get("m") or "", "kodierung": a.get("k") or ""})
    return raus


def anhang_peek(k, ordner: str, uid: int, teil: str, kodierung: str, hoechstens: int = R.PDF_MAX) -> bytes:
    """ONE attachment's bytes through `BODY.PEEK[<teil>]`. Too large = nothing."""
    if not re.fullmatch(r"\d+(\.\d+)*", str(teil or "")):
        return b""
    k.waehle(ordner)
    roh = k.teil_holen(uid, str(teil), kodierung)
    return roh if 0 < len(roh) <= hoechstens else b""


def _imap_datum(d: datetime) -> str:
    return "%02d-%s-%04d" % (d.day, MONATE_EN[d.month - 1], d.year)


def _ordner_der_regel(k, regel: dict) -> tuple:
    """([server folder names], [display names that do not exist])."""
    baum = [o for o in k.baum() if o.get("waehlbar")]
    if regel.get("ordner"):
        nach_pfad = {o["pfad"]: o["name"] for o in baum}
        da = [nach_pfad[p] for p in regel["ordner"] if p in nach_pfad]
        fehlt = [p for p in regel["ordner"] if p not in nach_pfad]
        return da, fehlt
    return [o["name"] for o in baum if o.get("rolle") not in KEINE_ORDNER], []


def finden(k, regel: dict, seit: datetime | None, fertig=None):
    """Every attachment of a mail from the sender, page by page, newest first.

    A generator of (folder, uid, message id, attachment dict). No time window:
    with `seit=None` everything the server holds is walked; `seit` only narrows
    the SEARCH on the server. `fertig` (a callable) may stop it between pages."""
    muster = re.compile(regel["datei"], re.I)
    ordner, _ = _ordner_der_regel(k, regel)
    such = b'FROM "' + regel["absender"].encode("ascii") + b'"'
    if seit is not None:
        such += b" SINCE " + _imap_datum(seit).encode("ascii")
    for o in ordner:
        try:
            k.waehle(o)
            uids = sorted(k._suchen([such]), reverse=True)
        except Exception as e:                                  # noqa: BLE001
            W.log("Rechnungsziel: Ordner nicht lesbar: %s" % type(e).__name__)
            continue
        for i in range(0, len(uids), SEITE):
            if fertig is not None and fertig():
                return
            seite = uids[i:i + SEITE]
            try:
                k.waehle(o)
                koepfe = k.koepfe(seite, nur_kopf=True)
                strukturen = k.strukturen(seite)
            except Exception as e:                              # noqa: BLE001
                W.log("Rechnungsziel: Seite nicht lesbar: %s" % type(e).__name__)
                continue
            for uid in seite:
                mid = ((koepfe.get(uid) or {}).get("message_id") or "").strip()
                for a in _anhang_liste(strukturen.get(uid)):
                    if (a["name"].lower().endswith(".pdf") or "pdf" in a["typ"]) \
                            and muster.search(a["name"]) and 0 < a["bytes"] <= R.PDF_MAX * 1.4:
                        yield o, uid, mid, a


# ── The tracker ───────────────────────────────────────────────────────────────
def _post(basis: str, tok: str, dok: dict, trocken: bool) -> tuple:
    """(HTTP code, answer dict). Code 0 = no answer at all. The token goes into
    one header and nowhere else."""
    # 🔑 Keys that start with an underscore are the reader's notes for the
    #    protocol (e.g. skipped empty lines): the schema has no place for them.
    koerper = {n: v for n, v in dok.items() if not str(n).startswith("_")}
    if trocken:
        koerper["dry_run"] = True
    daten = json.dumps(koerper, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        basis + PFAD + ("?dry_run=1" if trocken else ""), data=daten, method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok,
                 "User-Agent": "Postwache-invoice-hand-over"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code, roh = r.status, r.read(ANTWORT_MAX)
    except urllib.error.HTTPError as e:
        code, roh = e.code, e.read(ANTWORT_MAX)
    except Exception:                                           # noqa: BLE001
        return 0, {}
    try:
        antwort = json.loads(roh.decode("utf-8", "replace"))
    except ValueError:
        antwort = {}
    return code, (antwort if isinstance(antwort, dict) else {})


def _probe_dokument() -> dict:
    return {"schema_version": 1, "provider": "Postwache check",
            "invoice": {"number_sha256": hashlib.sha256(b"postwache-connection-check").hexdigest(),
                        "period": {"from": "2000-01-01", "to": "2000-01-31"}},
            "items": []}


def verbindung_pruefen() -> dict:
    """The button „check connection": one dry run with an EMPTY invoice. Nothing
    is written at the tracker; the answer says whether address, token and the
    import itself work. {"ok", "code", "http"}; `code` is a key for the page."""
    k = konfig()
    if not k["adresse"]:
        return {"ok": False, "code": "keine_adresse", "http": 0}
    tok = token()
    if not tok:
        return {"ok": False, "code": "kein_token", "http": 0}
    code, antwort = _post(k["adresse"], tok, _probe_dokument(), True)
    if code == 200 and antwort.get("ok") and antwort.get("result") == "dry_run":
        ergebnis = {"ok": True, "code": "verbindung_gut", "http": 200}
    else:
        ergebnis = {"ok": False, "http": code, "code": {
            0: "nicht_erreichbar", 401: "token_abgelehnt", 404: "import_aus", 429: "zu_viele",
            503: "einrichtung", 422: "waehrung", 400: "antwort_seltsam"}.get(code, "antwort_seltsam")}
    _stand_schreiben({"zeit": _jetzt(), "art": "pruefen", "ok": ergebnis["ok"],
                      "code": ergebnis["code"], "http": code}, nur_pruefung=True)
    return ergebnis


# ── The run ───────────────────────────────────────────────────────────────────
def _jetzt() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _stand_schreiben(neu: dict, nur_pruefung: bool = False) -> None:
    alt = _lesen(STAND, {})
    if not isinstance(alt, dict):
        alt = {}
    if nur_pruefung:
        alt["pruefung"] = neu
    else:
        alt["lauf"] = neu
    with _SCHLOSS:
        _schreiben(STAND, alt)


def stand() -> dict:
    s = _lesen(STAND, {})
    return s if isinstance(s, dict) else {}


def laeuft() -> bool:
    f = _LAUF["faden"]
    return bool(f is not None and f.is_alive())


def _fertig_fuer(eintrag: dict, trocken: bool, ohne_senden: bool) -> bool:
    """Is this invoice done for the mode of this run?"""
    if not eintrag:
        return False
    if ohne_senden:
        return bool(eintrag.get("gelesen"))
    if eintrag.get("art") in ("echt", "leer"):
        return True
    return bool(trocken and eintrag.get("art") == "trocken")


def durchlauf(art: str = "neu", trocken: bool | None = None, ohne_senden: bool = False,
              budget: int = ZEIT_BUDGET) -> dict:
    """One run over every rule. `art`: „neu" (since the last good run) or
    „ruecklick" (everything, no time window). `trocken=None` takes the setting.
    `ohne_senden=True` only reads and counts — the tracker is not contacted.

    Never raises for a mailbox or tracker problem: the answer says what
    happened, and the page shows it."""
    k = konfig()
    trocken = k["trockenlauf"] if trocken is None else bool(trocken)
    s = {"zeit": _jetzt(), "art": art, "trocken": trocken, "ok": True, "code": "",
         "mails": 0, "gelesen": 0, "gesendet": 0, "doppelt": 0, "leer": 0, "uebersprungen": 0, "fehler": 0,
         "bekannt": 0, "unvollstaendig": False, "fehlerarten": {},
         "ergebnis": {}, "zaehl": {"accepted": 0, "changed": 0, "duplicate": 0, "unmatched": 0}}
    if not _LAUF_SCHLOSS.acquire(blocking=False):
        s.update(ok=False, code="laeuft_schon")
        return s
    try:
        return _durchlauf(k, s, art, trocken, ohne_senden, budget)
    finally:
        _LAUF_SCHLOSS.release()


def _durchlauf(k: dict, s: dict, art: str, trocken: bool, ohne_senden: bool, budget: int) -> dict:
    if not k["regeln"]:
        s.update(ok=False, code="keine_regeln")
        return s
    tok = token()
    if not ohne_senden:
        if not k["adresse"]:
            s.update(ok=False, code="keine_adresse")
            return s
        if not tok:
            s.update(ok=False, code="kein_token")
            return s
    if W is None or KL is None:
        s.update(ok=False, code="kein_waechter")
        return s
    anfang = time.time()
    heft = _heft()
    letzter = _lesen(STAND, {}).get("gut") or ""
    seit = None
    if art != "ruecklick" and letzter:
        try:
            seit = datetime.fromisoformat(letzter) - timedelta(days=3)
        except ValueError:
            seit = None
    abbruch = {"grund": ""}

    def fertig() -> bool:
        if time.time() - anfang > budget:
            abbruch["grund"] = "zeit"
        return bool(abbruch["grund"])

    pfs = [p for p in W.postfaecher() if p.get("aktiv", True)]
    for pf in pfs:
        zug = KL._zugang(pf["id"])
        if not zug:
            continue
        try:
            # 🔴 Its own connection that CANNOT write: EXAMINE, BODY.PEEK.
            with KL.Briefkasten(zug, schreiben=False) as kasten:
                for regel in k["regeln"]:
                    _regel_lauf(kasten, regel, k, tok, heft, s, seit, trocken, ohne_senden, fertig, abbruch)
                    if abbruch["grund"]:
                        break
        except Exception as e:                                  # noqa: BLE001
            W.log("Rechnungsziel: Postfach nicht lesbar: %s" % type(e).__name__)
            s.update(ok=False, code="postfach")
        if abbruch["grund"]:
            break
    if abbruch["grund"] == "zeit":
        s["unvollstaendig"] = True
    elif abbruch["grund"]:
        s.update(ok=False, code=abbruch["grund"])
    _heft_sichern(heft)
    # 🔑 A good run is one that was not cut short and had no hard error. Only
    #    then the next run may ask for „since this one".
    stand_neu = dict(s)
    alt = _lesen(STAND, {})
    gut = alt.get("gut") if isinstance(alt, dict) else ""
    if s["ok"] and not s["unvollstaendig"] and not ohne_senden:
        gut = anfang_zeit(anfang)
        if art == "ruecklick":
            c = konfig()
            if c["ruecklick_offen"]:
                with _SCHLOSS:
                    c["ruecklick_offen"] = False
                    _schreiben(DATEI, {n: c[n] for n in STANDARD})
    with _SCHLOSS:
        neu = alt if isinstance(alt, dict) else {}
        neu["lauf"], neu["gut"] = stand_neu, gut
        if not ohne_senden:
            neu["folge"], neu["dauerfehler"] = _dauerfehler(neu.get("folge"), heft, s)
        _schreiben(STAND, neu)
    W.log("Rechnungsziel: Lauf %s%s: %d Anhaenge gelesen, %d gesendet, %d doppelt, %d leere Zeilen uebersprungen, %d Fehler"
          % (art, " (trocken)" if trocken else "", s["gelesen"], s["gesendet"], s["doppelt"], s["uebersprungen"], s["fehler"]))
    return s


# ── Self-healing, and the one case that is worth a note ───────────────────────
# A failure heals itself by repeating: a hard stop (tracker not reachable, token
# refused …) is asked again at the next beat; a single unreadable or refused
# invoice is tried again after a day. Nobody is told about THAT. A note for the
# night report is only for what does not go away: the same hard stop in every
# run for DAUER_STUNDEN hours (and at least DAUER_LAEUFE runs), or an invoice
# that has failed for DAUER_TAGE days.
DAUER_STUNDEN = 6
DAUER_LAEUFE = 3
DAUER_TAGE = 3
KEIN_FEHLER = ("laeuft_schon", "keine_regeln", "keine_adresse", "kein_token", "kein_waechter")


def _alter_h(iso: str) -> float:
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(iso)).total_seconds() / 3600.0
    except (TypeError, ValueError):
        return 0.0


def _dauerfehler(folge, heft: dict, s: dict) -> tuple:
    """(new `folge`, `dauerfehler` or None) after one run.

    `folge` counts how often in a row the run stopped with the same code and
    since when. `dauerfehler` = {"seit", "arten": {code: number}, "tage"}."""
    folge = folge if isinstance(folge, dict) else {}
    code = "" if s.get("ok") else str(s.get("code") or "sonst")
    if code in KEIN_FEHLER:
        code = ""
    if not code:
        folge = {}
    elif folge.get("code") == code:
        folge = {"code": code, "seit": folge.get("seit") or s["zeit"], "n": int(folge.get("n") or 0) + 1}
    else:
        folge = {"code": code, "seit": s["zeit"], "n": 1}
    arten, aelteste = {}, ""
    if folge and folge["n"] >= DAUER_LAEUFE and _alter_h(folge["seit"]) >= DAUER_STUNDEN:
        arten[folge["code"]] = folge["n"]
        aelteste = folge["seit"]
    for a in heft["anhaenge"].values():
        if a.get("fehler") and _alter_h(a.get("erst") or "") >= DAUER_TAGE * 24:
            arten[a["fehler"]] = arten.get(a["fehler"], 0) + 1
            aelteste = min(aelteste or a["erst"], a["erst"])
    if not arten:
        return folge, None
    return folge, {"seit": aelteste, "arten": arten, "tage": int(_alter_h(aelteste) // 24)}


def anfang_zeit(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _regel_lauf(kasten, regel, k, tok, heft, s, seit, trocken_lauf, ohne_senden, fertig, abbruch) -> None:
    trocken = trocken_lauf or bool(regel.get("nur_trocken"))
    _, fehlt = _ordner_der_regel(kasten, regel)
    if fehlt:
        s["fehlerarten"]["ordner_fehlt"] = s["fehlerarten"].get("ordner_fehlt", 0) + len(fehlt)
    for ordner, uid, mid, a in finden(kasten, regel, seit, fertig):
        s["mails"] += 1
        akey = "%s#%s" % (mid or "%s/%d" % (ordner, uid), a["teil"])
        alt = heft["anhaenge"].get(akey)
        if alt and alt.get("schluessel") and _fertig_fuer(heft["rechnungen"].get(alt["schluessel"]), trocken, ohne_senden):
            s["bekannt"] += 1
            continue
        if alt and alt.get("fehler") and time.time() - alt.get("t", 0) < 86400:
            s["fehler"] += 1          # a failed one is tried again after a day, not at every beat
            continue
        roh = anhang_peek(kasten, ordner, uid, a["teil"], a["kodierung"])
        try:
            if not roh:
                raise R.RechnungsFehler("anhang_leer")
            text = R.pdf_text(roh)
            if not text:
                raise R.RechnungsFehler("pdf_unlesbar")
            dok = R.lesen(text, regel["leser"], regel["anbieter"])
        except R.RechnungsFehler as e:
            s["fehler"] += 1
            s["fehlerarten"][e.code] = s["fehlerarten"].get(e.code, 0) + 1
            heft["anhaenge"][akey] = {"fehler": e.code, "t": time.time(), "zeit": _jetzt(),
                                      "erst": (alt or {}).get("erst") or _jetzt()}
            continue
        s["gelesen"] += 1
        weg = int(dok.get("_uebersprungen") or 0)
        s["uebersprungen"] += weg            # empty lines (0 kWh, 0 €) that were left out
        if regel.get("fahrzeug"):
            dok["vehicle_id"] = regel["fahrzeug"]
        schluessel = rechnungs_schluessel(regel["anbieter"], dok["invoice"]["number_sha256"])
        z = R.zaehlung(dok)
        eintrag = heft["rechnungen"].get(schluessel) or {}
        eintrag.update({"anbieter": regel["anbieter"], "jahr": z["jahr"], "posten": z["posten"],
                        "summe": z["summe"], "kwh": z["kwh"], "gelesen": True, "leer_zeilen": weg,
                        "von": dok["invoice"]["period"]["from"], "zeit": _jetzt()})
        heft["rechnungen"][schluessel] = eintrag
        heft["anhaenge"][akey] = {"schluessel": schluessel, "zeit": _jetzt()}
        if _fertig_fuer(eintrag, trocken, ohne_senden):
            s["bekannt"] += 1
            continue
        if ohne_senden:
            continue
        if not dok["items"] and not dok.get("base_fee"):
            eintrag["art"] = "leer"          # nothing to hand over (a one-off fee, a zero invoice)
            s["leer"] += 1
            continue
        code, antwort = _post(k["adresse"], tok, dok, trocken)
        if code == 200 and antwort.get("ok"):
            eintrag["art"] = "trocken" if trocken else "echt"
            eintrag["ergebnis"] = str(antwort.get("result") or "")[:20]
            s["gesendet"] += 1
            s["ergebnis"][eintrag["ergebnis"]] = s["ergebnis"].get(eintrag["ergebnis"], 0) + 1
            if antwort.get("result") == "duplicate":
                s["doppelt"] += 1
            for n, v in (antwort.get("counts") or {}).items():
                if n in s["zaehl"] and isinstance(v, int):
                    s["zaehl"][n] += v
            eintrag["zaehl"] = {n: v for n, v in (antwort.get("counts") or {}).items()
                                if n in s["zaehl"] and isinstance(v, int)}
        elif code in (0, 401, 404, 429, 503):
            # The same answer would come for every invoice: stop, say why.
            abbruch["grund"] = {0: "nicht_erreichbar", 401: "token_abgelehnt", 404: "import_aus",
                                429: "zu_viele", 503: "einrichtung"}[code]
            heft["anhaenge"].pop(akey, None)
            return
        else:
            s["fehler"] += 1
            grund = "tracker_%d" % code
            s["fehlerarten"][grund] = s["fehlerarten"].get(grund, 0) + 1
            heft["anhaenge"][akey] = {"fehler": grund, "t": time.time(), "zeit": _jetzt(),
                                      "erst": (alt or {}).get("erst") or _jetzt()}
        time.sleep(PAUSE)         # the tracker is a small program: one invoice at a time


# ── Starting a run from the page and from the beat ────────────────────────────
def anstossen(art: str = "neu", trocken: bool | None = None, ohne_senden: bool = False) -> dict:
    """Start a run in a thread of its own. Answers at once: {"gestartet"}."""
    if laeuft():
        return {"gestartet": False, "code": "laeuft_schon"}
    if art == "ruecklick":
        c = konfig()
        c["ruecklick_offen"] = True
        with _SCHLOSS:
            _schreiben(DATEI, {n: c[n] for n in STANDARD})
    f = threading.Thread(target=durchlauf, args=(art, trocken, ohne_senden),
                         name="rechnungsziel", daemon=True)
    _LAUF.update(faden=f, seit=time.time(), art=art)
    f.start()
    return {"gestartet": True, "code": "gestartet"}


def takt() -> None:
    """Called from the watchman's beat: starts a run when one is due. Cheap when
    nothing is configured."""
    try:
        k = konfig()
        if not (k["aktiv"] and k["regeln"] and k["adresse"] and token()) or laeuft():
            return
        letzter = (stand().get("lauf") or {}).get("zeit") or ""
        if letzter:
            try:
                if (datetime.now().astimezone() - datetime.fromisoformat(letzter)).total_seconds() < k["alle_min"] * 60:
                    return
            except ValueError:
                pass
        anstossen("ruecklick" if k["ruecklick_offen"] else "neu")
    except Exception as e:                                      # noqa: BLE001
        if W is not None:
            W.log("Rechnungsziel: Takt fehlgeschlagen: %s" % type(e).__name__)


def kurz() -> dict:
    """What the page may show. 🔴 The token never — only that there is one."""
    k = konfig()
    s = stand()
    return {"aktiv": k["aktiv"], "adresse": k["adresse"], "trockenlauf": k["trockenlauf"],
            "alle_min": k["alle_min"], "ruecklick_offen": k["ruecklick_offen"],
            "regeln": k["regeln"], "token_gesetzt": bool(token()),
            "pdf_werkzeug": R.pdf_werkzeug(), "laeuft": laeuft(),
            "lauf": s.get("lauf") or {}, "pruefung": s.get("pruefung") or {},
            "zaehlung": zaehlung(), "pfad": PFAD, "dauerfehler": s.get("dauerfehler"),
            "eingerichtet": bool(k["adresse"] and token() and k["regeln"])}


# ── Command line: for the owner, never with the token as an argument ──────────
def _cli(argv: list) -> int:
    kommando = argv[0] if argv else "stand"
    if kommando == "token":
        wort = sys.stdin.read().strip()
        r = speichern({"token": wort})
        print(r["code"])
        return 0 if r["ok"] else 1
    if kommando == "pruefen":
        r = verbindung_pruefen()
        print(r["code"], r["http"])
        return 0 if r["ok"] else 1
    if kommando in ("lauf", "ruecklick", "zaehlen"):
        trocken = None
        if "--trocken" in argv:
            trocken = True
        if "--echt" in argv:
            trocken = False
        s = durchlauf("ruecklick" if kommando != "lauf" else "neu", trocken, ohne_senden=(kommando == "zaehlen"))
        print(json.dumps(s, ensure_ascii=False, indent=1))
        print(json.dumps(zaehlung(), ensure_ascii=False, indent=1))
        return 0 if s["ok"] else 1
    print(json.dumps(kurz(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":                 # pragma: no cover
    sys.exit(_cli(sys.argv[1:]))

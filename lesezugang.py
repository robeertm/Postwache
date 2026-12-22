#!/usr/bin/env python3
"""Read-only access for ONE trusted reader: the latest mails, ranked.

    GET /api/lesezugang/mails?tage=3&max=20&ungelesen=0&suche=<word>
    GET /api/lesezugang/mail?message_id=<id>          (one mail, with its text)
    GET /api/lesezugang/zustand?message_id=<id>&...   (read? gone? asked of the server now)
    GET /api/lesezugang/rechnungsziel                 (how the invoice hand-over is doing: counts and
                                                       codes only; `dauerfehler` only for what stays broken)
    Authorization: Bearer <token>

And, behind a SECOND door with a key of its own, two actions for the same reader:

    POST /api/lesezugang/loeschen        {"message_id": "<id>"}
    Authorization: Bearer <action token>     or {"message_ids": ["<id>", ...]}

    POST /api/lesezugang/senden          {"art": "antwort"|"weiterleiten"|"neu",
    Authorization: Bearer <action token>  "message_id", "an", "kopie", "betreff", "text",
                                          "pf", "von", "anhaenge": [{"name", "typ", "inhalt_b64"}]}

    POST /api/lesezugang/anhang          {"message_id", "pf", "index"}   (5.41.0: text/plain, <= 64 KB)
    Authorization: Bearer <action token>

🔑 SCOPED KEYS (since 5.41.0): A KEY THAT CAN SEE ONE FOLDER AND NOTHING ELSE

A second program (say, a shop that has to read its own orders and answer them)
must not get what the personal assistant gets. A *scope* is a named pair of keys
(one per door) plus what they may touch: `ordner` (folders, as the page shows
them, `Shop/Orders`; `Name/*` = that folder and everything below it),
`pf` (mailboxes, default: the first one) and `absender` (own addresses a send
may come from). Made in a shell inside the container:

    python3 lesezugang.py neu-bereich <name> lesen|aktion --ordner A,B [--absender x@d] [--pf id]

Only the SHA-256 of each key is stored (`lesezugang_bereiche.json`, 0600), the
token is printed once. What a scoped key cannot do, ever: see a mail outside its
folders (list, text, state, attachment: an out-of-scope message is „not found",
never „forbidden" — it does not even confirm that the mail exists), ask another
mailbox (403), read the invoice hand-over (403), delete (403), or send from an
address that is not in its `absender` list. The folder is checked against where
the mail lies NOW, not where the watchman once filed it.

The query takes `pf=<mailbox id>` and `ordner=<folder>` (repeatable) as a
narrowing filter for every key; a scoped key asking for what it has no right to
is answered 403.

🔴 WHAT THE LIST CAN SEE — AND SAYS SO (since 5.35.0)

The list answers from the watchman's notebook, inside a window: `tage` (1–14,
with `suche` 1–365) and at most `max` (1–50) hits. Every answer carries
`grenzen` — the window it looked at, the cap it applied, how many fitted before
the cap and a sentence that says it: no hit is not „nothing there". For a
complete walk through a folder or a sender, use the hand-over's own walk
without a window (`rechnungsziel.py`).

Made for a personal assistant or a dashboard that wants to say „three mails
came in, one of them is a bill due on Friday" without being able to do anything
else. What it gets per mail in the list: time, sender name and domain, subject,
the watchman's class and why, a rank, the folder it lies in, an excerpt of at
most 300 characters, read or unread. Asked for ONE mail by its Message-ID, it
also gets that mail's text as plain text (capped), the names and domains of its
recipients, the one address a reply would go to, and (since 5.26.0) a `kopf`
block worked out from the mail's RAW header (see below). Attachments and any
way to change something are never behind the read door. (An attachment is read
by the invoice hand-over of the Postwache itself, `rechnungsziel.py` — on its
own read-only connection, never through this door.)

🔑 THE HEADER BLOCK: WHO REALLY SENT IT (since 5.26.0)

A reader that acts on mail — say, an assistant that may answer one trusted
sender on its own — needs more than a display name: it needs to know whether
the mail really comes from that sender, and whether it was written by a person
at all. So one mail's answer carries `kopf`:

    "kopf": {
      "von": ["a@example.org"],     every address of every From line, lower case
      "von_zeilen": 1,              how many From lines there are
      "empfang": "mx.example.net",  the `by` host of the TOPMOST Received line
      "echtheit": [                 Authentication-Results ABOVE that line, in order
        {"authserv": "example.net",
         "ergebnisse": [{"methode": "dkim", "ergebnis": "pass",
                         "eigenschaften": {"header.d": "example.org"}}]}],
      "echtheit_unten": 0,          Authentication-Results BELOW it: only counted
      "auto": {"auto_submitted", "precedence", "autoreply_kopf",
               "return_path", "bericht", "liste"},
      "groesse": 12345,             RFC822.SIZE
      "anhaenge": [{"name", "bytes", "typ"}]
    }

🔴 Only lines ABOVE the topmost `Received` were written by the receiving
server — it puts its own Received line on top and its verdict right above it.
Everything below came with the mail, and a sender can write any
„Authentication-Results: …; dkim=pass" into his own message. Those lines are
therefore never parsed into `echtheit`, only counted. Which `authserv` and
which `empfang` host to trust is the reader's decision: this door does not
know which server the owner's mail goes through, and it does not guess. The
raw header is fetched on the same read-only connection (`EXAMINE`,
`BODY.PEEK[HEADER]`), so looking still changes nothing.

🔑 WHY IT IS ITS OWN DOOR WITH ITS OWN KEY

The page lock protects a person with a password and a session. A program has
neither, and handing it the page password would hand it every action the page
has — sending, deleting, moving. So this door has a token of its own that opens
exactly the two reading GETs and nothing else. Only its SHA-256 is stored; the token is
printed once when it is made (`python3 lesezugang.py neu`) and never again.
No token configured = the door does not exist (404).

🔑 WHY IT IS FAST WITHOUT ASKING THE SERVER EVERY TIME

Asking the mailbox „what is new" means opening every folder: measured on a real
mailbox with 175 folders, 12–19 s. Far too slow for a spoken answer. But the
watchman already wrote down every mail it has seen — class, reason, subject,
sender and the folder it put it in — in `koepfe.json` (20 ms to read). So the
LIST comes from there, always fresh. Only „read or not" and the excerpt need
the server; they come from a small state that a separate, READ-ONLY connection
refreshes in the background (only the folders the list points at, `EXAMINE`,
`BODY.PEEK`). A mail that is no longer where the watchman put it was deleted or
moved by hand — that is reported as such, not guessed.

🔑 DELETING IS A SECOND DOOR, NOT A WIDER FIRST ONE

The reader may also be allowed to delete a mail on command — and „delete" here
means exactly one thing: move it into the trash, where it can be fetched back.
That is a different power than reading, so it gets a different key
(`python3 lesezugang.py neu-aktion`, stored as SHA-256 in
`lesezugang_aktion.json`). The same key opens sending (see below), because both
are things done on the owner's command, not things looked at. The read key
never opens it, the action key never opens the read door (neither the list nor
one mail's text), and neither opens anything of the page. No action key
configured = the action door does not exist (404).

🔴 THE TRASH IS OUT OF REACH, BOTH WAYS

The read door never lists a mail that lies in the trash and never asks the
trash folder for anything. The action door never operates on the trash: a mail
already there is reported as such and left alone. There is no path here that
sets `\\Deleted`, runs `EXPUNGE` or deletes for good — the move is done with
`MOVE` only. A server without `MOVE` (where a move would be COPY + `\\Deleted`
+ `EXPUNGE`) and a mailbox without a trash folder are refused, never served by
a permanent delete. And a mail is only moved after its Message-ID was found
LIVE in the folder; a stale pointer is never trusted. Reading one mail's text
follows the same rule: a mail in the trash is not served, and the trash folder
is not opened to find out.

🔴 SENDING IS REAL AND CANNOT BE TAKEN BACK

The action key also sends a reply, a forward or a new mail — through the very
same `klient.senden()` the page uses (SMTP, copy into the sent folder, the
original marked answered). The door itself asks nobody; the reader has to have
the owner's yes before it calls. So the door makes the call as narrow as it
can be: the sender is always the mailbox's own address (never taken from the
caller), a recipient is never guessed (a reply defaults to the original's reply
address, a forward or a new mail without one is refused), every address must
be well formed, at most SENDEN_EMPF_MAX recipients and SENDEN_JE_STUNDE sends
an hour, and no send without a text (a forward may go without one: it carries
the original). The log and the chronicle get the kind and the number of
recipients, never subject, body or address.

🔴 THE NETWORK LIST IS NOT THE LOCK

Behind Docker's port mapping every request arrives from the bridge gateway
(measured: 172.17.0.1 for every client). An allow-list of networks therefore
cannot tell one machine on the LAN from another. It still refuses public
addresses (for an install that is forwarded to the internet by mistake), and it
is a real lock where the container sees real addresses (host network). The
protection is the token.
"""
from __future__ import annotations

import base64
import email.utils
import hashlib
import hmac
import html as _html
import ipaddress
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta

try:
    import postwache as W
except Exception:          # pragma: no cover - the module is useless without it
    W = None
try:
    import klient as KL
except Exception:          # pragma: no cover
    KL = None

DATEI = "lesezugang.json"
AKTION_DATEI = "lesezugang_aktion.json"     # the action key: a file of its own
PFAD = "/api/lesezugang/mails"
AKTION_PFAD = "/api/lesezugang/loeschen"
MAIL_PFAD = "/api/lesezugang/mail"          # read door: one mail with its text
ZUSTAND_PFAD = "/api/lesezugang/zustand"    # read door: where is it NOW, read or not (5.34.0)
ZUSTAND_MAX = 25                # most Message-IDs one state request may name
SENDEN_PFAD = "/api/lesezugang/senden"      # action door: reply, forward, new
ANHANG_PFAD = "/api/lesezugang/anhang"      # action door: one text attachment (5.41.0)
BEREICHE_DATEI = "lesezugang_bereiche.json"   # scoped keys (5.41.0): hashes + what they may touch
ANHANG_LESEN_MAX = 64 * 1024    # largest attachment the door hands out (decoded)
ANHANG_JE_MAX = 5 * 1024 * 1024  # largest attachment one send may carry (decoded)
ANHAENGE_MAX = 10               # most attachments one send may carry
ANHANG_TYPEN = {"application/pdf": b"%PDF-", "application/xml": b"", "text/plain": b""}
AKTION_MAX = 25                 # most mails one action request may name
AKTION_KOERPER = 64 * 1024      # largest action request body accepted
TEXT_MAX = 20000                # longest mail text the read door hands out
SENDEN_EMPF_MAX = 20            # most recipients (To + Cc) one send may name
SENDEN_TEXT_MAX = 20000         # longest text the caller may write
SENDEN_BETREFF_MAX = 300        # longest subject the caller may write
SENDEN_JE_STUNDE = 30           # most sends through this door per hour
KORB_FRIST = 600                # seconds the trash folder's name is remembered
KURZ = 300                      # longest excerpt handed out
VERLAUF_MAX = 30                # 5.32.0: messages of a conversation handed out (newest)
STAND_FRIST = 120               # seconds before the read/unread state is refreshed
STAND_WARTEN = 4.0              # how long a first request waits for that state
FRISCH_ALTER = 5                # seconds: `frisch=1` accepts a state this young
FRISCH_WARTEN = 20.0            # how long `frisch=1` waits for a state of its own
BREMSE_N, BREMSE_S = 10, 60     # wrong tokens per minute before the door slows down

# class → (rank, importance). Rank 1 is said first. The five alarm classes are
# exactly the ones the watchman reports at once (`ALARM`).
RANG = {
    "sicherheit": (1, "hoch"), "frist": (1, "hoch"),
    "amt": (2, "hoch"), "mensch": (2, "hoch"), "stoerung": (2, "hoch"),
    "unklar": (3, "mittel"),
    "automatisch": (4, "niedrig"), "newsletter": (4, "niedrig"), "werbung": (4, "niedrig"),
}

FEHLER = {400: "bad request", 401: "unauthorized", 403: "forbidden", 404: "not found",
          413: "too large", 429: "slow down"}
(VERBOTEN, KEIN_ANHANG, ANHANG_TYP, ANHANG_ZU_GROSS, ANHANG_KAPUTT, ZU_VIELE_ANHAENGE,
 PF_UNBEKANNT, GESPERRT) = (
    "forbidden", "no such attachment", "attachment type not allowed", "attachment too large",
    "bad attachment", "too many attachments", "unknown mailbox", "blocked")

# What the action door may answer per mail — nothing else.
VERSCHOBEN, NICHT_DA, SCHON_IM_KORB, KEIN_KORB, KEIN_MOVE, FEHLGESCHLAGEN = (
    "moved to trash", "not found", "already in trash", "no trash folder",
    "move not supported", "error")

# What reading one mail or sending may answer as `fehler` — nothing else.
(KEINE_ID, MAIL_FEHLT, IM_KORB, UNERREICHBAR, FALSCHE_ART, KEIN_EMPF, SCHLECHTER_EMPF,
 ZU_VIELE, KEIN_TEXT, KEIN_BETREFF, ZU_LANG, KEIN_SMTP, KEIN_POSTFACH, GRENZE,
 NICHT_GESENDET, ZU_VIELE_IDS) = (
    "no message_id", "mail not found", "already in trash", "mailbox unreachable",
    "bad art", "no recipient", "bad recipient", "too many recipients", "no text",
    "no subject", "too long", "no smtp configured", "no mailbox", "send limit reached",
    "send failed", "too many ids")
# … and the HTTP code each one is answered with (anything unlisted: 400).
FEHLER_CODE = {MAIL_FEHLT: 404, IM_KORB: 404, UNERREICHBAR: 502, KEIN_SMTP: 503,
               KEIN_POSTFACH: 503, GRENZE: 429, NICHT_GESENDET: 502,
               VERBOTEN: 403, KEIN_ANHANG: 404, ANHANG_TYP: 415, ANHANG_ZU_GROSS: 413,
               ANHANG_KAPUTT: 400, ZU_VIELE_ANHAENGE: 400, PF_UNBEKANNT: 404, GESPERRT: 403}

_FEHLVERSUCHE: list = []
_F_SCHLOSS = threading.Lock()
_GESENDET: list = []            # times of the sends through this door (last hour)
_STAND: dict = {}               # pf id → {"zeit", "mails": {mid: {...}}, "ordner": set}
_S_SCHLOSS = threading.Lock()
_FAEDEN: dict = {}
_KORB: dict = {}                # pf id → (time, trash folder name)


# ── The keys ──────────────────────────────────────────────────────────────────
# Two doors, two files, two hashes. Every helper takes the file it works on, so
# the read key and the action key share code but never a secret.
def _pfad(datei: str = DATEI) -> str:
    return os.path.join(W.STATE, datei)


def _lesen(datei: str = DATEI) -> dict:
    try:
        with open(_pfad(datei), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def an() -> bool:
    return bool(_lesen().get("sha256"))


def an_aktion() -> bool:
    return bool(_lesen(AKTION_DATEI).get("sha256"))


def _anlegen(datei: str) -> str:
    """Make a new token, store only its hash, return it ONCE."""
    import secrets
    wort = secrets.token_urlsafe(32)
    _schreiben(datei, {"sha256": hashlib.sha256(wort.encode()).hexdigest(),
                       "angelegt": datetime.now().isoformat(timespec="seconds")})
    return wort


def _schreiben(datei: str, satz: dict) -> None:
    """Write a key file: 0600, owned by the owner of the state folder."""
    ziel = _pfad(datei)
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    tmp = ziel + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(satz, fh)
    # 🔴 `docker exec` runs as root, the page runs as the container's own user.
    #    A root-owned 0600 file is a door the page itself cannot open — so the
    #    file gets the owner of the state folder it lives in.
    try:
        st = os.stat(os.path.dirname(ziel))
        if os.geteuid() == 0:
            os.chown(tmp, st.st_uid, st.st_gid)
    except (OSError, AttributeError):
        pass
    os.replace(tmp, ziel)


def _entfernen(datei: str) -> None:
    try:
        os.remove(_pfad(datei))
    except FileNotFoundError:
        pass


def neu() -> str:
    """The READ key: new token, only its hash stored, returned ONCE."""
    return _anlegen(DATEI)


def aus() -> None:
    _entfernen(DATEI)


def neu_aktion() -> str:
    """The ACTION key: new token, only its hash stored, returned ONCE."""
    return _anlegen(AKTION_DATEI)


def aus_aktion() -> None:
    _entfernen(AKTION_DATEI)


def _netze() -> list | None:
    """The networks from `POSTWACHE_LESEZUGANG_NETZE`, or None for the default:
    every address that is NOT public (private ranges, loopback, link-local, the
    shared range Tailscale uses, unique-local IPv6) — `not is_global`, so no
    range has to be written down and none can be forgotten."""
    roh = os.environ.get("POSTWACHE_LESEZUGANG_NETZE", "").strip()
    if not roh:
        return None
    netze = []
    for teil in roh.split(","):
        try:
            netze.append(ipaddress.ip_network(teil.strip(), strict=False))
        except ValueError:
            continue
    return netze


def quelle_erlaubt(ip: str) -> bool:
    try:
        a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    netze = _netze()
    if netze is None:
        return not a.is_global
    return any(a in n for n in netze if n.version == a.version)


def _pruefen(kopf: str, ip: str, datei: str, andere: str) -> int:
    """200 = come in. Otherwise the HTTP code to answer with.

    🔴 A token that also matches the OTHER door's hash opens neither: the two
    keys must stay two, even if somebody copied one file over the other."""
    gespeichert = _lesen(datei).get("sha256") or ""
    if not gespeichert:
        return 404
    if not quelle_erlaubt(ip):
        return 403
    jetzt = time.time()
    with _F_SCHLOSS:
        _FEHLVERSUCHE[:] = [t for t in _FEHLVERSUCHE if jetzt - t < BREMSE_S]
        if len(_FEHLVERSUCHE) >= BREMSE_N:
            return 429
    kopf = (kopf or "").strip()
    wort = kopf[7:].strip() if kopf[:7].lower() == "bearer " else ""
    if wort:
        h = hashlib.sha256(wort.encode()).hexdigest()
        fremd = _lesen(andere).get("sha256") or ""
        if hmac.compare_digest(h, gespeichert) and not (fremd and hmac.compare_digest(h, fremd)):
            return 200
    with _F_SCHLOSS:
        _FEHLVERSUCHE.append(jetzt)
    return 401


def pruefen(kopf: str, ip: str) -> int:
    """The read door: only the read key opens it."""
    return _pruefen(kopf, ip, DATEI, AKTION_DATEI)


def pruefen_aktion(kopf: str, ip: str) -> int:
    """The action door: only the action key opens it. Same network list, same
    brake (one shared count of wrong tokens for both doors)."""
    return _pruefen(kopf, ip, AKTION_DATEI, DATEI)


# ── Scoped keys: one folder, one mailbox, one sender — and nothing else ──────
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def _bereiche() -> dict:
    d = _lesen(BEREICHE_DATEI).get("bereiche")
    return d if isinstance(d, dict) else {}


def _ordner_norm(roh: str) -> str:
    """A folder as the page shows it, for comparing: `/` as separator, no
    surrounding blanks or slashes, lower case."""
    return str(roh or "").replace("\\", "/").strip().strip("/").lower()


def neu_bereich(name: str, tuer: str, ordner, absender=(), pf=()) -> str:
    """A key of a SCOPE for one door (`lesen` or `aktion`): the token is returned
    ONCE, only its hash is stored. The scope (`ordner`, `absender`, `pf`) is
    shared by both doors of the same name; a second call changes it and rotates
    that door's key only."""
    name = (name or "").strip().lower()
    if not _NAME.fullmatch(name):
        raise ValueError("bad scope name")
    if tuer not in ("lesen", "aktion"):
        raise ValueError("door must be lesen or aktion")
    ordner = [o for o in (_ordner_norm(x) for x in ordner or []) if o]
    if not ordner or any(o in ("*", "/*") for o in ordner):
        raise ValueError("a scope needs at least one folder")
    import secrets
    wort = secrets.token_urlsafe(32)
    alle = _bereiche()
    satz = alle.get(name) if isinstance(alle.get(name), dict) else {}
    satz.update({tuer: hashlib.sha256(wort.encode()).hexdigest(), "ordner": ordner,
                 "absender": [a.strip().lower() for a in absender or [] if a.strip()],
                 "pf": [p.strip() for p in pf or [] if p.strip()],
                 "angelegt": datetime.now().isoformat(timespec="seconds")})
    alle[name] = satz
    _schreiben(BEREICHE_DATEI, {"bereiche": alle})
    return wort


def aus_bereich(name: str) -> bool:
    alle = _bereiche()
    if (name or "").strip().lower() not in alle:
        return False
    alle.pop((name or "").strip().lower())
    if alle:
        _schreiben(BEREICHE_DATEI, {"bereiche": alle})
    else:
        _entfernen(BEREICHE_DATEI)
    return True


def _bereich_satz(name: str, b: dict) -> dict:
    return {"name": name, "ordner": list(b.get("ordner") or []),
            "absender": list(b.get("absender") or []), "pf": list(b.get("pf") or [])}


def pruefen_bereich(kopf: str, ip: str, tuer: str) -> tuple:
    """(code, scope) for one door (`lesen` or `aktion`). Scope None = the
    unscoped key of that door (what `pruefen`/`pruefen_aktion` open as well).

    🔴 The same rules as `_pruefen`, widened by the scoped keys: a token that
    also matches a key of the OTHER door — main or scoped — opens neither, and
    one shared brake counts wrong tokens for every key."""
    datei, andere = (DATEI, AKTION_DATEI) if tuer == "lesen" else (AKTION_DATEI, DATEI)
    gespeichert = _lesen(datei).get("sha256") or ""
    fremd_tuer = "aktion" if tuer == "lesen" else "lesen"
    bs = _bereiche()
    eigene = {n: b for n, b in bs.items() if isinstance(b, dict) and b.get(tuer)}
    if not gespeichert and not eigene:
        return 404, None
    if not quelle_erlaubt(ip):
        return 403, None
    jetzt = time.time()
    with _F_SCHLOSS:
        _FEHLVERSUCHE[:] = [t for t in _FEHLVERSUCHE if jetzt - t < BREMSE_S]
        if len(_FEHLVERSUCHE) >= BREMSE_N:
            return 429, None
    kopf = (kopf or "").strip()
    wort = kopf[7:].strip() if kopf[:7].lower() == "bearer " else ""
    if wort:
        h = hashlib.sha256(wort.encode()).hexdigest()
        fremde = [_lesen(andere).get("sha256") or ""] + [
            b.get(fremd_tuer) or "" for b in bs.values() if isinstance(b, dict)]
        if not any(f and hmac.compare_digest(h, f) for f in fremde):
            if gespeichert and hmac.compare_digest(h, gespeichert):
                return 200, None
            for n, b in eigene.items():
                if hmac.compare_digest(h, b[tuer]):
                    return 200, _bereich_satz(n, b)
    with _F_SCHLOSS:
        _FEHLVERSUCHE.append(jetzt)
    return 401, None


def _ordner_frei(bereich, ordner: str) -> bool:
    """May this scope see a mail that lies in `ordner` (the server's name)?"""
    if not bereich:
        return True
    name = _ordner_norm(_anzeige(ordner))
    for o in bereich.get("ordner") or []:
        if o == name or (o.endswith("/*") and (name == o[:-2] or name.startswith(o[:-1]))):
            return True
    return False


def _pfs_frei(bereich) -> list:
    """The mailboxes this scope may ask: its `pf` list, by default the first."""
    alle = [p["id"] for p in W.postfaecher()]
    if not bereich:
        return alle
    return [p for p in alle if p in (bereich.get("pf") or alle[:1])]


def _pf_wahl(abfrage, bereich) -> tuple:
    """([mailbox ids to ask], error) for a query/body that may carry `pf`."""
    wunsch = abfrage.get("pf") if isinstance(abfrage, dict) else None
    if isinstance(wunsch, list):
        wunsch = wunsch[0] if wunsch else None
    frei = _pfs_frei(bereich)
    if wunsch in (None, ""):
        return frei, ""
    if bereich and wunsch not in frei:
        return [], VERBOTEN
    if wunsch not in [p["id"] for p in W.postfaecher()]:
        return [], PF_UNBEKANNT
    return [wunsch], ""


# ── What the watchman wrote down ──────────────────────────────────────────────
def _koepfe(pf_id: str) -> list:
    for p in (os.path.join(W.STATE, "pf", pf_id, "koepfe.json"), os.path.join(W.STATE, "koepfe.json")):
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, list):
                return d
        except (OSError, ValueError):
            continue
    return []


def _zeit(e: dict) -> str:
    return (e.get("kopf") or {}).get("datum") or e.get("gesehen") or ""


def _ordner_von(e: dict) -> str:
    return e.get("verschoben_nach") or "INBOX"


def _anzeige(ordner: str) -> str:
    name = KL.utf7_dekodieren(ordner) if KL is not None else ordner
    if name.upper().startswith("INBOX.") or name.upper().startswith("INBOX/"):
        name = name[6:]
    return "Posteingang" if name.upper() == "INBOX" else name.replace(".", "/")


# ── The trash: known, so it can be kept out ───────────────────────────────────
def _korb(pf_id: str, frisch: bool = False) -> str:
    """The folder that plays the trash role in this mailbox, or "".

    Remembered for KORB_FRIST — finding it means listing the folders, and the
    read door must stay fast. The action asks fresh (`frisch=True`) and lets a
    failure through, so it never moves anything on a guess."""
    with _S_SCHLOSS:
        alt = _KORB.get(pf_id)
    # „No trash" is kept only a minute: a trash made later must not stay unseen.
    if not frisch and alt and time.time() - alt[0] < (KORB_FRIST if alt[1] else 60):
        return alt[1]
    try:
        name = KL._rollen_ordner(pf_id, "papierkorb") or ""
    except Exception as e:
        W.log("Lesezugang: Papierkorb nicht bestimmbar: %s" % type(e).__name__)
        if frisch:
            raise
        return alt[1] if alt else ""
    with _S_SCHLOSS:
        _KORB[pf_id] = (time.time(), name)
    return name


def _ist_korb(ordner: str, korb: str) -> bool:
    """The trash role's folder — or, should the role be unknown or set
    elsewhere, a folder that is NAMED like a trash. Keeping one folder too many
    out is harmless; letting the trash in is not."""
    if not ordner:
        return False
    if korb and ordner == korb:
        return True
    letzte = re.split(r"[./]", ordner)[-1]
    return KL.SONDER_NAMEN.get(KL.utf7_dekodieren(letzte).lower()) == "papierkorb"


# ── Read or unread: a small state, refreshed in the background ───────────────
def _auffrischen(pf_id: str, ordner: set, seit: datetime) -> None:
    """Ask only the folders the list points at — on a connection of its own that
    CANNOT write (`schreiben=False`: every folder is opened with EXAMINE)."""
    mails, gesehen = {}, set()
    begonnen = time.time()          # the state is as old as the moment it was ASKED
    try:
        zug = KL._zugang(pf_id)
        if not zug:
            return
        with KL.Briefkasten(zug, schreiben=False) as k:
            datum = (seit - timedelta(days=1)).strftime("%d-%b-%Y")
            for o in sorted(ordner):
                try:
                    k.waehle(o)
                    uids = sorted(k._suchen([("SINCE " + datum).encode()]))[-150:]
                    koepfe = k.koepfe(uids, auszug=True) if uids else {}
                except Exception as e:
                    W.log("Lesezugang: Ordner %s nicht lesbar: %s" % (o, str(e)[:100]))
                    continue
                gesehen.add(o)
                for satz in koepfe.values():
                    mid = (satz.get("message_id") or "").strip()
                    if mid:
                        mails[mid] = {"gelesen": bool(satz.get("gelesen")), "ordner": o,
                                      "kurz": (satz.get("auszug") or "")[:KURZ]}
    except Exception as e:
        W.log("Lesezugang: Stand nicht auffrischbar: %s" % str(e)[:120])
        return
    finally:
        with _S_SCHLOSS:
            _FAEDEN.pop(pf_id, None)
    with _S_SCHLOSS:
        _STAND[pf_id] = {"zeit": begonnen, "mails": mails, "ordner": gesehen,
                         "seit": seit}


def _stand(pf_id: str, ordner: set, seit: datetime, frisch: bool = False) -> dict:
    """The read/unread state — refreshed in the background when it is old, does
    not cover the folders asked for, or starts later than the window.

    🔴 5.34.0: without `frisch` the answer is still the OLD state while the
    refresh runs — right for a dashboard that must answer in milliseconds, wrong
    for a reader that asks every ten minutes and acts on it: it always saw the
    state of its PREVIOUS question. `frisch=True` waits (up to FRISCH_WARTEN)
    for a state that was asked after this request began."""
    anfang = time.time()
    s = None
    for _ in range(2 if frisch else 1):
        with _S_SCHLOSS:
            s = _STAND.get(pf_id)
            alt_s = FRISCH_ALTER if frisch else STAND_FRIST
            alt = (s is None or time.time() - s["zeit"] > alt_s
                   or not ordner <= s["ordner"] or seit < s["seit"])
            faden = _FAEDEN.get(pf_id)
            if alt and faden is None:
                faden = threading.Thread(target=_auffrischen, args=(pf_id, set(ordner), seit),
                                         daemon=True, name="lesezugang")
                _FAEDEN[pf_id] = faden
                faden.start()
        if not (alt and faden is not None and (frisch or s is None)):
            break
        faden.join(FRISCH_WARTEN if frisch else STAND_WARTEN)
        with _S_SCHLOSS:
            s = _STAND.get(pf_id)
        # A thread that was already running when we came may hold data from
        # before this request: take one more round for a state of our own.
        if not frisch or (s and s["zeit"] >= anfang and ordner <= s["ordner"]):
            break
    return s or {"zeit": 0, "mails": {}, "ordner": set(), "seit": seit}


def _zahl(werte: dict, name: str, lo: int, hi: int, vorgabe: int) -> int:
    try:
        return max(lo, min(int((werte.get(name) or [vorgabe])[0]), hi))
    except (TypeError, ValueError):
        return vorgabe


def _index_treffer(pid: str, suche: str, grenze) -> set:
    """Message-Ids the search index finds for the word since `grenze` — the
    trash left out, as everywhere in this door. Empty when there is no index."""
    try:
        import suchindex as SI
        if not SI.bereit(pid):
            return set()
        return SI.msgids_fuer(pid, suche, seit=grenze.timestamp())
    except Exception:
        return set()


TAGE_MAX, TAGE_MAX_SUCHE, TREFFER_MAX = 14, 365, 50


def _grenzen(tage: int, suche: bool, hoechstens: int, im_fenster: int, nach_filter: int, von) -> dict:
    """What this answer could NOT see — said in the answer itself (5.35.0).

    🔴 „Nothing found" and „nothing there" are different sentences. This list
    comes from the watchman's notebook: only mails the watchman has seen, only
    inside a window of days, at most `treffer_hoechstens` of them. A caller that
    asks for „invoices" with the default window and gets one hit must not
    conclude that one invoice exists (that is how a folder with 74 invoice mails
    once looked like it held a single one). So every answer states the window it
    looked at, the cap it applied and how many fitted before the cap.

    Why 365 days stay the highest value of the search: the notebook is the fast
    path (20 ms) for a spoken answer and never reaches back before the watchman
    started — a wider window would only make the answer look more complete than
    it is. Whoever needs EVERYTHING of a sender or a folder walks the mailbox
    without a window (`rechnungsziel.py`: server-side SEARCH, page by page,
    read-only)."""
    hoechst = TAGE_MAX_SUCHE if suche else TAGE_MAX
    return {
        "gesucht_tage": tage,
        "tage_hoechstens": hoechst,
        "fenster_ab": von.isoformat(timespec="seconds"),
        "treffer_gekappt_auf": hoechstens,
        "treffer_hoechstens": TREFFER_MAX,
        "treffer_im_fenster": im_fenster,
        "gekappt": nach_filter > hoechstens,
        "quelle": "watchman notebook",
        "hinweis": ("Searched the watchman's notebook (mails it has seen) for the last %d days "
                    "(at most %d), hits capped to %d (at most %d). No hit does not mean there is "
                    "no older mail." % (tage, hoechst, hoechstens, TREFFER_MAX)),
    }


def mails(abfrage: dict, bereich=None) -> dict:
    """`abfrage` is what `urllib.parse.parse_qs` made of the query. `bereich`
    is the scope of a scoped key (None = the unscoped key)."""
    pfs, fehler = _pf_wahl(abfrage, bereich)
    if fehler:
        return {"ok": False, "fehler": fehler}
    # `ordner=` narrows. A scoped key asking for a folder outside its scope is
    # refused outright (403) — not answered with an empty list.
    gewollt = [_ordner_norm(x) for x in abfrage.get("ordner") or [] if _ordner_norm(x)]
    if bereich and any(not _ordner_frei(bereich, o) for o in gewollt):
        return {"ok": False, "fehler": VERBOTEN}

    ort_ok = lambda ordner: (_ordner_frei(bereich, ordner)          # noqa: E731
                             and (not gewollt or _ordner_norm(_anzeige(ordner)) in gewollt))
    suche = ((abfrage.get("suche") or [""])[0] or "").strip()[:80]
    tage = _zahl(abfrage, "tage", 1, 365 if suche else 14, 90 if suche else 3)
    hoechstens = _zahl(abfrage, "max", 1, 50, 20)
    nur_ungelesen = (abfrage.get("ungelesen") or ["0"])[0] in ("1", "true", "ja")
    frisch = (abfrage.get("frisch") or ["0"])[0] in ("1", "true", "ja")
    alter = []
    grenze = datetime.now().astimezone() - timedelta(days=tage)
    wort = W.normal(suche) if suche else ""
    raus, gesamt = [], 0
    for pf in W.postfaecher():
        pid = pf["id"]
        if pid not in pfs:
            continue
        eintraege = []
        alle = _koepfe(pid)
        # 🔑 5.31.0: with a search word the index is asked too — it knows the
        # TEXT of every mail, and fragments, umlauts and typos as the page does.
        # A mail it finds counts as a hit even when the word is not in the
        # subject or the sender. Without an index: the old way, unchanged.
        im_index = _index_treffer(pid, suche, grenze) if suche else set()
        # 🔴 The trash is not the reader's: a mail the watchman filed there is
        #    not listed, and the trash folder is never handed to `_stand`.
        korb = _korb(pid) if alle else ""
        for e in alle:
            if _ist_korb(_ordner_von(e), korb) or not ort_ok(_ordner_von(e)):
                continue
            try:
                wann = datetime.fromisoformat(_zeit(e))
                if wann.tzinfo is None:
                    wann = wann.astimezone()
            except ValueError:
                continue
            if wann < grenze:
                continue
            k = e.get("kopf") or {}
            if wort and wort not in W.normal(" ".join((k.get("betreff") or "", k.get("name") or "",
                                                         k.get("adresse") or ""))) \
                    and (k.get("message_id") or "").strip() not in im_index:
                continue
            eintraege.append((wann, e))
        gesamt += len(eintraege)
        if not eintraege:
            continue
        # The state only for what can make it into the answer — the newest first.
        eintraege.sort(key=lambda t: t[0], reverse=True)
        eintraege = eintraege[:300]
        stand = _stand(pid, {_ordner_von(e) for _, e in eintraege}, min(t for t, _ in eintraege), frisch)
        alter.append(max(0, int(time.time() - stand["zeit"])) if stand["zeit"] else None)
        for wann, e in eintraege:
            k = e.get("kopf") or {}
            klasse = e.get("klasse") or "unklar"
            rang, wichtig = RANG.get(klasse, (3, "mittel"))
            mid = (k.get("message_id") or "").strip()
            ort = _ordner_von(e)
            jetzt_da = stand["mails"].get(mid) if mid else None
            if jetzt_da and (_ist_korb(jetzt_da["ordner"], korb) or not ort_ok(jetzt_da["ordner"])):
                continue          # in the trash, or moved out of what this reader may see
            if jetzt_da:
                gelesen, im_postfach, ort = jetzt_da["gelesen"], True, jetzt_da["ordner"]
            elif ort in stand["ordner"]:
                # Asked, and not there: deleted (the bin marks it read) or moved by hand.
                gelesen, im_postfach = True, False
            else:
                gelesen, im_postfach = None, None
            # Unknown (its folder not asked yet — usually a mail of the last
            # minutes) counts as unread: better once too often than missing.
            if nur_ungelesen and gelesen is True:
                continue
            adresse = (k.get("adresse") or "").lower()
            raus.append({
                "zeit": wann.isoformat(timespec="seconds"),
                "von_name": (k.get("name") or "")[:120],
                "von_domain": adresse.split("@")[-1][:120] if "@" in adresse else "",
                "betreff": (k.get("betreff") or "")[:200],
                "klasse": klasse, "wichtigkeit": wichtig, "rang": rang,
                "grund": (e.get("grund") or "")[:160],
                "ordner": _anzeige(ort),
                "kurz": (jetzt_da or {}).get("kurz") or "",
                "gelesen": gelesen, "im_postfach": im_postfach,
                "phishing": (e.get("phishing") or "")[:160],
                # The handle the action door takes — the raw header, as recorded.
                "message_id": mid,
            })
    raus.sort(key=lambda m: m["zeit"], reverse=True)
    raus.sort(key=lambda m: m["rang"])
    return {"ok": True, "fassung": _version(), "stand": datetime.now().astimezone().isoformat(timespec="seconds"),
            "tage": tage, "stand_alter_s": (None if None in alter else max(alter)) if alter else 0,
            "gesamt": gesamt, "anzahl": min(len(raus), hoechstens),
            "gekuerzt": len(raus) > hoechstens, "mails": raus[:hoechstens],
            "grenzen": _grenzen(tage, bool(suche), hoechstens, gesamt, len(raus), grenze)}


# ── The one action: into the trash, and nothing more ─────────────────────────
def _mid_sauber(x) -> str:
    """A Message-ID that may go into a search command: printable ASCII without
    blanks, quotes or backslashes. Anything else is not looked for at all."""
    if not isinstance(x, str):
        return ""
    x = x.strip()
    if not x or len(x) > 250 or any(not (32 < ord(c) < 127) or c in '"\\' for c in x):
        return ""
    return x


def _person(name: str, adresse: str) -> tuple:
    """(name, domain) — never a full address, not even one standing in the name."""
    name = (name or "").strip()
    adresse = (adresse or "").strip().lower()
    if "@" in name:
        name = ""
    return name[:120], (adresse.split("@")[-1][:120] if "@" in adresse else "")


def _finden(k, ordner: str, mid: str) -> list:
    """The UIDs in `ordner` whose Message-ID is `mid` — searched AND confirmed
    by reading the header back. The folder is opened read-only for this."""
    try:
        k.waehle(ordner)
    except RuntimeError:
        return []                       # the folder is gone: not there
    uids = k._suchen([b"HEADER", b"Message-ID", b'"' + mid.encode("ascii") + b'"'])
    if not uids:
        return []
    koepfe = k.koepfe(sorted(uids)[-10:])
    return sorted(u for u, satz in koepfe.items()
                  if (satz.get("message_id") or "").strip() == mid)


def _orten(k, mid: str, eintraege: list, korb: str, korb_ansehen: bool = True) -> tuple:
    """Where one mail lies NOW, outside the trash → ("", folder, uids), or
    (SCHON_IM_KORB / NICHT_DA, folder, []). Every folder is opened read-only.

    `korb_ansehen=False` (the read door) never opens the trash, not even to say
    that the mail is there: a mail the watchman put there is reported from the
    watchman's note, any other is simply „not found"."""
    orte = []
    for e in reversed(eintraege):               # where it was seen last comes first
        o = _ordner_von(e)
        if o not in orte:
            orte.append(o)
    if "INBOX" not in orte:
        orte.append("INBOX")                    # moved back by hand
    for o in orte:
        if _ist_korb(o, korb):
            continue                            # never opened, never touched here
        uids = _finden(k, o, mid)
        if uids:
            return "", o, uids
    if any(_ist_korb(o, korb) for o in orte):
        return SCHON_IM_KORB, korb or orte[0], []
    # Not where it was seen: perhaps an earlier request put it into the trash.
    # Looked at read-only (EXAMINE), only to say so — nothing is done there.
    if korb_ansehen and korb and _finden(k, korb, mid):
        return SCHON_IM_KORB, korb, []
    return NICHT_DA, "", []


def _eins(k, mid: str, eintraege: list, korb: str) -> tuple:
    """One mail → (outcome, source folder, live header or None)."""
    ergebnis, o, uids = _orten(k, mid, eintraege, korb)
    if ergebnis:
        return ergebnis, o, None
    kopf = k.koepfe(uids[:1]).get(uids[0])
    if not korb:
        return KEIN_KORB, o, kopf
    if not k.kann("MOVE"):
        return KEIN_MOVE, o, kopf
    # 🔴 The client's own reversible primitive: `\Seen`, then MOVE into the
    #    trash. `nur_move=True` takes away its COPY + `\Deleted` + EXPUNGE
    #    fallback — this door never sets `\Deleted` and never expunges.
    erg = KL._in_den_korb(k, o, uids, korb, nur_move=True)
    return (VERSCHOBEN if erg.get("ok") and erg.get("n") else FEHLGESCHLAGEN), o, kopf


def _bekannt(gefragt: list) -> dict:
    """mid → (pf id, [the watchman's entries]) for every asked Message-ID the
    watchman has seen — in ONE mailbox (the first that knows it)."""
    wo = {}
    for pf in W.postfaecher():
        for e in _koepfe(pf["id"]):
            m = ((e.get("kopf") or {}).get("message_id") or "").strip()
            if m in gefragt and wo.get(m, (pf["id"],))[0] == pf["id"]:
                wo.setdefault(m, (pf["id"], []))[1].append(e)
    return wo


def loeschen(body: dict, bereich=None) -> dict:
    """Move the named mails into the trash — and only that.

    `body`: {"message_id": "<id>"} or {"message_ids": [...]} (at most
    AKTION_MAX). An "ordner" hint is ignored on purpose: where a mail lies is
    found out live, never taken from the caller or from an old pointer.
    🔴 Without a Message-ID confirmed live, nothing is deleted. A scoped key
    never deletes (403): its rights end at reading its folders and sending."""
    if bereich:
        return {"ok": False, "fehler": VERBOTEN}
    body = body if isinstance(body, dict) else {}
    roh = body.get("message_ids") if "message_ids" in body else [body.get("message_id")]
    if not isinstance(roh, list):
        roh = [roh]
    gefragt = []
    for x in roh:
        x = x.strip() if isinstance(x, str) else ""
        if x and x not in gefragt:
            gefragt.append(x)
    gekappt = len(gefragt) > AKTION_MAX
    gefragt = gefragt[:AKTION_MAX]
    if not gefragt:
        return {"ok": False, "fehler": "no message_id"}

    # Which mailbox knows each one, and where the watchman saw it.
    wo = _bekannt(gefragt)                      # mid → (pf id, [entries])
    erg = {}                                    # mid → (outcome, folder, live header)
    for mid in gefragt:
        if not _mid_sauber(mid) or mid not in wo:
            erg[mid] = (NICHT_DA, "", None)
    for pid in sorted({wo[m][0] for m in gefragt if m not in erg}):
        posten = [m for m in gefragt if m not in erg and wo[m][0] == pid]
        try:
            korb = _korb(pid, frisch=True)
            zug = KL._zugang(pid)
            if not zug:
                raise RuntimeError("no mailbox")
            with KL.Briefkasten(zug, schreiben=True) as k:
                if not korb:
                    # The client keeps its folder list for 30 s: a trash made
                    # a moment ago is asked for once more before refusing.
                    korb = next((o["name"] for o in k.baum(frisch=True)
                                 if o["rolle"] == "papierkorb"), "")
                for mid in posten:
                    # One failure must not cost the others.
                    try:
                        erg[mid] = _eins(k, mid, wo[mid][1], korb)
                    except Exception as e:
                        W.log("Lesezugang: Loeschen fehlgeschlagen: %s" % type(e).__name__)
                        erg[mid] = (FEHLGESCHLAGEN, "", None)
        except Exception as e:
            W.log("Lesezugang: Postfach nicht erreichbar: %s" % type(e).__name__)
        for mid in posten:
            erg.setdefault(mid, (FEHLGESCHLAGEN, "", None))

    raus = []
    for mid in gefragt:
        ergebnis, ordner, live = erg[mid]
        k = ((wo.get(mid) or ("", [{}]))[1][-1].get("kopf") or {})
        name, domain = _person(k.get("name") or "", k.get("adresse") or "")
        if live and not (name or domain):
            name, domain = _person(live.get("von") or "", live.get("adresse") or "")
        raus.append({
            "message_id": mid[:250],
            "von_name": name, "von_domain": domain,
            "betreff": ((k.get("betreff") or (live or {}).get("betreff") or ""))[:200],
            "ordner": _anzeige(ordner) if ordner else "",
            "ergebnis": ergebnis,
        })
    n = sum(1 for m in raus if m["ergebnis"] == VERSCHOBEN)
    zaehlung = {}
    for m in raus:
        zaehlung[m["ergebnis"]] = zaehlung.get(m["ergebnis"], 0) + 1
    # The aggregate only: no subject, no sender, no Message-ID, no token.
    W.log("Lesezugang: %d Mail(s) angefragt, %s" % (
        len(raus), ", ".join("%s %d" % (a, b) for a, b in sorted(zaehlung.items()))))
    if n:
        W.chronik("lesezugang_geloescht", n=n, text="%d in den Papierkorb (Lesezugang)" % n)
    return {"ok": True, "fassung": _version(), "verschoben": n, "anzahl": len(raus),
            "gekappt": gekappt, "hoechstens": AKTION_MAX, "mails": raus}


# ── One mail, found live and read on a connection that cannot write ──────────
def _live(mid: str, mit_kopf: bool = False, bereich=None, teil=None) -> tuple:
    """(pf id, error, folder, mail record) for one Message-ID — error "" = found.

    🔴 Its own connection with `schreiben=False`: every folder is opened with
    EXAMINE and the body is fetched with BODY.PEEK (`Briefkasten.mail`), so
    reading makes nothing read, moves nothing, changes nothing. The trash is
    not opened (`korb_ansehen=False`)."""
    wo = _bekannt([mid])
    if mid not in wo:
        return "", MAIL_FEHLT, "", {}
    pid, eintraege = wo[mid]
    # 🔴 A scoped key: a mail of another mailbox, or one that lies outside its
    #    folders NOW, is „not found" — and its body is never fetched.
    if bereich and pid not in _pfs_frei(bereich):
        return pid, MAIL_FEHLT, "", {}
    try:
        korb = _korb(pid)
        zug = KL._zugang(pid)
        if not zug:
            raise RuntimeError("no mailbox")
        with KL.Briefkasten(zug, schreiben=False) as k:
            ergebnis, ordner, uids = _orten(k, mid, eintraege, korb, korb_ansehen=False)
            if ergebnis:
                return pid, (IM_KORB if ergebnis == SCHON_IM_KORB else MAIL_FEHLT), "", {}
            if not _ordner_frei(bereich, ordner):
                return pid, MAIL_FEHLT, "", {}
            m = k.mail(ordner, uids[0], bilder=False)
            if m and mit_kopf:
                # Same connection, folder still open with EXAMINE: PEEK only.
                m["_kopf_roh"] = k.kopf_roh(ordner, uids[0])
            if m and teil is not None:
                a, fehler = _anhang_wahl(m, teil, eintraege)
                if fehler:
                    return pid, fehler, "", {}
                # Same connection, same folder: BODY.PEEK of this one part.
                m["_teil"] = k.teil_holen(int(m.get("uid") or uids[0]), a["t"], a["k"])
                m["_teil_a"] = a
    except Exception as e:
        W.log("Lesezugang: Mail nicht lesbar: %s" % type(e).__name__)
        return pid, UNERREICHBAR, "", {}
    if not m or (m.get("message_id") or "").strip() != mid:
        return pid, MAIL_FEHLT, "", {}
    return pid, "", ordner, m


# ── Where is it NOW: one cheap, read-only question per mail (5.34.0) ─────────
UNGELESEN, GELESEN, WEG, UNBEKANNT = "ungelesen", "gelesen", "weg", "unbekannt"


def zustand(abfrage: dict, bereich=None) -> dict:
    """The state of up to ZUSTAND_MAX mails, asked of the server RIGHT NOW.

    `GET /api/lesezugang/zustand?message_id=<id>&message_id=<id>` (read key).
    Per Message-ID: `ungelesen` (lies in a folder, not read), `gelesen`,
    `weg` (not where the watchman filed it nor in the inbox any more — deleted,
    moved to the trash or moved away by hand: either way the owner has dealt
    with it) or `unbekannt` (the server could not be asked, or the watchman
    never saw that mail: no guess — a reader must go on as before).

    🔴 For a reader that SAYS something about a mail: ask here immediately
    before saying it. The list (`mails`) is a cached picture. Read-only like
    the rest of this door (EXAMINE, no PEEK needed: only flags are read); the
    trash is never opened. The answer carries no subject, sender or text."""
    gefragt = []
    for roh in abfrage.get("message_id") or []:
        mid = _mid_sauber(roh)
        if mid and mid not in gefragt:
            gefragt.append(mid)
    if not gefragt:
        return {"ok": False, "fehler": KEINE_ID}
    if len(gefragt) > ZUSTAND_MAX:
        return {"ok": False, "fehler": ZU_VIELE_IDS}
    wo = _bekannt(gefragt)
    pfs = W.postfaecher()
    erster = pfs[0]["id"] if pfs else ""
    frei = _pfs_frei(bereich)
    gruppen: dict = {}
    for mid in gefragt:
        pid, eintraege = wo.get(mid, (erster, []))
        gruppen.setdefault(pid, []).append((mid, eintraege))
    raus = {}
    for pid, liste in gruppen.items():
        if pid not in frei:
            continue                      # stays „unbekannt": no word about it
        try:
            korb = _korb(pid)
            zug = KL._zugang(pid)
            if not zug:
                raise RuntimeError("no mailbox")
            with KL.Briefkasten(zug, schreiben=False) as k:
                for mid, eintraege in liste:
                    raus[mid] = _zustand_eins(k, mid, eintraege, korb, bereich)
        except Exception as e:
            W.log("Lesezugang: Zustand nicht lesbar: %s" % type(e).__name__)
        for mid, _ in liste:
            raus.setdefault(mid, {"zustand": UNBEKANNT, "ordner": ""})
    zaehl = {}
    for v in raus.values():
        zaehl[v["zustand"]] = zaehl.get(v["zustand"], 0) + 1
    W.log("Lesezugang: Zustand von %d Mails angefragt, %s" % (len(raus), zaehl))
    return {"ok": True, "fassung": _version(),
            "stand": datetime.now().astimezone().isoformat(timespec="seconds"), "zustaende": raus}


def _zustand_eins(k, mid: str, eintraege: list, korb: str, bereich=None) -> dict:
    """One mail → {"zustand", "ordner"} on an open read-only connection."""
    try:
        ergebnis, ordner, uids = _orten(k, mid, eintraege, korb, korb_ansehen=False)
        if ergebnis:
            # The watchman knew it; it is in the trash or in no folder it could be in.
            return {"zustand": WEG if eintraege else UNBEKANNT, "ordner": ""}
        if not _ordner_frei(bereich, ordner):
            return {"zustand": UNBEKANNT, "ordner": ""}
        satz = k.koepfe(uids[:1]).get(uids[0]) or {}
        return {"zustand": GELESEN if satz.get("gelesen") else UNGELESEN, "ordner": _anzeige(ordner)}
    except Exception as e:
        W.log("Lesezugang: Zustand einer Mail nicht lesbar: %s" % type(e).__name__)
        return {"zustand": UNBEKANNT, "ordner": ""}


KOPF_MAX = 200                  # longest single value handed out in `kopf`


def _flach(wert) -> str:
    """A header value unfolded onto one line, runs of blanks folded."""
    return " ".join(str(wert or "").split())


def _ohne_kommentare(t: str) -> str:
    """RFC 5322 comments `( … )` removed — nested ones too — but not inside a
    quoted string, where a bracket is just a character."""
    raus, tiefe, zitat, i = [], 0, False, 0
    while i < len(t):
        c = t[i]
        if c == "\\" and i + 1 < len(t) and (zitat or tiefe):
            if not tiefe:
                raus.append(t[i:i + 2])
            i += 2
            continue
        if zitat:
            raus.append(c)
            if c == '"':
                zitat = False
        elif c == "(":
            tiefe += 1
        elif c == ")" and tiefe:
            tiefe -= 1
        elif not tiefe:
            if c == '"':
                zitat = True
            raus.append(c)
        i += 1
    return "".join(raus)


def _teilen(t: str, zeichen: str = ";") -> list:
    """Split at `zeichen`, but never inside a quoted string."""
    teile, jetzt, zitat = [], [], False
    for c in t:
        if c == '"':
            zitat = not zitat
        if c == zeichen and not zitat:
            teile.append("".join(jetzt))
            jetzt = []
        else:
            jetzt.append(c)
    teile.append("".join(jetzt))
    return teile


_AR_PAAR = re.compile(r'([A-Za-z0-9_.\-/]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^\s";]+)')


def _ar_lesen(wert: str) -> dict:
    """One Authentication-Results line (RFC 8601) as authserv-id and results.

    `authserv-id [version]; method=result [reason=…] ptype.property=value …; …`
    Comments go, `;` only splits outside quotes, quoted values lose their
    quotes, everything is lower case. A line that cannot be read gives empty
    results — never an exception: an unreadable verdict is no verdict."""
    try:
        teile = [x.strip() for x in _teilen(_ohne_kommentare(_flach(wert)))]
        kopf = teile[0].split() if teile and teile[0] else []
        raus = {"authserv": kopf[0].lower()[:KOPF_MAX] if kopf else "", "ergebnisse": []}
        for teil in teile[1:]:
            paare = _AR_PAAR.findall(teil)
            if not paare:
                continue                    # "none" or garbage: no result
            methode, ergebnis = paare[0]
            eig = {}
            for name, w in paare[1:]:
                name = name.lower()
                if name == "reason" or "." not in name:
                    continue
                if w.startswith('"') and w.endswith('"') and len(w) >= 2:
                    w = re.sub(r"\\(.)", r"\1", w[1:-1])
                if len(eig) < 10:
                    eig[name[:60]] = w.lower()[:KOPF_MAX]
            raus["ergebnisse"].append({"methode": methode.split("/")[0].lower()[:40],
                                       "ergebnis": ergebnis.strip('"').lower()[:40],
                                       "eigenschaften": eig})
            if len(raus["ergebnisse"]) >= 20:
                break
        return raus
    except Exception:
        return {"authserv": "", "ergebnisse": []}


def _empfang(received: str) -> str:
    """The `by` host of one Received line — comments removed first, because a
    comment may well say „by" too."""
    t = _ohne_kommentare(_flach(received))
    m = re.search(r"(?i)\bby\s+([^\s;()]+)", t)
    return m.group(1).strip("[]").lower()[:KOPF_MAX] if m else ""


def kopf_pruefung(roh: bytes, groesse: int = 0, anhaenge=None) -> dict:
    """The `kopf` block of one mail (see the module docstring) out of its RAW
    header bytes. Pure function: no mailbox, no network."""
    msg = W.msg_aus_bytes(roh or b"")
    oben, unten, empfang, gesehen = [], 0, "", False
    for name, wert in msg.items():
        n = name.lower()
        if n == "received" and not gesehen:
            # 🔴 The receiving server writes its Received line on top and its
            #    verdict above it. Below this line the SENDER may have written
            #    anything, including a forged verdict — so below is only counted.
            gesehen, empfang = True, _empfang(wert)
            continue
        if n == "authentication-results":
            if gesehen:
                unten += 1
            elif len(oben) < 10:
                oben.append(_ar_lesen(wert))
    froms = msg.get_all("From") or []
    von = [a.lower()[:254] for _, a in email.utils.getaddresses([_flach(f) for f in froms]) if a][:10]

    def eins(feld):
        return _flach(msg.get(feld, "")).lower()[:KOPF_MAX]
    # A mail with no Received line at all never passed a receiving server
    # (e.g. one put into the mailbox by a program): `empfang` stays "" and a
    # careful reader treats every verdict in it as unproven.
    return {
        "von": von, "von_zeilen": len(froms), "empfang": empfang,
        "echtheit": oben, "echtheit_unten": unten,
        "auto": {
            "auto_submitted": eins("Auto-Submitted"),
            "precedence": eins("Precedence"),
            # NOT X-Auto-Response-Suppress: one mail program sets that on
            # every ordinary mail it sends.
            "autoreply_kopf": any(msg.get(f) is not None for f in ("X-Autoreply", "X-Autorespond", "X-Auto-Response")),
            "return_path": _flach(msg.get("Return-Path", ""))[:KOPF_MAX],
            "bericht": msg.get_content_type() == "multipart/report",
            "liste": msg.get("List-Id") is not None or msg.get("List-Unsubscribe") is not None,
        },
        "groesse": int(groesse or 0),
        "anhaenge": [{"name": str(a.get("n") or "")[:120], "bytes": int(a.get("b") or 0),
                      "typ": str(a.get("m") or "")[:80]} for a in (anhaenge or [])][:20],
    }


def _html_text(html: str) -> str:
    """Readable text out of the page's already sanitised HTML: blocks become
    line breaks, tags go, entities are resolved. Nothing of it is ever served
    as HTML."""
    t = re.sub(r"(?is)<(script|style|head|title)\b.*?</\1\s*>", " ", html or "")
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|table|blockquote|pre)\s*>", "\n", t)
    t = re.sub(r"<[^>]*>", "", t)
    return _html.unescape(t)


def _klartext(m: dict) -> str:
    """The mail's text as plain text: the plain part, otherwise the HTML made
    readable. Control characters out, runs of blank lines folded."""
    text = m.get("text") or _html_text(m.get("html") or "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _leute(liste) -> list:
    """Recipients as name and domain — never the full address."""
    raus = []
    for e in (liste or [])[:SENDEN_EMPF_MAX]:
        name, domain = _person(e.get("name") or "", e.get("adresse") or "")
        raus.append({"name": name, "domain": domain})
    return raus


_ADRESSE = re.compile(r"[^@\s<>,;:\"()\[\]\\]+@[^@\s<>,;:\"()\[\]\\]+\.[^@\s<>,;:\"()\[\]\\.]+")


def _antwort_an(m: dict) -> list:
    """The address(es) a reply goes to — exactly as the page's reply form
    fills it: `Reply-To` if there is one, otherwise the sender."""
    liste = [a.get("adresse") or "" for a in m.get("antwort_an") or []] or [m.get("adresse") or ""]
    return [a for a in liste if _ADRESSE.fullmatch(a)][:SENDEN_EMPF_MAX]


def mail(abfrage: dict, bereich=None) -> dict:
    """ONE mail with its text — the read door, read key only.

    `abfrage` is what `urllib.parse.parse_qs` made of the query; it takes
    `message_id` and nothing else. 🔴 The text is FOREIGN TEXT: whatever it
    says is content to be shown, never an instruction to whoever reads it
    (`fremdtext: true` says so in the answer)."""
    mid = _mid_sauber((abfrage.get("message_id") or [""])[0])
    if not mid:
        return {"ok": False, "fehler": KEINE_ID}
    pfs, fehler = _pf_wahl(abfrage, bereich)
    if fehler:
        return {"ok": False, "fehler": fehler, "message_id": mid}
    pid, fehler, ordner, m = _live(mid, mit_kopf=True, bereich=bereich)
    if not fehler and pid not in pfs:
        fehler = MAIL_FEHLT
    # The outcome only: no subject, no sender, no Message-ID.
    W.log("Lesezugang: eine Mail angefragt, %s" % (fehler or "geliefert"))
    if fehler:
        return {"ok": False, "fehler": fehler, "message_id": mid}
    text = _klartext(m)
    haupt = str((KL.smtp_zugang(pid) or {}).get("adresse") or "")
    name, domain = _person(m.get("von") or "", m.get("adresse") or "")
    return {
        "ok": True, "fassung": _version(), "message_id": mid,
        "von_name": name, "von_domain": domain,
        "an": _leute(m.get("an")), "kopie": _leute(m.get("kopie")),
        "betreff": (m.get("betreff") or "")[:SENDEN_BETREFF_MAX],
        "zeit": m.get("zeit") or "",
        "ordner": _anzeige(ordner),
        "gelesen": bool(m.get("gelesen")), "beantwortet": bool(m.get("beantwortet")),
        "anhaenge": [str(a.get("n") or "")[:120] for a in m.get("anhaenge") or []][:20],
        "text": text[:TEXT_MAX], "gekuerzt": len(text) > TEXT_MAX,
        "fremdtext": True,
        # 🔑 Who really sent it, worked out from the RAW header (since 5.26.0).
        "kopf": kopf_pruefung(m.get("_kopf_roh") or b"", m.get("groesse") or 0, m.get("anhaenge")),
        # 🔑 What a reply needs, and the only full addresses handed out: where
        #    it would go (Reply-To or sender) and which own address it would
        #    come from. The send door fills both in by itself as well.
        "antwort_an": ", ".join(_antwort_an(m)),
        "antwort_betreff": KL._betreff_praefix(m.get("betreff") or "", KL.txt("k.re")),
        "antwort_von": KL.antwortadresse(m, haupt) if haupt else "",
        # 5.32.0: the conversation this mail belongs to — header data only,
        # names and domains like everywhere behind this door.
        "verlauf": _verlauf(pid, ordner, m),
    }


def _verlauf(pid: str, ordner: str, m: dict) -> list:
    """Oldest first, at most the newest VERLAUF_MAX. Out of the index, no
    server command; [] without an index."""
    if getattr(KL, "VL", None) is None:
        return []
    try:
        liste = KL.VL.kurz(pid, ordner, int(m.get("uid") or 0), m.get("message_id") or "")
    except Exception:                                 # noqa: BLE001
        return []
    raus = []
    for n in liste[-VERLAUF_MAX:]:
        name, domain = _person(n.get("von") or "", n.get("adresse") or "")
        raus.append({
            "zeit": n.get("zeit") or "", "richtung": n.get("richtung") or "",
            "von_name": name, "von_domain": domain,
            "betreff": (n.get("betreff") or "")[:SENDEN_BETREFF_MAX],
            "ordner": _anzeige(n.get("ordner") or ""),
            "vermutlich": bool(n.get("vermutlich")), "diese": bool(n.get("aktuell")),
        })
    return raus


# ── One text attachment: behind the action door, never behind the read door ──
def _anhang_wahl(m: dict, index, eintraege: list) -> tuple:
    """(attachment record, error) — which attachment of this mail may be handed
    out. 🔴 Only `text/plain`, only a small one, and NEVER out of a mail the
    watchman (or the page's own check) suspects of phishing."""
    liste = (m.get("anhaenge") or [])[:20]
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(liste):
        return None, KEIN_ANHANG
    if m.get("phishing") or any((e or {}).get("phishing") for e in eintraege or []):
        return None, GESPERRT
    a = liste[index]
    if str(a.get("m") or "").split(";")[0].strip().lower() != "text/plain":
        return None, ANHANG_TYP
    # The declared size is the ENCODED size: base64 grows by a third, quoted-printable
    # by up to three times. Beyond that the part is not even fetched.
    if int(a.get("b") or 0) > 3 * ANHANG_LESEN_MAX:
        return None, ANHANG_ZU_GROSS
    return a, ""


def anhang(body: dict, bereich=None) -> dict:
    """`POST /api/lesezugang/anhang` {"message_id", "pf" (optional), "index"} —
    the plain text of ONE attachment, at most ANHANG_LESEN_MAX bytes.

    `index` counts the attachments exactly as `mail` lists them (`anhaenge`,
    `kopf.anhaenge`). Fetched with BODY.PEEK on the read-only connection: the
    mail stays unread. The text is FOREIGN TEXT like the mail's own (`fremdtext`)."""
    body = body if isinstance(body, dict) else {}
    mid = _mid_sauber(body.get("message_id"))
    if not mid:
        return {"ok": False, "fehler": KEINE_ID}
    pfs, fehler = _pf_wahl(body, bereich)
    if fehler:
        return {"ok": False, "fehler": fehler, "message_id": mid}
    index = body.get("index")
    pid, fehler, ordner, m = _live(mid, bereich=bereich, teil=index)
    if not fehler and pid not in pfs:
        fehler = MAIL_FEHLT
    roh = m.get("_teil") or b""
    if not fehler and len(roh) > ANHANG_LESEN_MAX:
        fehler = ANHANG_ZU_GROSS
    if not fehler and not roh and int((m.get("_teil_a") or {}).get("b") or 0) > 0:
        fehler = UNERREICHBAR
    # The outcome only: no subject, no name, no Message-ID.
    W.log("Lesezugang: ein Anhang angefragt, %s" % (fehler or "geliefert"))
    if fehler:
        return {"ok": False, "fehler": fehler, "message_id": mid}
    try:
        text = roh.decode("utf-8")
    except UnicodeDecodeError:
        text = roh.decode("cp1252", "replace")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    return {"ok": True, "fassung": _version(), "message_id": mid, "index": index,
            "name": str(m["_teil_a"].get("n") or "")[:120], "typ": "text/plain",
            "bytes": len(roh), "text": text, "fremdtext": True}


def _anhang_name(x) -> str:
    """A file name as one plain word: no path, no control or shell characters."""
    if not isinstance(x, str):
        return ""
    x = x.replace("\\", "/").split("/")[-1]
    return re.sub(r"[\x00-\x1f\x7f\"<>|:*?]", "", x).strip().strip(".")[:120]


def senden_koerper_max() -> int:
    """The largest send request body: the mailbox's attachment limit, base64'd,
    plus room for the text. Everything else keeps AKTION_KOERPER."""
    einst = KL.einstellungen() if KL is not None else {}
    grenze = min(int(einst.get("anhang_grenze") or 25) * 1024 * 1024, KL.MAX_ANHANG if KL is not None else 25 << 20)
    return grenze // 3 * 4 + 4 * SENDEN_TEXT_MAX + 64 * 1024


def _anhaenge_pruefen(roh) -> tuple:
    """([attachments for `klient.senden`], error) out of the caller's list
    `[{"name", "typ", "inhalt_b64"}]`.

    🔴 A closed list: PDF, XML or plain text, each at most ANHANG_JE_MAX, all
    together within the mailbox's own attachment limit, at most ANHAENGE_MAX.
    What is declared must also be what it is (a PDF starts with `%PDF-`, XML with
    `<`, text has no NUL byte): a program that sends „text/plain" for something
    else is refused, not corrected. One bad attachment refuses the whole send."""
    if roh is None or roh == []:
        return [], ""
    if not isinstance(roh, list):
        return [], ANHANG_KAPUTT
    if len(roh) > ANHAENGE_MAX:
        return [], ZU_VIELE_ANHAENGE
    einst = KL.einstellungen()
    grenze = min(int(einst.get("anhang_grenze") or 25) * 1024 * 1024, KL.MAX_ANHANG)
    summe, raus = 0, []
    for a in roh:
        if not isinstance(a, dict):
            return [], ANHANG_KAPUTT
        typ = str(a.get("typ") or "").split(";")[0].strip().lower()
        if typ not in ANHANG_TYPEN:
            return [], ANHANG_TYP
        name = _anhang_name(a.get("name"))
        b64 = a.get("inhalt_b64")
        if not name or not isinstance(b64, str) or not b64.strip():
            return [], ANHANG_KAPUTT
        b64 = re.sub(r"\s+", "", b64)
        if len(b64) > (ANHANG_JE_MAX + 2) // 3 * 4 + 4:
            return [], ANHANG_ZU_GROSS
        try:
            daten = base64.b64decode(b64, validate=True)
        except Exception:                                   # noqa: BLE001
            return [], ANHANG_KAPUTT
        if len(daten) > ANHANG_JE_MAX:
            return [], ANHANG_ZU_GROSS
        summe += len(daten)
        if summe > grenze:
            return [], ANHANG_ZU_GROSS
        kopf = daten.lstrip(b"\xef\xbb\xbf \t\r\n") if typ == "application/xml" else daten
        if (not daten or not kopf.startswith(ANHANG_TYPEN[typ] or (b"<" if typ == "application/xml" else b""))
                or (typ == "text/plain" and b"\x00" in daten)):
            return [], ANHANG_KAPUTT
        raus.append({"name": name, "typ": typ, "b64": b64})
    return raus, ""


# ── Sending: reply, forward, new — only what the owner approved ─────────────
def _empfaenger(roh) -> tuple:
    """([(name, address)], error) out of a string or a list of strings. Every
    single one must be ONE well-formed address; one bad entry refuses all —
    a send is never made to „the ones that could be read"."""
    if roh is None or roh == "" or roh == []:
        return [], ""
    liste = roh if isinstance(roh, list) else [roh]
    if len(liste) > SENDEN_EMPF_MAX:
        return [], ZU_VIELE
    raus = []
    for x in liste:
        if (not isinstance(x, str) or not x.strip() or len(x) > 320 * SENDEN_EMPF_MAX
                or re.search(r"[\x00-\x1f\x7f]", x)):
            return [], SCHLECHTER_EMPF
        teile = email.utils.getaddresses([x])
        if not teile or any(not _ADRESSE.fullmatch(a or "") or len(a) > 254 for _, a in teile):
            return [], SCHLECHTER_EMPF
        if len(teile) > SENDEN_EMPF_MAX:
            return [], ZU_VIELE
        for name, a in teile:
            if a.lower() not in [b.lower() for _, b in raus]:
                raus.append((name.strip()[:120], a))
    return raus, ""


def _mit_zitat(eigen: str, zitat: str, einst: dict) -> str:
    """The caller's text, the signature and the quote — placed the way the
    page's reply form places them (setting `zitat`: below or above)."""
    sig = KL._signatur(einst)
    eigen = eigen.rstrip("\n") + "\n"
    if not zitat:
        return eigen + sig
    if einst.get("zitat") == "oben":
        return zitat + "\n" + eigen + sig
    return eigen + sig + "\n" + zitat


def _nein(fehler: str, art=None) -> dict:
    return {"ok": False, "gesendet": False, "art": art, "fehler": fehler}


def senden(body: dict, bereich=None) -> dict:
    """Send a reply, a forward or a new mail — through `klient.senden`.

    `body`: {"art": "antwort"|"weiterleiten"|"neu", "message_id" (antwort,
    weiterleiten), "an", "kopie" (a string or a list), "betreff", "text",
    "zitieren" (antwort only, default true), "pf" (the mailbox, new mails),
    "anhaenge": [{"name", "typ", "inhalt_b64"}] (5.41.0, see `_anhaenge_pruefen`),
    "von" (scoped keys only)}. For an unscoped key a `von` is ignored on purpose;
    a scoped key may name one of its `absender` addresses (default: the first)
    and nothing else (403).

    🔴 This sends real mail and cannot be taken back. The caller has to have
    the owner's yes; this function makes sure there is nothing to guess."""
    body = body if isinstance(body, dict) else {}
    art = body.get("art")
    if art not in ("antwort", "weiterleiten", "neu"):
        return _nein(FALSCHE_ART)
    pfs, fehler = _pf_wahl(body, bereich)
    if fehler:
        return _nein(fehler, art)
    # 🔑 The sender identity of a scoped key: one of ITS addresses, never another.
    von_scope = ""
    if bereich and bereich.get("absender"):
        wunsch = body.get("von")
        if wunsch in (None, ""):
            von_scope = bereich["absender"][0]
        else:
            teile = email.utils.getaddresses([wunsch]) if isinstance(wunsch, str) else []
            adr = teile[0][1].lower() if len(teile) == 1 else ""
            if adr not in bereich["absender"]:
                return _nein(VERBOTEN, art)
            von_scope = adr
    an, fehler = _empfaenger(body.get("an"))
    kopie, fehler2 = _empfaenger(body.get("kopie"))
    if fehler or fehler2:
        return _nein(fehler or fehler2, art)
    if len({a.lower() for _, a in an + kopie}) > SENDEN_EMPF_MAX:
        return _nein(ZU_VIELE, art)
    text = body.get("text")
    if text is not None and not isinstance(text, str):
        return _nein(KEIN_TEXT, art)
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    betreff = body.get("betreff")
    # One line: a line break in a subject would be a header of its own.
    betreff = " ".join(betreff.split()) if isinstance(betreff, str) else ""
    if len(text) > SENDEN_TEXT_MAX or len(betreff) > SENDEN_BETREFF_MAX:
        return _nein(ZU_LANG, art)
    # A forward carries the original, so it may go without a word of its own.
    # A reply or a new mail without text is never sent.
    if not text.strip() and art != "weiterleiten":
        return _nein(KEIN_TEXT, art)
    # 🔴 No recipient is ever guessed: only a reply has a natural one.
    if art != "antwort" and not an:
        return _nein(KEIN_EMPF, art)
    if art == "neu" and not betreff:
        return _nein(KEIN_BETREFF, art)
    anhaenge, fehler = _anhaenge_pruefen(body.get("anhaenge"))
    if fehler:
        return _nein(fehler, art)
    mid = ""
    if art == "neu":
        if not pfs:
            return _nein(KEIN_POSTFACH, art)
        pid = pfs[0]
    else:
        mid = _mid_sauber(body.get("message_id"))
        if not mid:
            return _nein(KEINE_ID, art)
        wo = _bekannt([mid])
        if mid not in wo:
            return dict(_nein(MAIL_FEHLT, art), message_id=mid)
        pid = wo[mid][0]
        if pid not in pfs:
            return dict(_nein(MAIL_FEHLT, art), message_id=mid)
    s = KL.smtp_zugang(pid) or {}
    if not s.get("server"):
        return _nein(KEIN_SMTP, art)
    with _F_SCHLOSS:
        jetzt = time.time()
        _GESENDET[:] = [t for t in _GESENDET if jetzt - t < 3600]
        if len(_GESENDET) >= SENDEN_JE_STUNDE:
            return _nein(GRENZE, art)

    einst = KL.einstellungen()
    # 🔑 `von` "" = the mailbox's main address; a reply takes the own address
    #    the original came in on (`antwortadresse`, main domain only). Never
    #    anything the caller wrote — `klient._absender_pruefen` checks it again.
    d = {"pf": pid, "von": "", "blind": "", "anhaenge": anhaenge, "uebernahme": []}
    zitat = ""
    if art != "neu":
        _, fehler, ordner, m = _live(mid, bereich=bereich)
        if fehler:
            return dict(_nein(fehler, art), message_id=mid)
        if art == "antwort":
            if not an:
                an = [("", a) for a in _antwort_an(m)]
            if not an:
                return dict(_nein(KEIN_EMPF, art), message_id=mid)
            if len({a.lower() for _, a in an + kopie}) > SENDEN_EMPF_MAX:
                return dict(_nein(ZU_VIELE, art), message_id=mid)
            betreff = KL._betreff_praefix(betreff or m.get("betreff") or "", KL.txt("k.re"))
            d["von"] = KL.antwortadresse(m, str(s.get("adresse") or ""))
            d["in_antwort_auf"] = (m.get("message_id") or "").strip()
            # As the page does it: the original gets its „answered" mark.
            d["quelle"] = {"ordner": ordner, "uid": m.get("uid")}
            if body.get("zitieren", True) is not False:
                zitat = KL._zitat_bauen(m, "antwort", einst)
        else:
            betreff = KL._betreff_praefix(betreff or m.get("betreff") or "", KL.txt("k.fwd"))
            zitat = KL._zitat_bauen(m, "weiter", einst)
            # Its attachments come along from the server, as the page forwards them.
            d["uebernahme"] = [dict(a, ordner=ordner, uid=m.get("uid"))
                               for a in m.get("anhaenge") or []]
    if von_scope:
        d["von"] = von_scope
    d.update(an=", ".join(email.utils.formataddr(x) for x in an),
             kopie=", ".join(email.utils.formataddr(x) for x in kopie),
             betreff=betreff, text=_mit_zitat(text, zitat, einst))

    with _F_SCHLOSS:
        _GESENDET.append(time.time())
    d["kopie_erzwingen"] = True      # 5.29.0: programme door -> copy always in the sent folder
    d["kanal"] = "lesezugang"
    try:
        erg = KL.senden(d)
    except Exception as e:
        erg = {"ok": False, "text": type(e).__name__}
    ok = bool(erg.get("ok"))
    n = len(an) + len(kopie)
    # The kind and the count only: no subject, no body, no address, no token.
    W.log("Lesezugang: senden (%s), %d Empfaenger, %d Anhaenge, %s"
          % (art, n, len(anhaenge), "gesendet" if ok else "fehlgeschlagen"))
    if ok:
        W.chronik("lesezugang_gesendet", n=n, text="%s an %d Empfänger (Lesezugang)" % (art, n))
    raus = {"ok": ok, "fassung": _version(), "gesendet": ok, "art": art,
            "an": [a for _, a in an], "kopie": [a for _, a in kopie], "betreff": betreff,
            "anhaenge": len(anhaenge)}
    if mid:
        raus["message_id"] = mid
    if ok:
        raus["hinweis"] = str(erg.get("text") or "")[:300]
    else:
        raus["fehler"], raus["grund"] = NICHT_GESENDET, str(erg.get("text") or "")[:200]
    return raus


def http_code(erg: dict) -> int:
    """The HTTP code for an answer of `mail` or `senden`."""
    return 200 if erg.get("ok") else FEHLER_CODE.get(erg.get("fehler"), 400)


def _version() -> str:
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return "?"


# ── Managing the key, from a shell inside the container ──────────────────────
if __name__ == "__main__":
    befehl = (sys.argv[1:] or ["stand"])[0]
    if W is None:
        sys.stderr.write("postwache.py not found next to this file\n")
        sys.exit(2)
    if befehl == "neu":
        # 🔑 stdout carries the token and NOTHING else, so it can be piped
        #    straight into the reader's secret file without ever being shown.
        sys.stdout.write(neu() + "\n")
        sys.stderr.write("read-only token created; it is shown only this once\n")
    elif befehl == "aus":
        aus()
        sys.stderr.write("read-only access switched off\n")
    elif befehl == "neu-aktion":
        # 🔑 The same rule for the action key: the token on stdout, alone, once.
        #    Running it again replaces the key (rotation); the old one stops working.
        sys.stdout.write(neu_aktion() + "\n")
        sys.stderr.write("action token (move to trash) created; it is shown only this once\n")
    elif befehl == "aus-aktion":
        aus_aktion()
        sys.stderr.write("action access switched off\n")
    elif befehl == "neu-bereich":
        # python3 lesezugang.py neu-bereich <name> lesen|aktion --ordner A,B [--absender x@d,y@d] [--pf id,id]
        args = sys.argv[2:]
        opt = {}
        for i, a in enumerate(args):
            if a.startswith("--") and i + 1 < len(args):
                opt[a[2:]] = args[i + 1]
        pos = [a for i, a in enumerate(args) if not a.startswith("--") and not (i and args[i - 1].startswith("--"))]
        try:
            if len(pos) != 2:
                raise ValueError("usage: neu-bereich <name> lesen|aktion --ordner A,B")
            teil = lambda k: [x for x in opt.get(k, "").split(",") if x.strip()]    # noqa: E731
            sys.stdout.write(neu_bereich(pos[0], pos[1], teil("ordner"), teil("absender"), teil("pf")) + "\n")
            sys.stderr.write("scoped %s token created; it is shown only this once\n" % pos[1])
        except ValueError as e:
            sys.stderr.write("%s\n" % e)
            sys.exit(2)
    elif befehl == "aus-bereich":
        ok = aus_bereich((sys.argv[2:] or [""])[0])
        sys.stderr.write("scope removed\n" if ok else "no such scope\n")
        sys.exit(0 if ok else 1)
    elif befehl == "stand":
        for tuer, datei in (("read", DATEI), ("action", AKTION_DATEI)):
            d = _lesen(datei)
            print("%s: %s" % (tuer, "on since %s" % d.get("angelegt") if d.get("sha256") else "off"))
        for n, b in sorted(_bereiche().items()):
            print("scope %s: %s | folders %s" % (n, "+".join(t for t in ("lesen", "aktion") if b.get(t)) or "off",
                                                 ",".join(b.get("ordner") or [])))
    else:
        sys.stderr.write("usage: lesezugang.py neu | aus | neu-aktion | aus-aktion | neu-bereich | aus-bereich | stand\n")
        sys.exit(2)

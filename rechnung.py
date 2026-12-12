#!/usr/bin/env python3
"""Invoice readers: the PDF of a charging invoice -> ONE neutral document.

A charging provider sends its monthly invoice as a mail with a PDF. This
module turns that PDF into the document the EV tracker's import takes
(`docs/charging-invoice.schema.json`, version 1): provider, a hash of the
invoice number, the billing period, one entry per charging session, an
optional base fee. It knows nothing about mailboxes and nothing about the
network: bytes (or text) in, a plain dict out. The mailbox side lives in
`rechnungsziel.py`.

🔑 READERS ARE REPLACEABLE, NAMES ARE NEUTRAL
Every invoice layout is one function in `LESER` that gets the PDF's text and
answers a dict or `None` (not my layout). Which provider a sender is, and which
reader belongs to it, is NOT in this file: it is the owner's private
configuration (`state/rechnungsziel.json`, an example is in the README).
Adding a layout = one function and one entry in `LESER`; nothing else moves.

  · `betreiber_pdf`  one monthly invoice per provider with a table of single
                     sessions: date, address, AC/DC, kWh, net, GROSS; below it
                     start / end / charging point. Prices are gross per session.
  · `karte_pdf`      the invoice of a charge card issued by a car maker: an
                     overview of the sessions with NET amounts (UTC time on the
                     newer layout), the VAT rate in the totals, an optional
                     monthly base fee with vouchers set against it.
  · `versorger_pdf`  the charge-card invoice of an energy supplier: a letter, a
                     table of positions, then a connection record per charging
                     point with one record per session (energy, idle fee). All
                     amounts GROSS, local times. A session that was cancelled
                     comes with a negative twin; together they are nothing and
                     are skipped and counted.

🔑 EMPTY LINES ARE SKIPPED, NOT SENT (`leerposten_trennen`)
A line with 0 kWh and 0 € carries nothing and the tracker's import refuses a
whole invoice for it; it is left out and counted. A line with an amount but no
energy is an error (`posten_ohne_energie`), never a guess.

🔴 A READER THAT IS NOT SURE SAYS SO, IT NEVER GUESSES
After reading, every document is checked against the invoice's own totals: the
sum of the sessions must equal the energy line (or net total minus base fee) of
the same invoice, to the cent plus rounding. A mismatch is an error
(`summe_passt_nicht`), not a document. A changed layout therefore shows up as a
red line on the page, never as wrong prices in somebody's logbook.

🔴 THE PDF IS FOREIGN TEXT
It is read with fixed patterns, never evaluated, never used as an instruction
and never copied further than the fields of the schema. The address of the
account holder, the customer number, the mandate and any account number are not
read at all: the patterns do not look at the lines they stand in. The invoice
number leaves this module only as its SHA-256.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from datetime import date, datetime, timedelta, timezone

SCHEMA_VERSION = 1
PDF_MAX = 8 * 1024 * 1024        # largest PDF read at all
TEXT_MAX = 400_000               # longest extracted text looked at
PDF_ZEIT = 25                    # seconds the text extraction may take
POSTEN_MAX = 500                 # the schema's limit per invoice

MONATE = {m: i for i, m in enumerate(
    ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
     "september", "oktober", "november", "dezember"), 1)}


class RechnungsFehler(Exception):
    """A document that cannot be trusted. `code` is machine readable."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


# ── The text of the PDF ───────────────────────────────────────────────────────
_WERKZEUG: list = []


def pdf_werkzeug() -> bool:
    """Is the text extraction available here (`pdftotext`, part of the image)?
    Asked once; the page asks every few seconds."""
    if not _WERKZEUG:
        try:
            subprocess.run(["pdftotext", "-v"], capture_output=True, timeout=5)
            _WERKZEUG.append(True)
        except (OSError, subprocess.SubprocessError):
            _WERKZEUG.append(False)
    return _WERKZEUG[0]


def pdf_text(roh: bytes) -> str:
    """The text of a PDF with its layout kept (columns stay columns).

    An argument list, never a shell; the PDF goes in through stdin and the text
    comes out through stdout, so no file with foreign content is ever written.
    Anything unusual (too large, not a PDF, tool missing, too slow) = "" — the
    caller treats that as „unreadable", with a reason of its own."""
    if not roh or len(roh) > PDF_MAX or not roh.lstrip()[:5] == b"%PDF-":
        return ""
    try:
        p = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
                           input=roh, capture_output=True, timeout=PDF_ZEIT)
    except (OSError, subprocess.SubprocessError):
        return ""
    if p.returncode != 0:
        return ""
    text = p.stdout.decode("utf-8", "replace").replace("\f", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)[:TEXT_MAX]


# ── Small readers ─────────────────────────────────────────────────────────────
def _zahl(s: str) -> float:
    """„1.234,56“ → 1234.56. ValueError when it is not a number."""
    s = (s or "").strip().replace(" ", "").replace(".", "").replace(",", ".")
    return float(s)


def _d(s: str) -> date:
    t, m, j = s.split(".")
    return date(int(j), int(m), int(t))


def _runden(x: float, n: int = 2) -> float:
    return round(x + 0.0, n) + 0.0


def _letzter_sonntag(jahr: int, monat: int) -> date:
    d = date(jahr, monat, 31)
    return d - timedelta(days=(d.weekday() + 1) % 7)


def _lokal_offset(dt: datetime) -> timezone:
    """Central European time for a wall-clock time, by the EU rule (summer time
    from the last Sunday of March 01:00 UTC to the last Sunday of October).
    Computed here so that no time-zone database is needed in the image. The one
    hour that happens twice on the autumn night is read as summer time."""
    anf = datetime.combine(_letzter_sonntag(dt.year, 3), datetime.min.time()) + timedelta(hours=3)
    end = datetime.combine(_letzter_sonntag(dt.year, 10), datetime.min.time()) + timedelta(hours=3)
    return timezone(timedelta(hours=2 if anf <= dt < end else 1))


def _iso_lokal(datum: str, uhr: str) -> str:
    """„10.10.2026“ + „13:59:14“ → ISO 8601 with the offset of that day."""
    teile = [int(x) for x in uhr.split(":")] + [0]
    dt = datetime.combine(_d(datum), datetime.min.time()) + timedelta(
        hours=teile[0], minutes=teile[1], seconds=teile[2])
    return dt.replace(tzinfo=_lokal_offset(dt)).isoformat(timespec="seconds")


def _iso_utc(datum: str, uhr: str) -> str:
    teile = [int(x) for x in uhr.split(":")] + [0]
    dt = datetime.combine(_d(datum), datetime.min.time()) + timedelta(
        hours=teile[0], minutes=teile[1], seconds=teile[2])
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


def _plus(iso: str, minuten: float) -> str:
    return (datetime.fromisoformat(iso) + timedelta(minutes=minuten)).isoformat(timespec="seconds")


def nummer_hash(nummer: str) -> str:
    """SHA-256 (lower case hex) of the invoice number as printed, blanks at the
    ends removed and runs of blanks inside folded to one. The number itself
    never leaves this module."""
    return hashlib.sha256(" ".join((nummer or "").split()).encode("utf-8")).hexdigest()


def _betraege(zeile: str, einheit: str) -> list:
    return [_zahl(x) for x in re.findall(r"(-?[\d.]*\d,\d+)\s*" + einheit, zeile)]


# ── Layout 1: a provider's monthly invoice with the single sessions ───────────
_A_KOPF = re.compile(
    r"^\s*(\d+)\s+(\d{2}\.\d{2}\.\d{4})\s+(.+?)\s+(AC|DC)\s+([A-Za-zäöüÄÖÜß]+)\s+"
    r"(-?[\d.]*\d,\d+)\s+kWh\s+(-?[\d.]*\d,\d+)\s*€\s+(-?[\d.]*\d,\d+)\s*€\s*$")
_A_ZEIT = re.compile(r"(Ladestart|Start):\s+(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2}(?::\d{2})?)"
                     r"(?:\s+Ladepunkt-ID:\s+(\S+))?")
_A_ENDE = re.compile(r"(Ladeende|Ende):\s+(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2}(?::\d{2})?)")
_A_TRANS = re.compile(r"Transaktions-ID:\s+(\S+)")
_A_PREIS = re.compile(r"Ladekosten für\s+([\d.]*\d,\d+)\s*kWh\s+zu\s+([\d.,]+)\s*ct/kWh")
_A_NR = re.compile(r"(?<![\d.,])(\d{2,4}(?: \d{2,4}){2,4})(?![\d.,])")
_A_BASIS = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})[^:\n]*:\s*(-?[\d.]*\d,\d+)\s*€")


def _nummer_neben(zeilen: list, marke: str, muster) -> str:
    """The value that stands BELOW a label in the right-hand column: look at the
    next few lines, but only from the label's column on, so that nothing of the
    letter on the left can be mistaken for it."""
    for i, z in enumerate(zeilen):
        if marke in z:
            sp = max(0, z.index(marke) - 12)
            for nachher in zeilen[i + 1:i + 5]:
                t = muster.search(nachher[sp:])
                if t:
                    return t.group(1)
            break
    return ""


def betreiber_pdf(text: str) -> dict | None:
    # An invoice without a single session (only a base fee) still has the
    # introduction that speaks of the „overview of the single sessions“.
    if "Einzelladevorgänge" not in text or "Rechnungs-Nr." not in text:
        return None
    zeilen = text.splitlines()
    nummer = _nummer_neben(zeilen, "Rechnungs-Nr.", _A_NR)
    if not nummer:
        raise RechnungsFehler("keine_nummer")
    # The period: „für Deutschland im Oktober 2026“.
    p = re.search(r"\bfür\s+[^\n]*?\bim\s+([A-Za-zäöüÄÖÜ]+)\s+(\d{4})", text)
    monat = MONATE.get((p.group(1).lower() if p else ""), 0)
    if not monat:
        raise RechnungsFehler("kein_zeitraum")
    jahr = int(p.group(2))
    von = date(jahr, monat, 1)
    bis = (date(jahr + (monat == 12), monat % 12 + 1, 1)) - timedelta(days=1)
    dat = re.search(r"(\d{1,2})\.\s+([A-Za-zäöüÄÖÜ]+)\s+(\d{4})", text)
    rdatum = ""
    if dat and MONATE.get(dat.group(2).lower()):
        rdatum = date(int(dat.group(3)), MONATE[dat.group(2).lower()], int(dat.group(1))).isoformat()

    # The totals (everything before the single sessions).
    kopf, _, _ = text.partition("Einzelladevorgänge im Detail")
    energie = None
    grundgebuehr = None
    endbetrag = None
    for z in kopf.splitlines():
        m = re.match(r"^\s*(Ladeenergie|Energie)\s+(-?[\d.]*\d,\d+)\s*€\s+(-?[\d.]*\d,\d+)\s*€\s+\((\d+)%\)\s+"
                     r"(-?[\d.]*\d,\d+)\s*€", z)
        if m:
            energie = _zahl(m.group(5))
        m = re.match(r"^\s*Grundgebühr\s+(-?[\d.]*\d,\d+)\s*€\s+(-?[\d.]*\d,\d+)\s*€\s+\((\d+)%\)\s+"
                     r"(-?[\d.]*\d,\d+)\s*€", z)
        if m:
            grundgebuehr = _zahl(m.group(4))
        m = re.match(r"^\s*Rechnungsendbetrag\s+(-?[\d.]*\d,\d+)\s*€", z)
        if m:
            endbetrag = _zahl(m.group(1))
    if endbetrag is None or (energie is None and "Einzelladevorgänge im Detail" in text):
        raise RechnungsFehler("summen_fehlen")
    energie = energie or 0.0

    posten, aktuell = [], None
    for z in text.partition("Einzelladevorgänge im Detail")[2].splitlines():
        k = _A_KOPF.match(z)
        if k:
            aktuell = {"nr": int(k.group(1)), "datum": k.group(2), "ort": k.group(3).strip(),
                       "art": k.group(4), "kostenart": k.group(5), "kwh": _zahl(k.group(6)),
                       "brutto": _zahl(k.group(8))}
            posten.append(aktuell)
            continue
        if aktuell is None:
            continue
        if "Ladestart" in z or re.search(r"\bStart:", z):
            t = _A_ZEIT.search(z)
            if t:
                aktuell["start"] = (t.group(2), t.group(3))
                aktuell["evse"] = (t.group(4) or "").strip()
        if "Ladeende" in z or re.search(r"\bEnde:", z):
            t = _A_ENDE.search(z)
            if t:
                aktuell["ende"] = (t.group(2), t.group(3))
        t = _A_TRANS.search(z)
        if t:
            aktuell["ref"] = t.group(1)
        t = _A_PREIS.search(z)
        if t:
            aktuell["kwh_genau"] = _zahl(t.group(1))
            aktuell["ct"] = _zahl(t.group(2))
    items = []
    for a in posten:
        if a["kostenart"].lower() != "energie":
            raise RechnungsFehler("unbekannte_kostenart", a["kostenart"][:30])
        if "start" not in a:
            raise RechnungsFehler("posten_ohne_start", str(a["nr"]))
        kwh = a["kwh"]
        if a.get("kwh_genau") and abs(a["kwh_genau"] - kwh) <= 0.01:
            kwh = a["kwh_genau"]             # the exact figure of the detail line
        it = {"start": _iso_lokal(*a["start"]), "kwh": _runden(kwh, 3),
              "price": _runden(a["brutto"]), "charge_type": a["art"]}
        if "ende" in a:
            it["end"] = _iso_lokal(*a["ende"])
        if a.get("ref"):
            it["ref"] = a["ref"][:64]
        if a.get("evse") and re.fullmatch(r"[A-Za-z0-9*]{5,40}", a["evse"]):
            it["evse_id"] = a["evse"]
        if a.get("ct"):
            it["unit_price"] = _runden(a["ct"] / 100.0, 4)
        ort = " ".join(a["ort"].split())[:120]
        if ort:
            it["location"] = ort
        items.append(it)
    # 🔴 The sum of the sessions must be the invoice's own energy line.
    summe = sum(i["price"] for i in items)
    if abs(summe - energie) > 0.02 + 0.01 * len(items):
        raise RechnungsFehler("summe_passt_nicht", "%.2f gegen %.2f" % (summe, energie))
    doc = {"schema_version": SCHEMA_VERSION, "nummer": nummer,
           "invoice": {"date": rdatum, "period": {"from": von.isoformat(), "to": bis.isoformat()},
                       "currency": "EUR", "total": _runden(endbetrag)},
           "items": items}
    if grundgebuehr and grundgebuehr > 0:
        # The base fee's own range: the lines of the „base fees“ overview with an
        # amount; without that overview the whole billing month.
        zeitr = [(_d(a), _d(b), _zahl(c)) for a, b, c in _A_BASIS.findall(text) if _zahl(c) > 0]
        if zeitr:
            doc["base_fee"] = {"amount": _runden(grundgebuehr),
                               "from": min(x[0] for x in zeitr).isoformat(),
                               "to": max(x[1] for x in zeitr).isoformat()}
        else:
            doc["base_fee"] = {"amount": _runden(grundgebuehr), "from": von.isoformat(),
                               "to": bis.isoformat()}
    return doc


# ── Layout 2: the charge card of a car maker, sessions with NET amounts ───────
_B_ZEILE = re.compile(
    r"^\s*(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})h\s+(.+?)\s{2,}([\d.]*\d,\d+)\s+kWh\s+(AC|DC)\s+(.*)$")


def karte_pdf(text: str) -> dict | None:
    if "Übersicht der Ladevorgänge" not in text and "Leistungsposition" not in text:
        return None
    if "Rechnungsnummer" not in text:
        return None
    n = re.search(r"Rechnungsnummer\s*\n\s*([A-Z]{2,5}\d{5,})", text)
    if not n:
        raise RechnungsFehler("keine_nummer")
    nummer = n.group(1)
    z = re.search(r"Zeitraum vom\s+(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})", text)
    if not z:
        raise RechnungsFehler("kein_zeitraum")
    von, bis = _d(z.group(1)), _d(z.group(2))
    dat = re.search(r"\bDatum\s+(\d{2}\.\d{2}\.\d{4})", text)
    rdatum = _d(dat.group(1)).isoformat() if dat else ""

    # Totals: VAT rate, net total, gross total — always the LAST EUR figure.
    ust, netto, brutto = None, None, None
    for zl in text.splitlines():
        m = re.search(r"Gesamtbetrag\s+\((\d+)%\s+MwSt", zl)
        if m:
            e = _betraege(zl, "EUR")
            if e:
                ust, netto = int(m.group(1)), e[-1]
        elif re.match(r"^\s*Gesamtbetrag\s+[\d.]*\d,\d+", zl):
            e = _betraege(zl, "EUR")
            if e:
                brutto = e[-1]
    if ust is None or netto is None or brutto is None:
        raise RechnungsFehler("summen_fehlen")
    faktor = 1 + ust / 100.0

    # Base fee and vouchers (the date range wraps onto the next line).
    grund, gutschein, bf_von, bf_bis = 0.0, 0.0, None, None
    zeilen = text.splitlines()
    for i, zl in enumerate(zeilen):
        m = re.search(r"(Grundgebühr|Verrechnete Gutscheine)\s+vom\s+(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})?", zl)
        if not m:
            continue
        e = _betraege(zl, "EUR")
        if not e:
            continue
        bis_t = m.group(3) or (re.match(r"\s*(\d{2}\.\d{2}\.\d{4})", zeilen[i + 1]).group(1)
                               if i + 1 < len(zeilen) and re.match(r"\s*(\d{2}\.\d{2}\.\d{4})", zeilen[i + 1]) else "")
        if m.group(1) == "Grundgebühr":
            grund += e[-1]
            bf_von, bf_bis = _d(m.group(2)), (_d(bis_t) if bis_t else bis)
        else:
            gutschein += e[-1]

    utc = "Datum/Uhrzeit (UTC)" in text
    items, offen = [], None
    uebersicht = text.partition("Übersicht der Ladevorgänge")[2] if "Übersicht der Ladevorgänge" in text else ""
    if not uebersicht and "Ladestation" in text:
        uebersicht = text.partition("Ladestation")[2]
    for zl in uebersicht.splitlines():
        m = _B_ZEILE.match(zl)
        if m:
            e = _betraege(m.group(6), "EUR")
            if not e:
                raise RechnungsFehler("posten_ohne_betrag", m.group(1))
            offen = {"datum": m.group(1), "uhr": m.group(2), "ort": m.group(3), "kwh": _zahl(m.group(4)),
                     "art": m.group(5), "netto": e[-1], "zusatz": 0.0, "dauer": None}
            # The 2022 layout carries the extra amount on the second line only.
            items.append(offen)
            continue
        if offen is None:
            continue
        d = re.search(r"(\d+):(\d{2})\s+hh:mm", zl)
        if d and offen["dauer"] is None:
            offen["dauer"] = int(d.group(1)) * 60 + int(d.group(2))
            e = _betraege(zl, "EUR")
            if e:
                offen["zusatz"] = e[0]
        m = re.match(r"^\s*([A-Z]{2})\s*\*\s*([A-Za-z0-9]+)\s*\*\s*([A-Za-z0-9]+)(?:\s*\*\s*([A-Za-z0-9]+))?\s*(\*?)\s*(?:\s{2,}.*)?$", zl)
        if m and "evse" not in offen and not m.group(5):
            offen["evse"] = "*".join(x for x in m.groups()[:4] if x)
    doc_items = []
    for a in items:
        start = (_iso_utc if utc else _iso_lokal)(a["datum"], a["uhr"])
        it = {"start": start, "kwh": _runden(a["kwh"], 3),
              "price": _runden(a["netto"] * faktor), "charge_type": a["art"]}
        if a["dauer"]:
            it["end"] = _plus(start, a["dauer"])
        if a["zusatz"] > 0:
            it["session_fee"] = _runden(a["zusatz"] * faktor)
        if a.get("evse") and re.fullmatch(r"[A-Za-z0-9*]{5,40}", a["evse"]):
            it["evse_id"] = a["evse"]
        ort = re.sub(r"\s+,", ",", " ".join(a["ort"].replace("|", ", ").split())).strip(" ,")[:120]
        if ort:
            it["location"] = ort
        doc_items.append(it)
    # One-off fees (activation, card …) are no sessions and no base fee: they
    # only take part in the check, so that an invoice made of them alone adds up.
    einmalig = sum(_betraege(zl, "EUR")[-1] for zl in zeilen
                   if re.match(r"^\s*[A-ZÄÖÜ][\wäöüß-]*(?:gebühr|kosten|entgelt)\s+-?[\d.]*\d,\d+\s*EUR", zl)
                   and " vom " not in zl and not zl.lstrip().startswith("Monatliche"))
    # 🔴 Sessions + base fee − vouchers + one-off fees must be the net total.
    abgerechnet = grund + gutschein
    summe_netto = sum(a["netto"] for a in items)
    if abs(summe_netto + abgerechnet + einmalig - netto) > 0.03 + 0.01 * len(items):
        raise RechnungsFehler("summe_passt_nicht",
                              "%.2f gegen %.2f" % (summe_netto + abgerechnet + einmalig, netto))
    doc = {"schema_version": SCHEMA_VERSION, "nummer": nummer,
           "invoice": {"date": rdatum, "period": {"from": von.isoformat(), "to": bis.isoformat()},
                       "currency": "EUR", "total": _runden(brutto)},
           "items": doc_items}
    if abgerechnet > 0.004:
        doc["base_fee"] = {"amount": _runden(abgerechnet * faktor),
                           "from": (bf_von or von).isoformat(), "to": (bf_bis or bis).isoformat()}
    return doc


# ── Layout 3: an energy supplier's charge-card invoice, one record per session ──
# A short letter, a table of positions, then a "connection record": per charging
# point a line with id, type (AC/DC), address and authorisation, below it the
# session id and the meter, below that the billed rows (energy, idle fee).
# Every amount on it is GROSS, times are local.
_C_NR = re.compile(r"Rechnungsnummer\s*\(RE\)\s*:\s*([A-Z0-9][A-Z0-9-]{3,30})")
_C_DATUM = re.compile(r"(?<![\w(])Datum:\s+(\d{2}\.\d{2}\.\d{4})")
_C_ZEIT = re.compile(r"Zeitraum von:\s+(\d{2}\.\d{2}\.\d{4})\s+bis:\s+(\d{2}\.\d{2}\.\d{4})")
_C_SUMME = re.compile(r"^\s*Rechnungsbetrag\s*\(Brutto\)\s+(-?[\d.]*\d,\d+)\s*EUR\s*$", re.M)
_C_EVSE = re.compile(r"^\s*([A-Z]{2}\*[A-Za-z0-9*]{2,40}?)\s+(AC|DC)\s+(.*)$")
_C_ID = re.compile(r"^\s*(\d{6,14})(?:\s{2,}(.*))?\s*$")
_C_ZEILE = re.compile(
    r"^\s*([A-Za-zäöüÄÖÜß]+)\s+(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})\s*-\s*(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})\s+"
    r"(-?[\d.]*\d(?:,\d+)?)\s+(kWh|Minuten|Min\.?|Stunden|Std\.?)\s+(-?[\d.,]*\d)\s*ct\s+(\d+)\s*%\s+"
    r"(-?[\d.]*\d,\d+)\s*€\s*$")
_C_METER = re.compile(r"\d[\d.]*,\d{3}\s*kWh\s*-\s*\d[\d.]*,\d{3}\s*kWh")


def versorger_pdf(text: str) -> dict | None:
    if "Einzelverbindungsnachweis" not in text or "Rechnungsnummer(RE)" not in text.replace(" (RE)", "(RE)"):
        return None
    n = _C_NR.search(text)
    if not n:
        raise RechnungsFehler("keine_nummer")
    z = _C_ZEIT.search(text)
    if not z:
        raise RechnungsFehler("kein_zeitraum")
    von, bis = _d(z.group(1)), _d(z.group(2))
    dat = _C_DATUM.search(text)
    rdatum = _d(dat.group(1)).isoformat() if dat else ""
    sm = _C_SUMME.search(text)
    if not sm:
        raise RechnungsFehler("summen_fehlen")
    brutto = _zahl(sm.group(1))

    # The connection record: sessions (by id), each with its billed rows.
    nachweis = text.partition("Einzelverbindungsnachweis")[2]
    sitzungen: list = []          # in order of appearance
    evse, art, ort, aktuell = "", "", "", None
    for zl in nachweis.splitlines():
        m = _C_EVSE.match(zl)
        if m:
            evse, art = m.group(1), m.group(2)
            teile = re.split(r"\s{2,}", m.group(3).strip())
            ort, aktuell = (teile[0] if teile else ""), None
            continue
        m = _C_ID.match(zl)
        if m:
            aktuell = {"id": m.group(1), "evse": evse, "art": art, "ort": ort, "zeilen": []}
            sitzungen.append(aktuell)
            rest = (m.group(2) or "").strip()
            erste = re.split(r"\s{2,}", rest)[0] if rest else ""
            # The address may wrap onto this line („..., DE-16356“ / „Ahrensfelde“).
            if erste and not _C_METER.search(erste) and re.fullmatch(r"[^\d,*][\w .'-]{1,40}", erste) \
                    and not re.search(r"-App$|^RFID|^App", erste):
                aktuell["ort"] = (ort + " " + erste).strip()
            continue
        m = _C_ZEILE.match(zl)
        if m and aktuell is not None:
            aktuell["zeilen"].append({"art": m.group(1), "von": (m.group(2), m.group(3)),
                                      "bis": (m.group(4), m.group(5)), "menge": _zahl(m.group(6)),
                                      "einheit": m.group(7), "ct": _zahl(m.group(8)),
                                      "brutto": _zahl(m.group(10))})
    items, uebersprungen = [], 0
    for a in sitzungen:
        energie = [r for r in a["zeilen"] if r["art"].lower() == "strombezug"]
        stand = [r for r in a["zeilen"] if r["art"].lower() in ("standgebühr", "blockiergebühr")]
        rest = [r for r in a["zeilen"] if r not in energie and r not in stand]
        if rest:
            raise RechnungsFehler("unbekannte_kostenart", rest[0]["art"][:30])
        if not energie:
            if stand:
                raise RechnungsFehler("posten_ohne_energie", a["id"][:20])
            continue
        if any(r["einheit"] != "kWh" for r in energie):
            raise RechnungsFehler("unbekannte_einheit", energie[0]["einheit"][:20])
        kwh = sum(r["menge"] for r in energie)
        preis = sum(r["brutto"] for r in energie)
        # 🔑 A cancelled session comes as the line and its negative twin: together
        #    they are nothing. Skipped and counted, never sent as two lines.
        if abs(kwh) < 0.01 and abs(preis) < 0.005 and not stand:
            uebersprungen += len(energie)
            continue
        if kwh <= 0 or preis < 0:
            raise RechnungsFehler("posten_ohne_energie", a["id"][:20])
        fee = sum(r["brutto"] for r in stand)
        pos = [r for r in energie if r["menge"] > 0] or energie
        start = _iso_lokal(*pos[0]["von"])
        it = {"start": start, "kwh": _runden(kwh, 3), "price": _runden(preis + fee), "charge_type": a["art"],
              "ref": a["id"][:64]}
        ende = max((_iso_lokal(*r["bis"]) for r in pos), default="")
        if ende:
            it["end"] = ende
        if fee > 0:
            it["blocking_fee"] = _runden(fee)
        if pos[0]["ct"] > 0:
            it["unit_price"] = _runden(pos[0]["ct"] / 100.0, 4)
        if re.fullmatch(r"[A-Za-z0-9*]{5,40}", a["evse"] or ""):
            it["evse_id"] = a["evse"]
        ort = " ".join((a["ort"] or "").split())[:120]
        if ort:
            it["location"] = ort
        items.append(it)
    # 🔴 The sessions (and idle fees) must be the invoice's own total.
    summe = sum(i["price"] for i in items)
    if abs(summe - brutto) > 0.02 + 0.01 * len(items):
        raise RechnungsFehler("summe_passt_nicht", "%.2f gegen %.2f" % (summe, brutto))
    doc = {"schema_version": SCHEMA_VERSION, "nummer": n.group(1),
           "invoice": {"date": rdatum, "period": {"from": von.isoformat(), "to": bis.isoformat()},
                       "currency": "EUR", "total": _runden(max(brutto, 0.0))},
           "items": items}
    if uebersprungen:
        doc["leer"] = uebersprungen          # counted with the empty lines by dokument()
    return doc


# The registry. Order matters only for detection; the layouts are distinct.
LESER = {"betreiber_pdf": betreiber_pdf, "karte_pdf": karte_pdf, "versorger_pdf": versorger_pdf}


def lesen(text: str, leser: str = "", anbieter: str = "") -> dict:
    """Text of an invoice → the document for the import (nothing sent).

    `leser` pins a layout (from the configuration); empty = try all of them.
    Raises `RechnungsFehler` when no layout fits or the sums do not add up."""
    if not text or not text.strip():
        raise RechnungsFehler("kein_text")
    namen = [leser] if leser else list(LESER)
    if leser and leser not in LESER:
        raise RechnungsFehler("leser_unbekannt", leser[:40])
    for name in namen:
        doc = LESER[name](text)
        if doc is not None:
            return dokument(doc, anbieter, name)
    raise RechnungsFehler("format_unbekannt")


def dokument(doc: dict, anbieter: str, leser: str = "") -> dict:
    """The reader's result → the schema's document (hash instead of the number).
    The reader's own name and the plain number stay out of the document."""
    anbieter = " ".join((anbieter or "").split())[:64]
    if not anbieter:
        raise RechnungsFehler("kein_anbieter")
    posten, leer = leerposten_trennen(doc["items"])
    leer += int(doc.get("leer") or 0)
    if len(posten) > POSTEN_MAX:
        raise RechnungsFehler("zu_viele_posten", str(len(posten)))
    inv = {k: v for k, v in doc["invoice"].items() if v not in ("", None)}
    inv["number_sha256"] = nummer_hash(doc["nummer"])
    out = {"schema_version": SCHEMA_VERSION, "provider": anbieter, "invoice": inv,
           "items": posten}
    if doc.get("base_fee"):
        out["base_fee"] = doc["base_fee"]
    if leer:
        # 🔑 Not part of the schema: the sender counts it and `_post` leaves every
        #    key that starts with an underscore at home.
        out["_uebersprungen"] = leer
    return out


def leerposten_trennen(items: list) -> tuple:
    """(sessions to hand over, number of empty lines skipped).

    An empty line (0 kWh AND 0 €: a session that was started and never charged,
    a cancelled line) carries nothing; the tracker's import refuses a whole
    invoice for it (`kwh` must be above 0). It is skipped here and counted, so
    that the protocol can say how many there were. A line with no energy but an
    amount is NOT empty: that is money nobody can file under a charge, and the
    reader says so (`posten_ohne_energie`) instead of sending an invoice the
    tracker would turn down."""
    posten, leer = [], 0
    for it in items:
        if (it.get("kwh") or 0) > 0:
            posten.append(it)
        elif abs(it.get("price") or 0) < 0.005 and abs(it.get("kwh") or 0) < 0.0005:
            leer += 1
        else:
            raise RechnungsFehler("posten_ohne_energie", str(it.get("start", ""))[:10])
    return posten, leer


def zaehlung(dok: dict) -> dict:
    """Sessions and sum of one document, for the page and the counting."""
    return {"posten": len(dok.get("items") or []),
            "summe": _runden(sum(i.get("price", 0) for i in dok.get("items") or [])),
            "kwh": _runden(sum(i.get("kwh", 0) for i in dok.get("items") or []), 3),
            "jahr": (dok.get("invoice", {}).get("period", {}).get("from") or "")[:4]}

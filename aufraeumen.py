#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tidy up per sender (5.46.0): „all mail from this sender" — look at it, mark it
read, or archive it — and take it back.

🔑 Nothing new is invented on the mail server. Three existing, tested doors do the
work: the client's folder search (`uids`), the flag door (`flagge`) and the move
door (`verschieben_viele`, MOVE where there is one, otherwise copy + tick off +
expunge in the source folder only). This module only decides WHICH mails and
remembers how to go back.

🔴 Never deletes. The two actions are „read" and „archive" (a move into the archive
folder). The bin and the final delete stay where they were: the delete button.

🔴 „From this sender" is the EXACT address. The server's FROM search is a
substring search („a@x.example" also finds „ba@x.example"); every candidate is
therefore read back by its header and only a mail whose address is the asked one
is touched.

🔑 The way back needs no list of numbers from the server: a mail that was moved
has a new number in the target folder. Before the move the target's UIDNEXT and
UIDVALIDITY are written down; whatever from this sender stands in the target at
or above that number afterwards IS what was moved (UIDs only ever grow). If the
folder was rebuilt meanwhile (UIDVALIDITY changed) the way back is refused, never
guessed.
"""
from __future__ import annotations

import re

import klient as KL

# One action never touches more than this — a sender with a hundred thousand
# mails is a mailing list, not a clean-up, and a band that promises „undo" must
# be able to keep the promise.
HOECHSTENS = 2000
# Seconds the page shows the „undo" band. The answer carries it so that page and
# test bench read the same number.
RUECKGAENGIG_SEKUNDEN = 10
ADRESSE = re.compile(r"^[^\s\"\\<>()]{1,120}@[^\s\"\\<>()]{1,120}$")
# Folders where „archive" makes no sense: you are already there, or it is a place
# with its own meaning.
KEIN_ARCHIV_AUS = ("archiv", "papierkorb", "spam", "gesendet", "entwuerfe")


def _adresse(d: dict) -> str:
    a = str(d.get("adresse") or "").strip().lower()
    return a if ADRESSE.match(a) else ""


def _ordner_rolle(pf_id: str, ordner: str) -> str:
    for o in KL.tu(pf_id, lambda k: k.baum()):
        if o.get("name") == ordner:
            return o.get("rolle") or ""
    return ""


def _stand(k, ordner: str):
    """(UIDVALIDITY, UIDNEXT) of a folder by STATUS — or None."""
    try:
        typ, dat = k.m.status(k._zitat(ordner), "(UIDNEXT UIDVALIDITY)")
    except Exception:                                     # noqa: BLE001
        return None
    if typ != "OK" or not dat or not dat[0]:
        return None
    s = dat[0].decode("utf-8", "replace") if isinstance(dat[0], bytes) else str(dat[0])
    n = re.search(r"\bUIDNEXT\s+(\d+)", s, re.I)
    v = re.search(r"\bUIDVALIDITY\s+(\d+)", s, re.I)
    return (int(v.group(1)), int(n.group(1))) if n and v else None


def _von_absender(k, ordner: str, adresse: str, sieb: str = "") -> list:
    """UIDs in `ordner` whose From address IS `adresse`, newest first — read back
    from the headers, not taken from the substring search."""
    uids, _ = k.uids(ordner, sieb, adresse, "von")
    uids = list(uids)[:HOECHSTENS * 2]
    if not uids:
        return []
    koepfe = k.koepfe(uids, nur_kopf=True) or {}
    echt = [u for u in uids
            if str((koepfe.get(u) or {}).get("adresse") or "").lower() == adresse]
    return echt[:HOECHSTENS]


def zaehlen(d: dict) -> dict:
    """How much is there from this sender in this folder, and how much of it is
    unread. Reads only."""
    pf_id = str(d.get("pf") or "")
    ordner = str(d.get("ordner") or "INBOX")
    adresse = _adresse(d)
    if not adresse:
        return {"ok": False, "text": KL.txt("k.auf_adresse")}

    def arbeit(k):
        alle = _von_absender(k, ordner, adresse)
        ungelesen = _von_absender(k, ordner, adresse, "ungelesen") if alle else []
        return alle, ungelesen
    alle, ungelesen = KL.tu(pf_id, arbeit)
    return {"ok": True, "adresse": adresse, "gesamt": len(alle),
            "ungelesen": len(ungelesen), "grenze": len(alle) >= HOECHSTENS,
            "sekunden": RUECKGAENGIG_SEKUNDEN}


def _archiv_ordner(pf_id: str) -> str:
    ziel = KL._rollen_ordner(pf_id, "archiv")
    if ziel:
        return ziel
    # No archive yet: make the one every client makes. It is recognised by its
    # name from then on.
    neu = KL.tu(pf_id, lambda k: k.ordner_neu("Archive"))
    return neu.get("name") or ""


def ausfuehren(d: dict) -> dict:
    """`was` = „gelesen" (mark every unread mail of the sender as read) or
    „archiv" (move every mail of the sender into the archive folder). The answer
    carries `rueck`: what `zurueck()` needs to undo exactly this."""
    pf_id = str(d.get("pf") or "")
    ordner = str(d.get("ordner") or "INBOX")
    adresse = _adresse(d)
    was = str(d.get("was") or "")
    if not adresse or was not in ("gelesen", "archiv"):
        return {"ok": False, "text": KL.txt("k.auf_adresse")}

    if was == "gelesen":
        # 🔴 `KL.tu` runs the job a second time when the connection broke. The list
        # of unread mails is made on the FIRST try only and kept out here: on the
        # second try the mails already marked would no longer be „unread", and the
        # way back would miss them.
        zust: dict = {}

        def arbeit(k):
            if "uids" not in zust:
                zust["uids"] = _von_absender(k, ordner, adresse, "ungelesen")
            uids = zust["uids"]
            if not uids:
                return [], 0
            return uids, k.flagge(ordner, uids, "\\Seen", True)
        uids, n = KL.tu(pf_id, arbeit)
        if not uids:
            return {"ok": False, "text": KL.txt("k.auf_nichts")}
        return {"ok": bool(n), "n": n, "sekunden": RUECKGAENGIG_SEKUNDEN,
                "text": KL.txt("k.auf_gelesen", n=n, a=adresse),
                "rueck": {"was": "gelesen", "ordner": ordner, "uids": uids[:n]}}

    if _ordner_rolle(pf_id, ordner) in KEIN_ARCHIV_AUS:
        return {"ok": False, "text": KL.txt("k.auf_kein_archiv")}
    ziel = _archiv_ordner(pf_id)
    if not ziel or ziel == ordner:
        return {"ok": False, "text": KL.txt("k.auf_kein_archiv")}

    # 🔴 `KL.tu` runs the job a second time when the connection broke in the middle
    # of the move. The mark (UIDVALIDITY, UIDNEXT of the archive) and the number
    # of mails are taken on the FIRST try only and kept out here — read again,
    # UIDNEXT would already be higher and the mails moved so far would be lost to
    # the way back. What was moved is counted at the end from the archive itself.
    zust: dict = {}

    def arbeit(k):
        if "stand" not in zust:
            uids = _von_absender(k, ordner, adresse)
            if not uids:
                return 0, {"ok": False, "n": 0}
            stand = _stand(k, ziel)
            if stand is None:
                # Without the mark there is no safe way back — then no way forth.
                return 0, {"ok": False, "n": 0, "kein_stand": True}
            zust["stand"], zust["gesamt"] = stand, len(uids)
        else:
            uids = _von_absender(k, ordner, adresse)       # what is left
        erg = k.verschieben_viele(ordner, uids, ziel) if uids else {"ok": True, "n": 0}
        drin = [u for u in _von_absender(k, ziel, adresse) if u >= zust["stand"][1]]
        return len(drin), erg
    n, erg = KL.tu(pf_id, arbeit)
    stand = zust.get("stand")
    if stand is None and not erg.get("kein_stand"):
        return {"ok": False, "text": KL.txt("k.auf_nichts")}
    if not n:
        return {"ok": False, "text": KL.txt("k.auf_fehl")}
    erg = {"ok": True, "n": n}
    if KL.W is not None:
        KL.W.chronik("klient_aufgeraeumt", n=erg["n"],
                     text="%d nach %s" % (erg["n"], KL.utf7_dekodieren(ziel)))
    return {"ok": True, "n": erg["n"], "sekunden": RUECKGAENGIG_SEKUNDEN,
            "text": KL.txt("k.auf_archiviert", n=erg["n"], a=adresse,
                           o=KL.utf7_dekodieren(ziel)),
            "rueck": {"was": "archiv", "ordner": ordner, "ziel": ziel,
                      "adresse": adresse, "validity": stand[0], "ab": stand[1]}}


def zurueck(d: dict) -> dict:
    """Take back what `ausfuehren()` did — the token comes from its answer."""
    pf_id = str(d.get("pf") or "")
    r = d.get("rueck")
    if not isinstance(r, dict):
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}
    ordner = str(r.get("ordner") or "")
    if not ordner:
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}

    if r.get("was") == "gelesen":
        uids = [int(u) for u in (r.get("uids") or []) if str(u).isdigit()][:HOECHSTENS]
        if not uids:
            return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}
        # The list is the same on every try (it comes from the token), so a second
        # try after a broken connection simply finishes the rest.
        n = KL.tu(pf_id, lambda k: k.flagge(ordner, uids, "\\Seen", False))
        return {"ok": bool(n), "n": n, "text": KL.txt("k.auf_zurueck_gelesen", n=n)}

    if r.get("was") != "archiv":
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}
    ziel = str(r.get("ziel") or "")
    adresse = str(r.get("adresse") or "").lower()
    try:
        ab, validity = int(r.get("ab")), int(r.get("validity"))
    except (TypeError, ValueError):
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}
    if not ziel or not ADRESSE.match(adresse):
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}

    # 🔴 Same rule as in `ausfuehren`: a second try after a broken connection must
    # not report only its own half, nor „not possible" when the first half went.
    zust: dict = {}

    def arbeit(k):
        stand = _stand(k, ziel)
        if stand is None or stand[0] != validity:
            return None
        uids = [u for u in _von_absender(k, ziel, adresse) if u >= ab]
        if "gesamt" not in zust:
            if not uids:
                return []
            zust["gesamt"] = len(uids)
        erg = k.verschieben_viele(ziel, uids, ordner) if uids else {"ok": True}
        rest = [u for u in _von_absender(k, ziel, adresse) if u >= ab]
        return {"ok": len(rest) < zust["gesamt"], "n": zust["gesamt"] - len(rest)}
    erg = KL.tu(pf_id, arbeit)
    if erg is None or isinstance(erg, list) or not erg.get("ok"):
        return {"ok": False, "text": KL.txt("k.auf_zurueck_fehl")}
    return {"ok": True, "n": erg["n"],
            "text": KL.txt("k.auf_zurueck_archiv", n=erg["n"],
                           o=KL.utf7_dekodieren(ordner))}

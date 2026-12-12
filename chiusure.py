"""Chiusure della Tangenziale di Napoli, lette dagli avvisi settimanali del sito ufficiale.

Salva in data/chiusure_tangenziale.json le notti con chiusure (da oggi in poi).
Se il sito non risponde o cambia formato, tiene il file precedente e non blocca il resto.
"""
import json
import os
import re
import sys
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

from comune import DATI_BASE, SUFFISSO, ora_locale

SITO = "https://www.tangenzialedinapoli.it"
PAGINA_VIABILITA = SITO + "/viabilit%C3%A0"
FILE = DATI_BASE / "chiusure_tangenziale.json"   # comune a tutti i percorsi
AVVISI_DA_LEGGERE = 3
HEADERS = {"User-Agent": "Mozilla/5.0 (traffico personale; GitHub Actions)"}

MESI = {m: i for i, m in enumerate(["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
                                     "settembre", "ottobre", "novembre", "dicembre"], start=1)}
RE_NOTTE = re.compile(r"notte\s+tra\s+\D*?(\d{1,2})(?:\s+(" + "|".join(MESI) + r"))?\s+e\s+\D*?(\d{1,2})\s+("
                      + "|".join(MESI) + r")(?:\s+(\d{4}))?", re.I)
RE_ORARIO = re.compile(r"dalle\s+ore\s+(\d{1,2})[:.](\d{2}).*?alle\s+ore\s+(\d{1,2})[:.](\d{2})", re.I)
RE_LUOGO = re.compile(r"^(gallerie|galleria|sottopasso|viadotto|svincoli|svincolo)\b", re.I)
BLOCCHI = {"p", "li", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr", "section", "article"}


class Testo(HTMLParser):
    """Testo della pagina, una riga per paragrafo o voce di elenco."""

    def __init__(self):
        super().__init__()
        self.righe, self.buf, self.salta = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.salta += 1
        elif tag in BLOCCHI:
            self._a_capo()

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.salta = max(0, self.salta - 1)
        elif tag in BLOCCHI:
            self._a_capo()

    def handle_data(self, data):
        if not self.salta:
            self.buf.append(data)

    def _a_capo(self):
        riga = re.sub(r"\s+", " ", "".join(self.buf)).strip(" -–• ")
        if riga:
            self.righe.append(riga)
        self.buf = []

    def testo(self) -> list[str]:
        self._a_capo()
        return self.righe


class Link(HTMLParser):
    def __init__(self):
        super().__init__()
        self.link = []

    def handle_starttag(self, tag, attrs):
        h = dict(attrs).get("href") if tag == "a" else None
        if h and re.search(r"/w/(aggiornamento-)?chiusure", h, re.I):
            u = urljoin(SITO, h.split("?")[0])
            if u not in self.link:
                self.link.append(u)


def scarica(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    r.encoding = r.encoding or "utf-8"
    return r.text


def _data(giorno: str, mese: str, anno: str | None, oggi: date) -> date:
    m = MESI[mese.lower()]
    a = int(anno) if anno else oggi.year + (1 if m < oggi.month - 6 else 0)
    return date(a, m, int(giorno))


def _pulisci(s: str) -> str:
    s = re.sub(r"\s+", " ", s.replace("’", "'")).strip(" ;.:")
    s = re.sub(r"\bin direzione est/autostrade\b", "verso Autostrade", s, flags=re.I)
    s = re.sub(r"\bin direzione ovest/pozzuoli\b", "verso Pozzuoli", s, flags=re.I)
    return s


def analizza(righe: list[str], oggi: date) -> list[dict]:
    """Ogni notte con i luoghi chiusi, i loro orari e le singole chiusure."""
    notti, notte, voce = [], None, None
    for riga in righe:
        m = RE_NOTTE.search(riga)
        if m and len(riga) < 120:
            g1, m1, g2, m2, anno = m.groups()
            al = _data(g2, m2, anno, oggi)
            dal = _data(g1, m1 or m2, anno, oggi)
            if dal > al:   # es. "tra 31 dicembre e 1 gennaio" senza mese nel primo giorno
                dal = dal.replace(year=dal.year - 1)
            notte = {"dal": dal.isoformat(), "al": al.isoformat(), "voci": []}
            notti.append(notte)
            voce = None
            continue
        if notte is None:
            continue
        if RE_LUOGO.match(riga) and len(riga) < 80:
            voce = {"luogo": _pulisci(riga.replace('"', "").replace("“", "").replace("”", "")), "orario": None, "chiusure": []}
            notte["voci"].append(voce)
            continue
        o = RE_ORARIO.search(riga)
        if o:
            h1, mi1, h2, mi2 = o.groups()
            orario = f"{int(h1):02d}:{mi1}–{int(h2):02d}:{mi2}"
            if voce is None:
                voce = {"luogo": "", "orario": None, "chiusure": []}
                notte["voci"].append(voce)
            voce["orario"] = voce["orario"] or orario
            continue
        riga = riga.replace("\u2019", "'")
        if re.match(r"chiusur", riga, re.I) and not re.search(r"area di servizio", riga, re.I):
            if voce is None:
                voce = {"luogo": "", "orario": None, "chiusure": []}
                notte["voci"].append(voce)
            testo = _pulisci(re.sub(r"^chiusura\s+(dell'|della|dello|delle|degli|dei|del)\s*", "", riga, flags=re.I))
            if testo and testo not in voce["chiusure"]:
                voce["chiusure"].append(testo[:160])
    for n in notti:
        n["voci"] = [v for v in n["voci"] if v["chiusure"]]
    return [n for n in notti if n["voci"]]


def sul_percorso(voce: dict) -> bool:
    # dal secret TANGENZIALE_PERCORSO (es. "SvincoloA, SvincoloB"): il repository è pubblico
    nomi = [s.strip().lower() for s in os.environ.get("TANGENZIALE_PERCORSO" + SUFFISSO, "").split(",") if s.strip()]
    if not nomi:
        return True
    testo = (voce["luogo"] + " " + " ".join(voce["chiusure"])).lower()
    return any(n in testo for n in nomi)


def main() -> None:
    oggi = ora_locale().date()
    try:
        lp = Link()
        lp.feed(scarica(PAGINA_VIABILITA))
        avvisi = lp.link[:AVVISI_DA_LEGGERE]
        if not avvisi:
            raise ValueError("nessun avviso di chiusura trovato nella pagina Viabilità")
        notti = {}
        for url in avvisi:   # il primo è il più recente: in caso di doppioni vince lui
            t = Testo()
            t.feed(scarica(url))
            for n in analizza(t.testo(), oggi):
                notti.setdefault((n["dal"], n["al"]), n)
    except Exception as e:  # il sito non deve mai bloccare la previsione
        print(f"Chiusure Tangenziale non aggiornate: {e}")
        return
    futuro = sorted((n for n in notti.values() if n["al"] >= oggi.isoformat()), key=lambda n: n["dal"])
    DATI_BASE.mkdir(exist_ok=True)
    FILE.write_text(json.dumps({"aggiornato_il": ora_locale().isoformat(timespec="minutes"), "notti": futuro},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Chiusure Tangenziale: {len(futuro)} notti da oggi in poi (da {len(avvisi)} avvisi).")


def leggi() -> list[dict]:
    """Notti con chiusure da stasera in poi (per la dashboard)."""
    try:
        dati = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    oggi = ora_locale().date().isoformat()
    notti = [n for n in dati.get("notti", []) if n["al"] > oggi]
    for n in notti:
        n["voci"] = [dict(v, sul_percorso=True) for v in n["voci"] if sul_percorso(v)]
    return [n for n in notti if n["voci"]]


if __name__ == "__main__":
    main()
    sys.exit(0)

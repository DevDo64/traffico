"""Rileva il tempo di percorrenza attuale (andata e ritorno) e lo aggiunge allo storico.

Viene lanciato ogni 15 minuti da GitHub Actions; fuori dalle fasce orarie non fa nulla.
Uso manuale:  python raccolta.py [--forza]
"""
import csv
import sys

from comune import DATI, DIREZIONI, estremi, festivo, giorno_lavorativo, ora_locale, percorso, slot_piu_vicino, vacanza_scolastica

FILE = DATI / "rilevamenti.csv"
CAMPI = ["timestamp", "data", "giorno_settimana", "slot", "direzione", "durata_min",
         "senza_traffico_min", "tipico_min", "ritardo_min", "distanza_km", "festivo", "vacanza_scolastica"]


def main() -> None:
    forza = "--forza" in sys.argv
    adesso = ora_locale()
    slot = slot_piu_vicino(adesso)
    if not forza and (slot is None or not giorno_lavorativo(adesso.date())):
        print(f"{adesso:%a %d/%m %H:%M}: fuori dalle fasce di raccolta, niente da fare.")
        return
    if slot is None:
        slot = f"{adesso:%H:%M}"

    DATI.mkdir(exist_ok=True)
    gia_presenti = set()
    if FILE.exists():
        with FILE.open(encoding="utf-8") as f:
            gia_presenti = {(r["data"], r["slot"], r["direzione"]) for r in csv.DictReader(f)}

    righe = []
    punti = estremi()
    for direzione in DIREZIONI:
        chiave = (adesso.date().isoformat(), slot, direzione)
        if chiave in gia_presenti and not forza:
            continue
        r = percorso(*punti[direzione])
        righe.append({
            "timestamp": adesso.isoformat(timespec="seconds"),
            "data": adesso.date().isoformat(),
            "giorno_settimana": adesso.weekday(),
            "slot": slot,
            "direzione": direzione,
            **r,
            "festivo": festivo(adesso.date()) or "",
            "vacanza_scolastica": vacanza_scolastica(adesso.date()) or "",
        })
        print(f"{slot} {direzione}: {r['durata_min']} min (senza traffico {r['senza_traffico_min']})")

    if not righe:
        print("Slot già rilevato, niente da aggiungere.")
        return
    nuovo = not FILE.exists()
    with FILE.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI)
        if nuovo:
            w.writeheader()
        w.writerows(righe)


if __name__ == "__main__":
    main()

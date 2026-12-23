"""Rileva il tempo di percorrenza attuale (andata e ritorno) e lo aggiunge allo storico.
Registra anche la pioggia del momento e gli incidenti in corso sul percorso: quelli veri
(incidente, chiusura, veicolo in panne...) che stanno sul tracciato marcano il rilevamento,
che poi non viene usato per costruire le previsioni.

Viene lanciato ogni 15 minuti da GitHub Actions; fuori dalle fasce orarie non fa nulla.
Uso manuale:  python raccolta.py [--forza]
"""
import csv
import json
import sys

from comune import (QuotaEsaurita, segna_quota, giorno_lavorativo, scarica_incidenti, PERCORSO_ID, percorso_configurato, CONFIG, DATI, DIREZIONI, estremi, evento_attivo, festivo, giorno_lavorativo,
                    incidenti_sul_percorso, ora_locale, percorso, pioggia_adesso, slot_piu_vicino,
                    vacanza_scolastica)

FILE = DATI / "rilevamenti.csv"
FILE_ADESSO = DATI / "adesso.json"
CAMPI = ["timestamp", "data", "giorno_settimana", "slot", "direzione", "durata_min",
         "senza_traffico_min", "tipico_min", "ritardo_min", "distanza_km", "festivo", "vacanza_scolastica",
         "pioggia_mm", "evento", "incidenti", "ritardo_incidenti_min", "incidenti_rilevanti"]


def leggi_storico() -> list[dict]:
    if not FILE.exists():
        return []
    with FILE.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def assicura_intestazione(righe_esistenti: list[dict]) -> None:
    """Se il file ha le colonne della versione precedente, lo riscrive con quelle nuove (vuote)."""
    if not FILE.exists():
        return
    with FILE.open(encoding="utf-8") as f:
        intestazione = next(csv.reader(f), [])
    if intestazione != CAMPI:
        with FILE.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAMPI, extrasaction="ignore")
            w.writeheader()
            w.writerows({k: r.get(k, "") for k in CAMPI} for r in righe_esistenti)


def main() -> None:
    if not percorso_configurato():
        print(f"Percorso {PERCORSO_ID}: indirizzi non impostati nei secret, salto.")
        return
    forza = "--forza" in sys.argv
    adesso = ora_locale()
    oggi = adesso.date()
    slot = slot_piu_vicino(adesso)
    if not forza and slot is None:
        print(f"{adesso:%a %d/%m %H:%M}: fuori dalle fasce di raccolta, niente da fare.")
        return
    if slot is None:
        slot = f"{adesso:%H:%M}"

    DATI.mkdir(parents=True, exist_ok=True)
    storico = leggi_storico()
    assicura_intestazione(storico)
    gia_presenti = {(r["data"], r["slot"], r["direzione"]) for r in storico}

    pioggia = pioggia_adesso()
    evento = evento_attivo(oggi, slot)
    punti = estremi()
    righe, stato_adesso = [], {"timestamp": adesso.isoformat(timespec="seconds"), "slot": slot,
                               "pioggia_mm": pioggia, "direzioni": {}}
    tempi = {d: percorso(*punti[d], con_punti=True) for d in DIREZIONI}
    # incidenti: una sola richiesta per andata e ritorno, e solo nei giorni lavorativi
    # (la quota gratuita TomTom per gli incidenti è di 2.500 richieste al mese)
    dati_inc = None
    if giorno_lavorativo(oggi) or CONFIG.get("incidenti_nel_weekend", False):
        try:
            dati_inc = scarica_incidenti([p for d in DIREZIONI for p in tempi[d]["_punti"]])
        except Exception as e:   # gli incidenti sono un di più: se TomTom non risponde, si va avanti
            print(f"Incidenti non disponibili: {e}")
    for direzione in DIREZIONI:
        r = tempi[direzione]
        pts = r.pop("_punti")
        incidenti = incidenti_sul_percorso(pts, dati=dati_inc) if dati_inc is not None else None
        if not CONFIG.get("mostra_strade_incidenti", False) and incidenti:
            for i in incidenti:   # repository pubblico: niente nomi di strade, salvo scelta esplicita
                i["da"] = i["a"] = i["strade"] = ""
        stato_adesso["direzioni"][direzione] = {**r, "incidenti": incidenti}

        if (oggi.isoformat(), slot, direzione) in gia_presenti and not forza:
            continue
        righe.append({
            "timestamp": adesso.isoformat(timespec="seconds"),
            "data": oggi.isoformat(),
            "giorno_settimana": adesso.weekday(),
            "slot": slot,
            "direzione": direzione,
            **r,
            "festivo": festivo(oggi) or "",
            "vacanza_scolastica": vacanza_scolastica(oggi) or "",
            "pioggia_mm": "" if pioggia is None else pioggia,
            "evento": evento["nome"] if evento else "",
            "incidenti": "" if incidenti is None else len(incidenti),
            "ritardo_incidenti_min": "" if incidenti is None else round(sum(i["ritardo_min"] for i in incidenti), 1),
            # incidenti veri sul percorso (non le code): questo rilevamento resta fuori dallo storico delle previsioni
            "incidenti_rilevanti": "" if incidenti is None else sum(i["rilevante"] for i in incidenti),
        })
        n_inc = "?" if incidenti is None else f"{sum(i['rilevante'] for i in incidenti)} sul percorso su {len(incidenti)} segnalazioni"
        print(f"{slot} {direzione}: {r['durata_min']} min (senza traffico {r['senza_traffico_min']}), "
              f"incidenti {n_inc}, pioggia {pioggia}")

    FILE_ADESSO.write_text(json.dumps(stato_adesso, ensure_ascii=False, indent=1), encoding="utf-8")
    if not righe:
        print("Slot già rilevato, aggiornato solo lo stato attuale.")
        return
    nuovo = not FILE.exists()
    with FILE.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI)
        if nuovo:
            w.writeheader()
        w.writerows(righe)


if __name__ == "__main__":
    try:
        main()
        segna_quota(False)
    except QuotaEsaurita:
        print("Crediti TomTom del mese esauriti: raccolta in pausa fino al rinnovo della quota.")

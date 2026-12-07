"""Calcola la previsione del traffico per i prossimi giorni lavorativi e genera la dashboard.

  python previsione.py --scarica   chiede a TomTom la stima per i prossimi giorni (1 volta al giorno)
  python previsione.py             ricalcola la previsione e la dashboard senza chiamare TomTom

La previsione unisce due fonti:
  1. lo storico raccolto da raccolta.py su questo percorso (stesso giorno della settimana e orario);
  2. la stima TomTom per data e ora future, corretta con lo scarto medio osservato sul percorso.
Più settimane di storico ci sono, più pesa lo storico rispetto a TomTom.
"""
import csv
import json
import statistics
import sys
from datetime import date, datetime, timedelta

from comune import (CARTELLA, CONFIG, DATI, DIREZIONI, DOCS, TZ, estremi, fascia_di, festivo, giorno_lavorativo,
                    hhmm_a_minuti, ora_locale, percorso, slot_di_raccolta, vacanza_scolastica)

FILE_RILEVAMENTI = DATI / "rilevamenti.csv"
FILE_TOMTOM = DATI / "previsioni_tomtom.csv"
CAMPI_TOMTOM = ["data", "slot", "direzione", "tomtom_min", "scaricato_il"]
GIORNI_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
MESI_IT = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
SETTIMANE_STORICO = 10        # si usano solo le ultime N settimane
PESO_MEZZO = 4                # con 4 giorni di storico sullo stesso slot, storico e TomTom pesano uguale


def leggi_csv(percorso_file):
    if not percorso_file.exists():
        return []
    with percorso_file.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def giorni_da_prevedere(adesso: datetime) -> list[date]:
    giorni, g = [], adesso.date()
    fine_ultima_fascia = max(hhmm_a_minuti(f["raccolta_a"]) for f in CONFIG["fasce"])
    if adesso.hour * 60 + adesso.minute > fine_ultima_fascia:
        g += timedelta(days=1)
    while len(giorni) < CONFIG["giorni_previsione"]:
        if giorno_lavorativo(g):
            giorni.append(g)
        g += timedelta(days=1)
    return giorni


def scarica_tomtom(giorni: list[date]) -> None:
    adesso = ora_locale()
    vecchie = [r for r in leggi_csv(FILE_TOMTOM) if date.fromisoformat(r["data"]) >= adesso.date()]
    indice = {(r["data"], r["slot"], r["direzione"]): r for r in vecchie}
    punti = estremi()
    nuove = 0
    for g in giorni:
        for slot in slot_di_raccolta():
            h, m = map(int, slot.split(":"))
            quando = datetime(g.year, g.month, g.day, h, m, tzinfo=TZ)
            if quando <= adesso + timedelta(minutes=2):
                continue   # TomTom accetta solo partenze future
            for d in DIREZIONI:
                r = percorso(*punti[d], partenza=quando)
                indice[(g.isoformat(), slot, d)] = {
                    "data": g.isoformat(), "slot": slot, "direzione": d,
                    "tomtom_min": r["durata_min"], "scaricato_il": adesso.isoformat(timespec="seconds"),
                }
                nuove += 1
    DATI.mkdir(exist_ok=True)
    with FILE_TOMTOM.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI_TOMTOM)
        w.writeheader()
        w.writerows(sorted(indice.values(), key=lambda r: (r["data"], r["slot"], r["direzione"])))
    print(f"Stime TomTom scaricate: {nuove}")


def percentile(valori, p):
    v = sorted(valori)
    if not v:
        return None
    k = (len(v) - 1) * p
    i = int(k)
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * (k - i)


def fattore_correzione(storico, direzione):
    """Di quanto il percorso reale si discosta in media dal 'traffico tipico' di TomTom."""
    rapporti = [float(r["durata_min"]) / float(r["tipico_min"]) for r in storico
                if r["direzione"] == direzione and float(r["tipico_min"]) > 0]
    if len(rapporti) < 10:
        return 1.0
    return min(1.5, max(0.7, statistics.median(rapporti)))


def prevedi(giorno: date, slot: str, direzione: str, storico, tomtom, fattori):
    in_vacanza = vacanza_scolastica(giorno) is not None
    simili = [r for r in storico if r["direzione"] == direzione
              and int(r["giorno_settimana"]) == giorno.weekday() and r["slot"] == slot]
    stesso_regime = [r for r in simili if bool(r["vacanza_scolastica"]) == in_vacanza]
    if len(stesso_regime) >= 3 or not in_vacanza:
        simili = stesso_regime
    valori = [float(r["durata_min"]) for r in simili]
    n = len({r["data"] for r in simili})

    t = tomtom.get((giorno.isoformat(), slot, direzione))
    t_corr = round(float(t) * fattori[direzione], 1) if t else None
    storico_med = round(statistics.median(valori), 1) if valori else None

    if storico_med is None and t_corr is None:
        return None
    if storico_med is None:
        previsto, peso = t_corr, 0.0
    elif t_corr is None:
        previsto, peso = storico_med, 1.0
    else:
        peso = n / (n + PESO_MEZZO)
        previsto = peso * storico_med + (1 - peso) * t_corr

    if n >= 4:
        basso = previsto - (storico_med - percentile(valori, 0.2))
        alto = previsto + (percentile(valori, 0.8) - storico_med)
    else:   # poco storico: forchetta prudente
        margine = max(3.0, previsto * 0.15)
        basso, alto = previsto - margine, previsto + margine
    return {
        "slot": slot,
        "previsto": round(previsto, 1),
        "basso": round(max(1.0, min(basso, previsto)), 1),
        "alto": round(max(alto, previsto), 1),
        "tomtom": t_corr,
        "storico": storico_med,
        "n": n,
        "peso_storico": round(peso, 2),
    }


def consigli(giorno_out):
    out = []
    for f in CONFIG["fasce"]:
        d = f["direzione_principale"]
        da, a = hhmm_a_minuti(f["preferita_da"]), hhmm_a_minuti(f["preferita_a"])
        punti = [p for p in giorno_out["direzioni"][d] if da <= hhmm_a_minuti(p["slot"]) <= a]
        if not punti:
            continue
        migliore = min(punti, key=lambda p: p["previsto"])
        peggiore = max(punti, key=lambda p: p["previsto"])
        out.append({"fascia": f["nome"], "direzione": d, "migliore": migliore, "peggiore": peggiore,
                    "da": f["preferita_da"], "a": f["preferita_a"]})
    return out


def main() -> None:
    adesso = ora_locale()
    giorni = giorni_da_prevedere(adesso)
    if "--scarica" in sys.argv:
        scarica_tomtom(giorni)

    limite = (adesso.date() - timedelta(weeks=SETTIMANE_STORICO)).isoformat()
    tutti = leggi_csv(FILE_RILEVAMENTI)
    storico = [r for r in tutti if r["data"] >= limite and not r["festivo"]]
    tomtom = {(r["data"], r["slot"], r["direzione"]): r["tomtom_min"] for r in leggi_csv(FILE_TOMTOM)}
    fattori = {d: fattore_correzione(storico, d) for d in DIREZIONI}

    out_giorni = []
    for g in giorni:
        dirs = {}
        for d in DIREZIONI:
            punti = [prevedi(g, s, d, storico, tomtom, fattori) for s in slot_di_raccolta()]
            dirs[d] = [p for p in punti if p]
        giorno_out = {
            "data": g.isoformat(),
            "etichetta": f"{GIORNI_IT[g.weekday()]} {g.day} {MESI_IT[g.month - 1]}",
            "breve": f"{GIORNI_IT[g.weekday()][:3]} {g.day}",
            "vacanza_scolastica": vacanza_scolastica(g),
            "direzioni": dirs,
        }
        giorno_out["consigli"] = consigli(giorno_out)
        out_giorni.append(giorno_out)

    esclusi = []
    g = adesso.date()
    while g <= (giorni[-1] if giorni else g):
        if g.weekday() in CONFIG["giorni_lavorativi"] and festivo(g):
            esclusi.append(f"{GIORNI_IT[g.weekday()]} {g.day} {MESI_IT[g.month - 1]}: {festivo(g)}")
        g += timedelta(days=1)

    ultimi = sorted(tutti, key=lambda r: r["timestamp"], reverse=True)[:12]
    dati = {
        "generato_il": adesso.isoformat(timespec="minutes"),
        "partenza": CONFIG["nome_partenza"],
        "arrivo": CONFIG["nome_arrivo"],
        "fasce": CONFIG["fasce"],
        "giorni": out_giorni,
        "festivi_esclusi": esclusi,
        "stato": {
            "rilevamenti": len(tutti),
            "giorni_raccolti": len({r["data"] for r in tutti}),
            "primo_giorno": min((r["data"] for r in tutti), default=None),
            "fattori_correzione": fattori,
        },
        "ultimi": [{k: r[k] for k in ("timestamp", "slot", "direzione", "durata_min", "senza_traffico_min")}
                   for r in ultimi],
    }
    DOCS.mkdir(exist_ok=True)
    testo = json.dumps(dati, ensure_ascii=False)
    (DOCS / "previsione.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    modello = (CARTELLA / "modello_dashboard.html").read_text(encoding="utf-8")
    (DOCS / "index.html").write_text(modello.replace("__DATI_JSON__", testo.replace("</", "<\\/")), encoding="utf-8")
    print(f"Previsione aggiornata per {len(out_giorni)} giorni ({len(tutti)} rilevamenti nello storico).")


if __name__ == "__main__":
    main()

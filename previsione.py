"""Calcola la previsione del traffico per i prossimi giorni lavorativi e genera la dashboard.

  python previsione.py --scarica   chiede a TomTom la stima per i prossimi giorni (1 volta al giorno)
  python previsione.py             ricalcola previsione e dashboard senza chiamare TomTom

Come si forma la previsione di ogni orario:
  1. base storica: mediana dei giorni "normali" (stesso giorno della settimana e orario, senza pioggia né eventi,
     e senza incidenti veri sul percorso: un incidente di un giorno non deve spostare le previsioni dei successivi);
  2. stima TomTom per quella data e ora, corretta con lo scarto medio osservato sul percorso;
  3. le due si fondono: più giorni di storico ci sono, più pesa lo storico;
  4. correzioni: pioggia prevista (effetto imparato dai dati), eventi inseriti in config.json,
     e per le prossime ore di oggi il traffico misurato adesso (se è anomalo, l'anomalia si attenua nel tempo).
"""
import csv
import json
import math
import statistics
import sys
from datetime import date, datetime, timedelta

import chiusure
import contesto
from comune import (QuotaEsaurita, quota_esaurita_dal, FILE_PREVISIONE, PERCORSI, PERCORSO, PERCORSO_ID, percorso_configurato, fasce_del_giorno, tipo_giorno, CARTELLA, CONFIG, DATI, DIREZIONI, DOCS, SOGLIA_PIOGGIA_MM, TZ, estremi, evento_attivo,
                    festivo, giorno_lavorativo, hhmm_a_minuti, ora_locale, percorso, pioggia_prevista,
                    slot_di_raccolta, vacanza_scolastica)

FILE_RILEVAMENTI = DATI / "rilevamenti.csv"
FILE_TOMTOM = DATI / "previsioni_tomtom.csv"
FILE_ARCHIVIO = DATI / "archivio_previsioni.csv"
FILE_METEO = DATI / "meteo_previsto.json"
FILE_ADESSO = DATI / "adesso.json"
CAMPI_TOMTOM = ["data", "slot", "direzione", "tomtom_min", "scaricato_il"]
CAMPI_ARCHIVIO = ["creata_il", "data", "slot", "direzione", "previsto", "basso", "alto", "tomtom"]
GIORNI_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
MESI_IT = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
SETTIMANE_STORICO = 10        # si usano solo le ultime N settimane
PESO_MEZZO = 1                # con 1 giorno di storico sullo stesso orario, storico e TomTom pesano uguale
POOL = True        # usa anche gli altri feriali quando lo storico dello stesso giorno è scarso
ATTENUAZIONE_MIN = 60         # dopo 60 minuti l'anomalia di adesso conta circa un terzo
GIORNI_PRECISIONE = 15


def leggi_csv(percorso_file):
    if not percorso_file.exists():
        return []
    with percorso_file.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def etichetta(g: date) -> str:
    return f"{GIORNI_IT[g.weekday()]} {g.day} {MESI_IT[g.month - 1]}"


def giorni_da_prevedere(adesso: datetime) -> list[date]:
    giorni, g = [], adesso.date()
    fine_ultima_fascia = max(hhmm_a_minuti(f["raccolta_a"]) for f in fasce_del_giorno(g))
    if adesso.hour * 60 + adesso.minute > fine_ultima_fascia:
        g += timedelta(days=1)
    # tutti i giorni (weekend e festivi compresi) finché non si coprono N giorni lavorativi
    lavorativi = 0
    while lavorativi < CONFIG["giorni_previsione"]:
        giorni.append(g)
        lavorativi += giorno_lavorativo(g)
        g += timedelta(days=1)
    return giorni


# ------------------------------------------------------------------ fonti esterne

def scarica_tomtom(giorni: list[date]) -> None:
    adesso = ora_locale()
    vecchie = [r for r in leggi_csv(FILE_TOMTOM) if date.fromisoformat(r["data"]) >= adesso.date()]
    indice = {(r["data"], r["slot"], r["direzione"]): r for r in vecchie}
    punti = estremi()
    nuove = 0
    # quota gratuita TomTom: 20.000 calcoli di percorso al mese per tutto (raccolta compresa).
    # Le stime per i giorni futuri si scaricano una sola volta, ogni mezz'ora (i quarti d'ora
    # intermedi si ricavano), solo per i prossimi giorni e con un tetto per esecuzione.
    passo = CONFIG.get("passo_stime_tomtom_min", 30)
    tetto = CONFIG.get("max_stime_tomtom_per_esecuzione", 150)
    for g in giorni[:CONFIG.get("giorni_stime_tomtom", 3)]:
        for slot in slot_di_raccolta(g):
            if hhmm_a_minuti(slot) % passo:
                continue
            if all((g.isoformat(), slot, d) in indice for d in DIREZIONI) or nuove >= tetto:
                continue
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
    DATI.mkdir(parents=True, exist_ok=True)
    with FILE_TOMTOM.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI_TOMTOM)
        w.writeheader()
        w.writerows(sorted(indice.values(), key=lambda r: (r["data"], r["slot"], r["direzione"])))
    print(f"Stime TomTom scaricate: {nuove}")


def meteo() -> dict[str, float]:
    """Pioggia prevista ora per ora; se Open-Meteo non risponde usa l'ultima copia salvata."""
    try:
        dati = pioggia_prevista()
        DATI.mkdir(parents=True, exist_ok=True)
        FILE_METEO.write_text(json.dumps(dati), encoding="utf-8")
        return dati
    except Exception as e:
        print(f"Meteo non disponibile, uso l'ultima previsione salvata: {e}")
        return json.loads(FILE_METEO.read_text(encoding="utf-8")) if FILE_METEO.exists() else {}


def pioggia_alle(previsione_meteo: dict, g: date, slot: str) -> float:
    return previsione_meteo.get(f"{g.isoformat()}T{slot[:2]}:00", 0.0)


# ------------------------------------------------------------------ modello

def percentile(valori, p):
    v = sorted(valori)
    if not v:
        return None
    k = (len(v) - 1) * p
    i = int(k)
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * (k - i)


piove = contesto.piove
normale = contesto.normale


def fattore_correzione(storico, direzione):
    """Di quanto il percorso reale (in giorni normali) si discosta dal 'traffico tipico' di TomTom."""
    rapporti = [num(r["durata_min"]) / num(r["tipico_min"]) for r in storico
                if r["direzione"] == direzione and normale(r) and num(r["tipico_min"], 0) > 0]
    if len(rapporti) < 10:
        return 1.0
    return min(1.5, max(0.7, statistics.median(rapporti)))


def banda(g: date, slot: str) -> str:
    if not giorno_lavorativo(g):
        return "festivo"
    return "mattina" if hhmm_a_minuti(slot) < 12 * 60 else "pomeriggio"


def prevedi_base(giorno: date, slot: str, direzione: str, storico, tomtom, fattori):
    in_vacanza = vacanza_scolastica(giorno) is not None
    if giorno.weekday() < 5 and festivo(giorno):
        # festivo infrasettimanale: si comporta come una domenica (o come altri festivi già visti)
        simili = [r for r in storico if r["direzione"] == direzione and r["slot"] == slot
                  and (r["festivo"] or int(r["giorno_settimana"]) == 6)]
    else:
        simili = [r for r in storico if r["direzione"] == direzione and not r["festivo"]
                  and int(r["giorno_settimana"]) == giorno.weekday() and r["slot"] == slot]
        if POOL and len({r["data"] for r in simili}) < 3 and giorno_lavorativo(giorno):
            # poco storico per quel giorno della settimana: si usano anche gli altri feriali
            # allo stesso orario (contano la metà nel calcolo del peso)
            simili += [r for r in storico if r["direzione"] == direzione and not r["festivo"]
                       and int(r["giorno_settimana"]) < 5 and int(r["giorno_settimana"]) != giorno.weekday()
                       and r["slot"] == slot]
    senza_incidenti = [r for r in simili if not contesto.con_incidente(r)]
    if senza_incidenti:   # se c'è solo quello, meglio un dato con incidente che nessun dato (pesa poco: n=1)
        simili = senza_incidenti
    puliti = [r for r in simili if normale(r)]
    if len(puliti) >= 3:
        simili = puliti
    stesso_regime = [r for r in simili if bool(r["vacanza_scolastica"]) == in_vacanza]
    if len(stesso_regime) >= 3 or not in_vacanza:
        simili = stesso_regime
    valori = [num(r["durata_min"]) for r in simili]
    stesso_giorno = {r["data"] for r in simili if int(r["giorno_settimana"]) == giorno.weekday()}
    n = len(stesso_giorno) + 0.5 * len({r["data"] for r in simili} - stesso_giorno)

    t = tomtom.get((giorno.isoformat(), slot, direzione))
    t_puro = round(float(t), 1) if t else None          # TomTom da solo, per il confronto
    t_corr = round(float(t) * fattori.get((direzione, banda(giorno, slot)), 1.0), 1) if t else None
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
        sotto = storico_med - percentile(valori, 0.2)
        sopra = percentile(valori, 0.8) - storico_med
    else:   # poco storico: forchetta prudente
        sotto = sopra = max(3.0, previsto * 0.15)
    return {"slot": slot, "previsto": previsto, "sotto": sotto, "sopra": sopra,
            "tomtom": t_corr, "tomtom_puro": t_puro, "storico": storico_med, "n": n, "peso_storico": round(peso, 2)}


def correzione_adesso(adesso: datetime, base_oggi: dict) -> dict:
    """Rapporto tra traffico misurato adesso e previsto, per direzione (solo se il dato è fresco)."""
    if not FILE_ADESSO.exists():
        return {}
    a = json.loads(FILE_ADESSO.read_text(encoding="utf-8"))
    quando = datetime.fromisoformat(a["timestamp"])
    if quando.date() != adesso.date() or (adesso - quando) > timedelta(minutes=25):
        return {}
    out = {}
    for d, info in a.get("direzioni", {}).items():
        p = base_oggi.get((a["slot"], d))
        if p and info.get("durata_min"):
            incidente = (any(i.get("rilevante") for i in (info.get("incidenti") or []))
                         and info["durata_min"] >= (info.get("tipico_min") or 0) * contesto.RALLENTAMENTO_INCIDENTE)
            out[d] = {"rapporto": info["durata_min"] / p["previsto"], "minuti": hhmm_a_minuti(a["slot"]),
                      "incidente": incidente}
    return out


def finalizza(g, base, direzione, meteo_prev, effetti, nowcast, adesso):
    p = dict(base)
    note = []
    mm = pioggia_alle(meteo_prev, g, p["slot"])
    fattore = 1.0
    if mm >= SOGLIA_PIOGGIA_MM:
        fattore *= 1 + effetti["pioggia"]["aumento"]
        note.append(f"pioggia prevista ({mm:.1f} mm)")
    ev = evento_attivo(g, p["slot"])
    if ev:
        fattore *= 1 + contesto.impatto_evento(ev, effetti)
        note.append(ev["nome"])
    if contesto.rientro(g):
        fattore *= 1 + effetti["rientro"]["aumento"]
        note.append("rientro dopo festivi o vacanze")
    sh = contesto.shopping(g, p["slot"])
    if sh:
        fattore *= 1 + effetti["shopping"]["aumento"]
        note.append(sh)
    nc = nowcast.get(direzione)
    if nc and g == adesso.date():
        dt = hhmm_a_minuti(p["slot"]) - nc["minuti"]
        if 0 < dt <= 180:
            peso = math.exp(-dt / ATTENUAZIONE_MIN)
            fattore *= 1 + (nc["rapporto"] - 1) * peso
            if abs(nc["rapporto"] - 1) >= 0.08 and peso > 0.2:
                note.append("corretto col traffico di adesso" + (" (incidente in corso)" if nc.get("incidente") else ""))
    previsto = p["previsto"] * fattore
    allarga = max(0.0, previsto - p["previsto"]) * 0.5   # più incertezza quando correggiamo
    return {
        "slot": p["slot"],
        "previsto": round(previsto, 1),
        "basso": round(max(1.0, previsto - p["sotto"] * fattore - allarga), 1),
        "alto": round(previsto + p["sopra"] * fattore + allarga, 1),
        "tomtom": p["tomtom"], "tomtom_puro": p["tomtom_puro"], "storico": p["storico"], "n": p["n"],
        "peso_storico": p["peso_storico"],
        "pioggia_mm": round(mm, 1),
        "note": note,
    }


def consigli(giorno_out, g):
    out = []
    for f in fasce_del_giorno(g):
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


# ------------------------------------------------------------------ precisione

def archivia(giorno_out, adesso):
    """Salva la previsione di oggi fatta al mattino, per misurare poi quanto era giusta."""
    if giorno_out["data"] != adesso.date().isoformat():
        return
    esistenti = leggi_csv(FILE_ARCHIVIO)
    if any(r["data"] == giorno_out["data"] for r in esistenti):
        return
    if esistenti and list(esistenti[0].keys()) != CAMPI_ARCHIVIO:   # file della versione precedente
        with FILE_ARCHIVIO.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAMPI_ARCHIVIO)
            w.writeheader()
            w.writerows({k: r.get(k, "") for k in CAMPI_ARCHIVIO} for r in esistenti)
    nuovo = not FILE_ARCHIVIO.exists()
    with FILE_ARCHIVIO.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI_ARCHIVIO)
        if nuovo:
            w.writeheader()
        for d in DIREZIONI:
            for p in giorno_out["direzioni"][d]:
                w.writerow({"creata_il": adesso.isoformat(timespec="minutes"), "data": giorno_out["data"],
                            "slot": p["slot"], "direzione": d, "previsto": p["previsto"],
                            "basso": p["basso"], "alto": p["alto"], "tomtom": p.get("tomtom_puro") or ""})
    print("Previsione di oggi archiviata per il controllo di precisione.")


def precisione(rilevamenti, adesso):
    archivio = leggi_csv(FILE_ARCHIVIO)
    reali = {(r["data"], r["slot"], r["direzione"]): num(r["durata_min"]) for r in rilevamenti}
    # un incidente non si può prevedere: quei confronti si mostrano ma non contano negli errori
    con_inc = {(r["data"], r["slot"], r["direzione"]) for r in rilevamenti if contesto.con_incidente(r)}
    limite = (adesso.date() - timedelta(days=GIORNI_PRECISIONE * 7 // 5 + 3)).isoformat()
    per_giorno = {}
    for r in archivio:
        if r["data"] < limite:
            continue
        reale = reali.get((r["data"], r["slot"], r["direzione"]))
        if reale is None:
            continue
        per_giorno.setdefault(r["data"], []).append({
            "slot": r["slot"], "direzione": r["direzione"], "previsto": num(r["previsto"]),
            "basso": num(r["basso"]), "alto": num(r["alto"]), "reale": reale, "tomtom": num(r.get("tomtom")),
            "incidente": (r["data"], r["slot"], r["direzione"]) in con_inc})
    date_ok = sorted(per_giorno)[-GIORNI_PRECISIONE:]
    tutti = [x for d in date_ok for x in per_giorno[d] if not x["incidente"]]
    esclusi = sum(x["incidente"] for d in date_ok for x in per_giorno[d])
    if not tutti:
        return {"giorni": 0, "confronti": []}
    errori = [abs(x["reale"] - x["previsto"]) for x in tutti]
    con_tt = [x for x in tutti if x["tomtom"]]
    confronto_tt = None
    if len(con_tt) >= 20:
        nostro = statistics.mean(abs(x["reale"] - x["previsto"]) for x in con_tt)
        solo_tt = statistics.mean(abs(x["reale"] - x["tomtom"]) for x in con_tt)
        confronto_tt = {"errore_nostro_min": round(nostro, 1), "errore_tomtom_min": round(solo_tt, 1),
                        "miglioramento_pct": round(100 * (solo_tt - nostro) / solo_tt) if solo_tt else 0,
                        "nostra_piu_vicina_pct": round(100 * sum(abs(x["reale"] - x["previsto"]) < abs(x["reale"] - x["tomtom"]) for x in con_tt) / len(con_tt)),
                        "giorni": len({d for d in date_ok if any(x["tomtom"] for x in per_giorno[d])})}
    return {
        "confronto_tomtom": confronto_tt,
        "giorni": len(date_ok),
        "esclusi_per_incidenti": esclusi,
        "errore_medio_min": round(statistics.mean(errori), 1),
        "nella_forchetta_pct": round(100 * sum(x["basso"] <= x["reale"] <= x["alto"] for x in tutti) / len(tutti)),
        "scarto_medio_min": round(statistics.mean(x["reale"] - x["previsto"] for x in tutti), 1),
        "entro_5_min_pct": round(100 * sum(e <= 5 for e in errori) / len(errori)),
        "confronti": [{"data": d, "etichetta": etichetta(date.fromisoformat(d)),
                       "fasce": fasce_del_giorno(date.fromisoformat(d)),
                       "errore_medio_min": round(statistics.mean(abs(x["reale"] - x["previsto"])
                                                                 for x in (validi or per_giorno[d])), 1),
                       "punti": sorted(per_giorno[d], key=lambda x: (x["direzione"], x["slot"]))}
                      for d in reversed(date_ok[-10:])
                      for validi in [[x for x in per_giorno[d] if not x["incidente"]]]],
    }


fattore_correzione_live = {}


def stato_attuale(fattori, adesso):
    if not FILE_ADESSO.exists():
        return None
    a = json.loads(FILE_ADESSO.read_text(encoding="utf-8"))
    quando = datetime.fromisoformat(a["timestamp"])
    out = {"timestamp": a["timestamp"], "eta_min": round((adesso - quando).total_seconds() / 60),
           "pioggia_mm": a.get("pioggia_mm"), "direzioni": {}}
    for d, info in a.get("direzioni", {}).items():
        solito = round(info["tipico_min"] * fattore_correzione_live.get(d, 1.0), 1)
        out["direzioni"][d] = {"durata_min": info["durata_min"], "solito_min": solito,
                               "senza_traffico_min": info["senza_traffico_min"],
                               "differenza_min": round(info["durata_min"] - solito, 1),
                               "incidenti": info.get("incidenti")}
        inc = info.get("incidenti")
        if inc is not None and inc and "rilevante" in inc[0]:   # dato della nuova versione
            out["direzioni"][d]["incidenti"] = [i for i in inc if i["rilevante"]]
            out["direzioni"][d]["code"] = sum(i["categoria"] == "Coda" for i in inc)
            out["direzioni"][d]["tipico_min"] = info["tipico_min"]
    return out


# ------------------------------------------------------------------ main

def genera_dashboard() -> None:
    """Una sola pagina con tutti i percorsi che hanno una previsione."""
    tutti = []
    for p in PERCORSI:
        f = DOCS / ("previsione.json" if p["id"] == "1" else f"previsione-{p['id']}.json")
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            d.update({"id": p["id"], "nome_percorso": p.get("nome", f"Percorso {p['id']}")})
            tutti.append(d)
    testo = json.dumps(tutti, ensure_ascii=False)
    modello = (CARTELLA / "modello_dashboard.html").read_text(encoding="utf-8")
    (DOCS / "index.html").write_text(modello.replace("__DATI_JSON__", testo.replace("</", "<\\/")), encoding="utf-8")


def main() -> None:
    if not percorso_configurato() and "--solo-dashboard" not in sys.argv:
        print(f"Percorso {PERCORSO_ID}: indirizzi non impostati nei secret, salto la previsione.")
        genera_dashboard()
        return
    if "--solo-dashboard" in sys.argv:
        genera_dashboard()
        return
    adesso = ora_locale()
    giorni = giorni_da_prevedere(adesso)
    scarica = "--scarica" in sys.argv
    if scarica:
        try:
            scarica_tomtom(giorni)
        except QuotaEsaurita:
            print("Crediti TomTom del mese esauriti: previsione calcolata solo con lo storico già raccolto.")

    limite = (adesso.date() - timedelta(weeks=SETTIMANE_STORICO)).isoformat()
    tutti = leggi_csv(FILE_RILEVAMENTI)
    storico = [r for r in tutti if r["data"] >= limite]   # festivi compresi: servono per weekend e festivi
    tomtom = {(r["data"], r["slot"], r["direzione"]): r["tomtom_min"] for r in leggi_csv(FILE_TOMTOM)}
    # quarti d'ora senza stima: media tra la mezz'ora prima e quella dopo
    for (d, s, dr) in list(tomtom):
        for delta in (15,):
            m = hhmm_a_minuti(s) + delta
            k = (d, f"{m // 60:02d}:{m % 60:02d}", dr)
            dopo = tomtom.get((d, f"{(m + 15) // 60:02d}:{(m + 15) % 60:02d}", dr))
            if k not in tomtom:
                tomtom[k] = round((float(tomtom[(d, s, dr)]) + float(dopo)) / 2, 1) if dopo else tomtom[(d, s, dr)]
    global fattore_correzione_live
    fattore_correzione_live = {d: fattore_correzione(storico, d) for d in DIREZIONI}
    fattori = {(d, b): fattore_correzione_live[d] for d in DIREZIONI for b in ("mattina", "pomeriggio", "festivo")}
    effetti = contesto.impara(storico)
    meteo_prev = meteo()

    basi = {}
    for g in giorni:
        for d in DIREZIONI:
            for s in slot_di_raccolta(g):
                b = prevedi_base(g, s, d, storico, tomtom, fattori)
                if b:
                    basi[(g, s, d)] = b
    # confronto col traffico di adesso: rispetto alla previsione già corretta per pioggia ed eventi
    oggi_senza_nowcast = {(s, d): finalizza(g, b, d, meteo_prev, effetti, {}, adesso)
                          for (g, s, d), b in basi.items() if g == adesso.date()}
    nowcast = correzione_adesso(adesso, oggi_senza_nowcast)

    out_giorni = []
    for g in giorni:
        dirs = {d: [{**finalizza(g, basi[(g, s, d)], d, meteo_prev, effetti, nowcast, adesso), "direzione": d}
                    for s in slot_di_raccolta(g) if (g, s, d) in basi] for d in DIREZIONI}
        mm_fasce = [pioggia_alle(meteo_prev, g, s) for s in slot_di_raccolta(g)]
        giorno_out = {
            "data": g.isoformat(),
            "etichetta": etichetta(g),
            "breve": f"{GIORNI_IT[g.weekday()][:3]} {g.day}",
            "tipo": tipo_giorno(g),
            "festivo": festivo(g),
            "fasce": fasce_del_giorno(g),
            "vacanza_scolastica": vacanza_scolastica(g),
            "pioggia_max_mm": round(max(mm_fasce, default=0.0), 1),
            "eventi": [e for e in CONFIG.get("eventi", []) if e.get("data") == g.isoformat()],
            "direzioni": dirs,
        }
        giorno_out["consigli"] = consigli(giorno_out, g)
        out_giorni.append(giorno_out)

    if scarica and out_giorni:
        archivia(out_giorni[0], adesso)   # vale anche per weekend e festivi

    esclusi = []
    g = adesso.date()
    while g <= (giorni[-1] if giorni else g):
        if False:   # weekend e festivi ora hanno la loro previsione
            esclusi.append(f"{etichetta(g)}: {festivo(g)}")
        g += timedelta(days=1)

    ultimi = sorted(tutti, key=lambda r: r["timestamp"], reverse=True)[:12]
    dati = {
        "generato_il": adesso.isoformat(timespec="minutes"),
        "partenza": PERCORSO.get("nome_partenza", CONFIG.get("nome_partenza")),
        "arrivo": PERCORSO.get("nome_arrivo", CONFIG.get("nome_arrivo")),
        "fasce": CONFIG["fasce"],
        "margine_centrale_min": CONFIG.get("margine_centrale_min", 30),
        "giorni": out_giorni,
        "festivi_esclusi": esclusi,
        "quota_esaurita_dal": quota_esaurita_dal(),
        "chiusure_tangenziale": chiusure.leggi(),
        "adesso": stato_attuale(fattori, adesso),
        "precisione": precisione(tutti, adesso),
        "stato": {
            "rilevamenti": len(tutti),
            "giorni_raccolti": len({r["data"] for r in tutti}),
            "primo_giorno": min((r["data"] for r in tutti), default=None),
            "fattori_correzione": {f"{d}-{b}": v for (d, b), v in fattori.items()},
            "effetti": [
                {"nome": "Pioggia", **effetti["pioggia"], "aumento_pct": round(effetti["pioggia"]["aumento"] * 100)},
                {"nome": "Rientro dopo feste e vacanze", **effetti["rientro"], "aumento_pct": round(effetti["rientro"]["aumento"] * 100)},
                {"nome": "Periodi di shopping (pomeriggio)", **effetti["shopping"], "aumento_pct": round(effetti["shopping"]["aumento"] * 100)},
            ] + [{"nome": contesto.NOMI_CATEGORIE.get(c, c), "coefficiente": v["coefficiente"], "imparato": v["imparato"],
                  "giorni": v["giorni"]} for c, v in sorted(effetti["eventi"].items())],
            "giorni_pioggia": len({r["data"] for r in tutti if piove(r)}),
        },
        "ultimi": [{k: r.get(k, "") for k in ("timestamp", "slot", "direzione", "durata_min", "senza_traffico_min", "pioggia_mm")}
                   for r in ultimi],
    }
    DOCS.mkdir(exist_ok=True)
    DATI.mkdir(parents=True, exist_ok=True)
    FILE_PREVISIONE.write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    genera_dashboard()
    print(f"Percorso {PERCORSO_ID}: previsione aggiornata per {len(out_giorni)} giorni ({len(tutti)} rilevamenti nello storico).")


if __name__ == "__main__":
    main()

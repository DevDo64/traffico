"""Funzioni condivise: configurazione, fasce orarie e chiamate a TomTom."""
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import holidays
import requests

CARTELLA = Path(__file__).resolve().parent
DOCS = CARTELLA / "docs"
DATI_BASE = CARTELLA / "data"
CONFIG = json.loads((CARTELLA / "config.json").read_text(encoding="utf-8"))

# Più percorsi: si sceglie con la variabile d'ambiente PERCORSO (default "1").
# Gli indirizzi stanno SOLO nei secret: PARTENZA/ARRIVO per il percorso 1, PARTENZA_2/ARRIVO_2 per il 2, ecc.
PERCORSI = CONFIG.get("percorsi") or [{"id": "1", "nome": "Percorso A",
                                       "nome_partenza": CONFIG.get("nome_partenza", "Partenza"),
                                       "nome_arrivo": CONFIG.get("nome_arrivo", "Arrivo")}]
PERCORSO_ID = os.environ.get("PERCORSO", "1")
PERCORSO = next((p for p in PERCORSI if p["id"] == PERCORSO_ID), PERCORSI[0])
SUFFISSO = "" if PERCORSO_ID == "1" else f"_{PERCORSO_ID}"
DATI = DATI_BASE if PERCORSO_ID == "1" else DATI_BASE / f"percorso-{PERCORSO_ID}"
FILE_PREVISIONE = DOCS / ("previsione.json" if PERCORSO_ID == "1" else f"previsione-{PERCORSO_ID}.json")


def percorso_configurato() -> bool:
    return bool(os.environ.get("PARTENZA" + SUFFISSO, "").strip() and os.environ.get("ARRIVO" + SUFFISSO, "").strip())
TZ = ZoneInfo(CONFIG["fuso_orario"])
BASE_URL = os.environ.get("TOMTOM_BASE_URL", "https://api.tomtom.com").rstrip("/")
DIREZIONI = ("andata", "ritorno")

FESTIVI = holidays.Italy(subdiv="NA", years=range(2025, 2031))


def ora_locale() -> datetime:
    return datetime.now(TZ)


def hhmm_a_minuti(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def minuti_a_hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


FASCE_FESTIVI_DEFAULT = [
    {"nome": "Andata", "direzione_principale": "andata", "raccolta_da": "08:00", "raccolta_a": "21:00",
     "preferita_da": "08:00", "preferita_a": "21:00"},
    {"nome": "Ritorno", "direzione_principale": "ritorno", "raccolta_da": "08:00", "raccolta_a": "21:00",
     "preferita_da": "08:00", "preferita_a": "21:00"},
]


def fasce_del_giorno(g: date | None = None) -> list[dict]:
    """Fasce orarie del giorno: feriali (mattina andata, pomeriggio ritorno) oppure
    weekend e festivi (tutto il giorno, andata e ritorno)."""
    if g is None or giorno_lavorativo(g):
        return CONFIG["fasce"]
    return CONFIG.get("fasce_festivi", FASCE_FESTIVI_DEFAULT)


def tipo_giorno(g: date) -> str:
    return "lavorativo" if giorno_lavorativo(g) else "festivo"


def slot_di_raccolta(g: date | None = None) -> list[str]:
    """Tutti gli orari (HH:MM) in cui si raccolgono i dati in quel giorno (default: giorno feriale)."""
    passo = CONFIG["intervallo_minuti"]
    slot = set()
    for f in fasce_del_giorno(g):
        m = hhmm_a_minuti(f["raccolta_da"])
        fine = hhmm_a_minuti(f["raccolta_a"])
        while m <= fine:
            slot.add(minuti_a_hhmm(m))
            m += passo
    return sorted(slot)


def slot_piu_vicino(dt: datetime) -> str | None:
    """Arrotonda l'orario allo slot più vicino; None se fuori dalle fasce."""
    minuti = dt.hour * 60 + dt.minute + dt.second / 60
    migliore, distanza = None, 1e9
    for s in slot_di_raccolta(dt.date()):
        d = abs(hhmm_a_minuti(s) - minuti)
        if d < distanza:
            migliore, distanza = s, d
    # GitHub Actions può partire con qualche minuto di ritardo: tolleranza di mezzo intervallo + 5 min
    if distanza <= CONFIG["intervallo_minuti"] / 2 + 5:
        return migliore
    return None


def fascia_di(slot: str, g: date | None = None, direzione: str | None = None) -> dict:
    m = hhmm_a_minuti(slot)
    fasce = fasce_del_giorno(g)
    for f in fasce:
        if hhmm_a_minuti(f["raccolta_da"]) <= m <= hhmm_a_minuti(f["raccolta_a"]) and \
                (direzione is None or f["direzione_principale"] == direzione):
            return f
    return fasce[0]


def festivo(g: date) -> str | None:
    return FESTIVI.get(g)


def vacanza_scolastica(g: date) -> str | None:
    for v in CONFIG.get("vacanze_scolastiche", []):
        if date.fromisoformat(v["da"]) <= g <= date.fromisoformat(v["a"]):
            return v["nome"]
    return None


def giorno_lavorativo(g: date) -> bool:
    return g.weekday() in CONFIG["giorni_lavorativi"] and not festivo(g)


# ---------------------------------------------------------------- TomTom

def chiave_api() -> str:
    k = os.environ.get("TOMTOM_API_KEY", "").strip()
    if not k:
        sys.exit("Manca la chiave TomTom: imposta il secret TOMTOM_API_KEY.")
    return k


class QuotaEsaurita(Exception):
    """I crediti gratuiti TomTom del mese sono finiti: si riprende da soli al rinnovo."""


FILE_STATO_TOMTOM = CARTELLA / "data" / "stato_tomtom.json"


def segna_quota(esaurita: bool) -> None:
    attuale = json.loads(FILE_STATO_TOMTOM.read_text(encoding="utf-8")) if FILE_STATO_TOMTOM.exists() else {}
    if esaurita and not attuale.get("esaurita_dal"):
        FILE_STATO_TOMTOM.parent.mkdir(exist_ok=True)
        FILE_STATO_TOMTOM.write_text(json.dumps({"esaurita_dal": datetime.now(TZ).isoformat(timespec="minutes")}), encoding="utf-8")
    elif not esaurita and attuale.get("esaurita_dal"):
        FILE_STATO_TOMTOM.write_text("{}", encoding="utf-8")


def quota_esaurita_dal() -> str | None:
    if not FILE_STATO_TOMTOM.exists():
        return None
    return json.loads(FILE_STATO_TOMTOM.read_text(encoding="utf-8")).get("esaurita_dal")


def _get(url: str, params: dict, tentativi: int = 3) -> dict:
    for i in range(tentativi):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            if r.status_code == 403:
                # il messaggio di TomTom dice il motivo (chiave non valida, limite giornaliero, servizio non abilitato...)
                motivo = r.text[:300].replace(chiave_api(), "***")
                if "InsufficientFunds" in motivo:
                    segna_quota(True)
                    raise QuotaEsaurita(motivo)
                sys.exit(f"TomTom ha rifiutato la richiesta (403): {motivo}")
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if i == tentativi - 1:
                raise RuntimeError(f"Chiamata TomTom fallita: {e}") from None
            time.sleep(2 * (i + 1))
    raise RuntimeError("irraggiungibile")


def coordinate(nome_env: str) -> tuple[float, float]:
    """Legge un indirizzo o 'lat,lon' da una variabile d'ambiente (secret).
    Non stampa mai l'indirizzo: in un repository pubblico i log sono visibili."""
    valore = os.environ.get(nome_env, "").strip()
    if not valore:
        sys.exit(f"Manca il secret {nome_env} (indirizzo oppure 'lat,lon').")
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", valore)
    if m:
        return float(m.group(1)), float(m.group(2))
    # si cerca solo nell'area di Napoli e provincia: evita che una via omonima di un'altra città
    # venga scelta al posto di quella giusta
    lat, lon, raggio = CONFIG.get("area_indirizzi", [40.88, 14.27, 40000])
    url = f"{BASE_URL}/search/2/geocode/{requests.utils.quote(valore)}.json"
    base = {"key": chiave_api(), "countrySet": "IT", "limit": 1, "language": "it-IT"}
    risultati = _get(url, base).get("results") or []
    # prima la ricerca normale (così gli indirizzi già usati non cambiano); se il risultato è fuori
    # dall'area di Napoli, si ripete la ricerca limitata all'area
    if not risultati or _distanza_m((lat, lon), (risultati[0]["position"]["lat"], risultati[0]["position"]["lon"])) > raggio:
        risultati = _get(url, {**base, "lat": lat, "lon": lon, "radius": raggio}).get("results") or []
    if not risultati:
        sys.exit(f"TomTom non ha trovato l'indirizzo in {nome_env} nell'area di Napoli: "
                 "controlla il nome della via e il comune, oppure usa 'lat,lon'.")
    p = risultati[0]["position"]
    return p["lat"], p["lon"]


def percorso(da: tuple, a: tuple, partenza: datetime | None = None, con_punti: bool = False) -> dict:
    """Tempo di percorrenza in auto. Senza 'partenza' usa il traffico di adesso;
    con una partenza futura TomTom stima il traffico tipico di quel giorno e ora."""
    params = {
        "key": chiave_api(),
        "traffic": "true",
        "travelMode": "car",
        "routeType": "fastest",
        "computeTravelTimeFor": "all",
    }
    if partenza is not None:
        params["departAt"] = partenza.isoformat(timespec="seconds")
    luoghi = f"{da[0]},{da[1]}:{a[0]},{a[1]}"
    dati = _get(f"{BASE_URL}/routing/1/calculateRoute/{luoghi}/json", params)
    s = dati["routes"][0]["summary"]
    risultato = {
        "durata_min": round(s["travelTimeInSeconds"] / 60, 1),
        "senza_traffico_min": round(s.get("noTrafficTravelTimeInSeconds", s["travelTimeInSeconds"]) / 60, 1),
        "tipico_min": round(s.get("historicTrafficTravelTimeInSeconds", s["travelTimeInSeconds"]) / 60, 1),
        "ritardo_min": round(s.get("trafficDelayInSeconds", 0) / 60, 1),
        "distanza_km": round(s["lengthInMeters"] / 1000, 1),
    }
    if con_punti:
        risultato["_punti"] = [(p["latitude"], p["longitude"])
                               for leg in dati["routes"][0].get("legs", []) for p in leg.get("points", [])]
    return risultato


def estremi() -> dict:
    """Coordinate di andata e ritorno, prese dai secret."""
    p = coordinate("PARTENZA" + SUFFISSO)
    a = coordinate("ARRIVO" + SUFFISSO)
    km = _distanza_m(p, a) / 1000
    if km > CONFIG.get("distanza_max_km", 60):
        sys.exit(f"Percorso {PERCORSO_ID}: partenza e arrivo risultano a {km:.0f} km in linea d'aria, "
                 "probabilmente un indirizzo è stato trovato nel posto sbagliato. Controlla i secret o usa 'lat,lon'.")
    return {"andata": (p, a), "ritorno": (a, p)}


# ---------------------------------------------------------------- Incidenti

CATEGORIE_INCIDENTI = {
    0: "Disagio", 1: "Incidente", 2: "Nebbia", 3: "Condizioni pericolose", 4: "Pioggia", 5: "Ghiaccio",
    6: "Coda", 7: "Corsia chiusa", 8: "Strada chiusa", 9: "Lavori in corso", 10: "Vento", 11: "Allagamento",
    14: "Veicolo in panne",
}


# Segnalazioni che sono un fatto anomalo (non il traffico normale): se toccano davvero il percorso,
# quel rilevamento non deve entrare nello storico usato per le previsioni.
# "Coda" (6) è il traffico stesso; il meteo (2, 4, 5, 10) è già gestito con Open-Meteo.
CATEGORIE_ANOMALE = {1, 3, 11, 14}   # incidente, condizioni pericolose, allagamento, veicolo in panne
CATEGORIE_CHIUSURE = {7, 8}          # corsia/strada chiusa: contano se hanno ritardo o una lunghezza reale
CATEGORIA_LAVORI = 9                 # i lavori contano solo se TomTom stima un ritardo
SOGLIA_SUL_PERCORSO_M = 30           # distanza massima dal tracciato per dire che l'incidente è SUL percorso
RITARDO_MIN_LAVORI = 2.0
LUNGHEZZA_MIN_CHIUSURE_KM = 0.2


def _distanza_m(a, b) -> float:
    """Distanza approssimata in metri tra due punti (lat, lon), sufficiente a poche centinaia di metri."""
    import math
    dx = (b[1] - a[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    dy = (b[0] - a[0]) * 110_540
    return math.hypot(dx, dy)


def scarica_incidenti(punti: list) -> dict:
    """Una sola richiesta a TomTom per tutta la zona dei punti (andata e ritorno insieme):
    la quota gratuita degli incidenti è piccola (2.500 richieste al mese)."""
    lats, lons = [p[0] for p in punti], [p[1] for p in punti]
    margine = 0.005
    bbox = f"{min(lons) - margine},{min(lats) - margine},{max(lons) + margine},{max(lats) + margine}"
    campi = "{incidents{type,geometry{type,coordinates},properties{iconCategory,magnitudeOfDelay,events{description},from,to,length,delay,roadNumbers}}}"
    return _get(f"{BASE_URL}/traffic/services/5/incidentDetails",
                {"key": chiave_api(), "bbox": bbox, "fields": campi, "language": "it-IT",
                 "timeValidityFilter": "present"})


def incidenti_sul_percorso(punti: list, soglia_m: float = 80, dati: dict | None = None) -> list[dict]:
    """Incidenti TomTom in corso che toccano la strada del percorso."""
    if len(punti) < 2:
        return []
    if dati is None:
        dati = scarica_incidenti(punti)
    campione = punti[::3] if len(punti) > 600 else punti
    trovati = []
    for inc in dati.get("incidents", []):
        g = inc.get("geometry") or {}
        coord = g.get("coordinates") or []
        if g.get("type") == "Point":
            coord = [coord]
        distanze = [min(_distanza_m((c[1], c[0]), p) for p in campione) for c in coord[::max(1, len(coord) // 10)]]
        if not distanze or min(distanze) > soglia_m:
            continue
        pr = inc.get("properties", {})
        eventi = pr.get("events") or [{}]
        cat = pr.get("iconCategory")
        ritardo = round((pr.get("delay") or 0) / 60, 1)
        # sul percorso = gran parte del tratto segnalato corre lungo il tracciato (non una strada che lo incrocia)
        sul_percorso = sum(d <= SOGLIA_SUL_PERCORSO_M for d in distanze) >= 0.7 * len(distanze)
        lunghezza = round((pr.get("length") or 0) / 1000, 1)
        anomalo = (cat in CATEGORIE_ANOMALE
                   or (cat in CATEGORIE_CHIUSURE and (ritardo >= 1 or lunghezza >= LUNGHEZZA_MIN_CHIUSURE_KM))
                   or (cat == CATEGORIA_LAVORI and ritardo >= RITARDO_MIN_LAVORI))
        trovati.append({
            "rilevante": bool(sul_percorso and anomalo),
            "categoria": CATEGORIE_INCIDENTI.get(cat, "Disagio"),
            "gravita": pr.get("magnitudeOfDelay", 0),
            "descrizione": eventi[0].get("description", ""),
            "da": pr.get("from", ""), "a": pr.get("to", ""),
            "strade": ", ".join(pr.get("roadNumbers") or []),
            "ritardo_min": ritardo,
            "lunghezza_km": lunghezza,
        })
    return sorted(trovati, key=lambda x: (not x["rilevante"], -x["ritardo_min"]))


# ---------------------------------------------------------------- Meteo (Open-Meteo, gratuito e senza chiave)

METEO_URL = os.environ.get("OPENMETEO_BASE_URL", "https://api.open-meteo.com").rstrip("/")
SOGLIA_PIOGGIA_MM = 0.5     # mm/ora oltre cui consideriamo "pioggia"


def _coordinate_meteo() -> tuple[float, float]:
    c = CONFIG.get("meteo_coordinate", [40.85, 14.27])   # centro di Napoli: nessun dato personale
    return float(c[0]), float(c[1])


def pioggia_adesso() -> float | None:
    try:
        lat, lon = _coordinate_meteo()
        r = requests.get(f"{METEO_URL}/v1/forecast", timeout=20, params={
            "latitude": lat, "longitude": lon, "current": "precipitation", "timezone": CONFIG["fuso_orario"]})
        r.raise_for_status()
        return float(r.json()["current"]["precipitation"])
    except Exception as e:   # il meteo è un di più: se manca, si va avanti
        print(f"Meteo non disponibile: {e}")
        return None


def pioggia_prevista() -> dict[str, float]:
    """Pioggia prevista ora per ora per 7 giorni: {'2026-12-09T08:00': mm}."""
    lat, lon = _coordinate_meteo()
    r = requests.get(f"{METEO_URL}/v1/forecast", timeout=20, params={
        "latitude": lat, "longitude": lon, "hourly": "precipitation", "forecast_days": 7,
        "timezone": CONFIG["fuso_orario"]})
    r.raise_for_status()
    h = r.json()["hourly"]
    return {t: (p or 0.0) for t, p in zip(h["time"], h["precipitation"])}


def evento_attivo(g: date, slot: str) -> dict | None:
    """Eventi inseriti a mano in config.json (partite, scioperi, chiusure...)."""
    m = hhmm_a_minuti(slot)
    for e in CONFIG.get("eventi", []):
        if e.get("data") == g.isoformat() and hhmm_a_minuti(e["da"]) <= m <= hhmm_a_minuti(e["a"]):
            return e
    return None

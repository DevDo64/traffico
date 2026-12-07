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
DATI = CARTELLA / "data"
DOCS = CARTELLA / "docs"
CONFIG = json.loads((CARTELLA / "config.json").read_text(encoding="utf-8"))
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


def slot_di_raccolta() -> list[str]:
    """Tutti gli orari (HH:MM) in cui si raccolgono i dati."""
    passo = CONFIG["intervallo_minuti"]
    slot = []
    for f in CONFIG["fasce"]:
        m = hhmm_a_minuti(f["raccolta_da"])
        fine = hhmm_a_minuti(f["raccolta_a"])
        while m <= fine:
            slot.append(minuti_a_hhmm(m))
            m += passo
    return slot


def slot_piu_vicino(dt: datetime) -> str | None:
    """Arrotonda l'orario allo slot più vicino; None se fuori dalle fasce."""
    minuti = dt.hour * 60 + dt.minute + dt.second / 60
    migliore, distanza = None, 1e9
    for s in slot_di_raccolta():
        d = abs(hhmm_a_minuti(s) - minuti)
        if d < distanza:
            migliore, distanza = s, d
    # GitHub Actions può partire con qualche minuto di ritardo: tolleranza di mezzo intervallo + 5 min
    if distanza <= CONFIG["intervallo_minuti"] / 2 + 5:
        return migliore
    return None


def fascia_di(slot: str) -> dict:
    m = hhmm_a_minuti(slot)
    for f in CONFIG["fasce"]:
        if hhmm_a_minuti(f["raccolta_da"]) <= m <= hhmm_a_minuti(f["raccolta_a"]):
            return f
    return CONFIG["fasce"][0]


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


def _get(url: str, params: dict, tentativi: int = 3) -> dict:
    for i in range(tentativi):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            if r.status_code == 403:
                sys.exit("TomTom ha rifiutato la chiave (403): controlla TOMTOM_API_KEY.")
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
    dati = _get(
        f"{BASE_URL}/search/2/geocode/{requests.utils.quote(valore)}.json",
        {"key": chiave_api(), "countrySet": "IT", "limit": 1, "language": "it-IT"},
    )
    risultati = dati.get("results") or []
    if not risultati:
        sys.exit(f"TomTom non ha trovato l'indirizzo in {nome_env}: scrivilo in modo più preciso o usa 'lat,lon'.")
    p = risultati[0]["position"]
    return p["lat"], p["lon"]


def percorso(da: tuple, a: tuple, partenza: datetime | None = None) -> dict:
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
    return {
        "durata_min": round(s["travelTimeInSeconds"] / 60, 1),
        "senza_traffico_min": round(s.get("noTrafficTravelTimeInSeconds", s["travelTimeInSeconds"]) / 60, 1),
        "tipico_min": round(s.get("historicTrafficTravelTimeInSeconds", s["travelTimeInSeconds"]) / 60, 1),
        "ritardo_min": round(s.get("trafficDelayInSeconds", 0) / 60, 1),
        "distanza_km": round(s["lengthInMeters"] / 1000, 1),
    }


def estremi() -> dict:
    """Coordinate di andata e ritorno, prese dai secret."""
    p = coordinate("PARTENZA")
    a = coordinate("ARRIVO")
    return {"andata": (p, a), "ritorno": (a, p)}

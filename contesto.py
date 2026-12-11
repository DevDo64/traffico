"""Variabili locali che Google Maps e Waze non considerano, e il loro effetto imparato dai dati.

Ogni variabile parte da un valore iniziale prudente; quando ci sono abbastanza giorni in cui si è
verificata, l'app misura quanto ha davvero rallentato il TUO percorso e usa quel valore.

  - pioggia (Open-Meteo)
  - eventi da config.json, raggruppati per categoria (partite, concorsi, fiere, concerti, scioperi, chiusure)
  - primo giorno di rientro dopo festivi, ponti o vacanze scolastiche
  - periodi di shopping (Natale, saldi) definiti in config.json

I rilevamenti con un incidente vero sul percorso (incidente, chiusura, veicolo in panne...) sono
imprevedibili: non entrano nella base "normale" né nella misura degli effetti delle altre variabili.
"""
import statistics
from datetime import date, timedelta
from functools import lru_cache

from comune import CONFIG, SOGLIA_PIOGGIA_MM, evento_attivo, fascia_di, festivo, vacanza_scolastica

INIZIALE = {"pioggia": 0.10, "rientro": 0.08, "shopping": 0.05}
MIN_GIORNI = {"pioggia": 3, "rientro": 3, "shopping": 4, "evento": 2}
MIN_RILEVAMENTI = 6

CATEGORIE = [   # (categoria, parole chiave nel nome dell'evento), in ordine di priorità
    ("sciopero", ["sciopero"]),
    ("chiusura", ["chiusura", "chiuso", "tangenziale"]),
    ("concorso", ["concorso", "prove scritte", "preselezione"]),
    ("partita", ["napoli-", "napoli –", "-napoli", "partita", "champions", "coppa italia", "serie a", "supercoppa"]),
    ("fiera", ["fiera", "expo", "salone", "tuttohotel", "mostra d'oltremare"]),
    ("concerto", ["concerto", "palapartenope", "arena flegrea", "maradona", "live"]),
]
NOMI_CATEGORIE = {"sciopero": "Scioperi", "chiusura": "Chiusure strade", "concorso": "Concorsi",
                  "partita": "Partite", "fiera": "Fiere", "concerto": "Concerti", "altro": "Altri eventi"}


def num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def categoria(nome: str) -> str:
    n = (nome or "").lower()
    for cat, parole in CATEGORIE:
        if any(p in n for p in parole):
            return cat
    return "altro"


@lru_cache(maxsize=None)
def rientro(g: date) -> bool:
    """Primo giorno lavorativo dopo un festivo, un ponte o le vacanze scolastiche."""
    if vacanza_scolastica(g) or festivo(g):
        return False
    p = g - timedelta(days=1)
    while p.weekday() >= 5:
        p -= timedelta(days=1)
    return bool(festivo(p) or vacanza_scolastica(p))


def shopping(g: date, slot: str) -> str | None:
    """Periodi di shopping di config.json; "orari": ["15:30", "21:00"] limita l'effetto a quelle ore."""
    from comune import hhmm_a_minuti
    m = hhmm_a_minuti(slot)
    for s in CONFIG.get("periodi_shopping", []):
        if date.fromisoformat(s["da"]) <= g <= date.fromisoformat(s["a"]):
            orari = s.get("orari")
            if orari and not (hhmm_a_minuti(orari[0]) <= m <= hhmm_a_minuti(orari[1])):
                continue
            if not orari and s.get("fasce") and fascia_di(slot, g)["nome"] not in s["fasce"]:
                continue
            return s["nome"]
    return None


def evento_di(r: dict, g: date, slot: str):
    """Evento registrato al momento della raccolta, oppure presente ora in config.json."""
    if r.get("evento"):
        imp = next((e.get("impatto_percento", 20) for e in CONFIG.get("eventi", []) if e["nome"] == r["evento"]), 20)
        return {"nome": r["evento"], "impatto_percento": imp}
    return evento_attivo(g, slot)


RALLENTAMENTO_INCIDENTE = 1.10   # l'incidente conta se il viaggio è stato almeno il 10% sopra il tipico


def con_incidente(r: dict) -> bool:
    """Rilevamento fatto mentre un incidente vero sul percorso ha davvero rallentato il viaggio.
    Se c'era un incidente ma il traffico era normale, il dato resta buono e si usa."""
    if (num(r.get("incidenti_rilevanti"), 0) or 0) <= 0:
        return False
    tipico = num(r.get("tipico_min"), 0) or 0
    durata = num(r.get("durata_min"), 0) or 0
    return not tipico or durata >= tipico * RALLENTAMENTO_INCIDENTE


def piove(r) -> bool:
    return (num(r.get("pioggia_mm"), 0.0) or 0.0) >= SOGLIA_PIOGGIA_MM


def etichette(r: dict) -> dict:
    """Le variabili attive in un rilevamento (calcolate una volta e messe in cache sul dizionario)."""
    if "_et" not in r:
        g = date.fromisoformat(r["data"])
        ev = evento_di(r, g, r["slot"])
        r["_et"] = {"pioggia": piove(r), "evento": ev, "rientro": rientro(g), "shopping": shopping(g, r["slot"]),
                    "incidente": con_incidente(r)}
    return r["_et"]


def normale(r: dict) -> bool:
    e = etichette(r)
    return not (e["pioggia"] or e["evento"] or e["rientro"] or e["shopping"] or e["incidente"])


def _rapporto(r):
    t = num(r.get("tipico_min"), 0)
    return num(r["durata_min"]) / t if t else None


def impara(storico: list[dict]) -> dict:
    """Effetto di ogni variabile, come aumento percentuale rispetto a un giorno normale."""
    base = {}
    for d in ("andata", "ritorno"):
        v = [x for r in storico if r["direzione"] == d and normale(r) and (x := _rapporto(r))]
        base[d] = statistics.median(v) if len(v) >= 20 else None

    def relativi(filtro):
        out = []
        for r in storico:
            b = base.get(r["direzione"])
            x = _rapporto(r)
            if b and x and not etichette(r)["incidente"] and filtro(etichette(r)):
                out.append((r["data"], x / b, r))
        return out

    effetti = {}
    solo = {   # ogni variabile misurata da sola, senza le altre a confondere
        "pioggia": lambda e: e["pioggia"] and not e["evento"] and not e["rientro"],
        "rientro": lambda e: e["rientro"] and not e["pioggia"] and not e["evento"],
        "shopping": lambda e: e["shopping"] and not e["pioggia"] and not e["evento"] and not e["rientro"],
    }
    for nome, filtro in solo.items():
        v = relativi(filtro)
        giorni = len({x[0] for x in v})
        if giorni >= MIN_GIORNI[nome] and len(v) >= MIN_RILEVAMENTI:
            effetti[nome] = {"aumento": round(min(0.6, max(0.0, statistics.median(x[1] for x in v) - 1)), 3),
                             "imparato": True, "giorni": giorni}
        else:
            effetti[nome] = {"aumento": INIZIALE[nome], "imparato": False, "giorni": giorni}

    # eventi: per categoria si impara un coefficiente che scala l'impatto scritto in config.json
    per_cat = {}
    for data, rel, r in relativi(lambda e: e["evento"] and not e["pioggia"]):
        ev = etichette(r)["evento"]
        imp = (ev.get("impatto_percento") or 20) / 100
        per_cat.setdefault(categoria(ev["nome"]), []).append((data, (rel - 1) / imp if imp else 1.0))
    eventi = {}
    for cat in set(categoria(e["nome"]) for e in CONFIG.get("eventi", [])) | set(per_cat):
        v = per_cat.get(cat, [])
        giorni = len({x[0] for x in v})
        if giorni >= MIN_GIORNI["evento"] and len(v) >= MIN_RILEVAMENTI:
            eventi[cat] = {"coefficiente": round(min(3.0, max(0.0, statistics.median(x[1] for x in v))), 2),
                           "imparato": True, "giorni": giorni}
        else:
            eventi[cat] = {"coefficiente": 1.0, "imparato": False, "giorni": giorni}
    effetti["eventi"] = eventi
    return effetti


def impatto_evento(ev: dict, effetti: dict) -> float:
    """Aumento (es. 0.18) da applicare per un evento, usando quanto imparato sulla sua categoria."""
    imp = (ev.get("impatto_percento") or 20) / 100
    c = effetti["eventi"].get(categoria(ev["nome"]), {"coefficiente": 1.0})["coefficiente"]
    return imp * c

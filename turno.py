"""Dice al workflow di raccolta quando fare il prossimo rilevamento.

GitHub Actions non garantisce gli avvii programmati ogni 15 minuti (li ritarda o li salta),
quindi il workflow parte poche volte al giorno e resta acceso per tutta la fascia:
chiede a questo script il prossimo slot, aspetta, rileva, e ripete.

Uso:  python turno.py [--dopo HH:MM]
Stampa "SLOT SECONDI_DI_ATTESA" ed esce con 0, oppure esce con 1 se oggi non ci sono
slot nei prossimi ATTESA_MAX_MIN minuti (il turno è finito: ci pensa il prossimo avvio).
"""
import sys

from comune import giorno_lavorativo, hhmm_a_minuti, ora_locale, slot_di_raccolta

ATTESA_MAX_MIN = 75   # oltre questa attesa il job si chiude (es. tra fascia mattina e pomeriggio)
RITARDO_OK_MIN = 5    # uno slot appena passato di pochi minuti si rileva ancora


def main() -> None:
    dopo = None
    if "--dopo" in sys.argv:
        dopo = hhmm_a_minuti(sys.argv[sys.argv.index("--dopo") + 1])
    adesso = ora_locale()
    if not giorno_lavorativo(adesso.date()):
        sys.exit(1)
    minuti = adesso.hour * 60 + adesso.minute + adesso.second / 60
    for s in slot_di_raccolta():
        m = hhmm_a_minuti(s)
        if dopo is not None and m <= dopo:
            continue
        if m < minuti - RITARDO_OK_MIN:
            continue
        attesa = (m - minuti) * 60
        if attesa > ATTESA_MAX_MIN * 60:
            break
        print(s, max(0, round(attesa)))
        return
    sys.exit(1)


if __name__ == "__main__":
    main()

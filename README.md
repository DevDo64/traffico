# Previsione traffico Punto 1 ⇄ Punto 2

Raccoglie ogni 15 minuti il tempo di percorrenza reale del tragitto (giorni lavorativi, 7:30–10:30 e 15:30–19:00),
scarica ogni mattina la stima TomTom per i prossimi 5 giorni lavorativi e pubblica una dashboard con
l'orario di partenza migliore. Tutto gira gratis su GitHub, anche a computer spento.

## Configurazione (una volta sola, circa 15 minuti)

### 1. Chiave TomTom (gratuita)
1. Registrati su https://developer.tomtom.com (non serve la carta di credito).
2. Nella dashboard apri **Keys** e copia la chiave già creata ("My first API key").
   Il piano gratuito dà 2.500 richieste al giorno; questo progetto ne usa circa 400.

### 2. Repository GitHub
1. Crea un account su https://github.com se non lo hai.
2. **New repository** → nome a piacere (es. `traffico`) → **Public** → Create.
   *Pubblico* serve per avere gratis la dashboard e i minuti illimitati di Actions.
   Gli indirizzi NON finiscono nel repository: stanno nei secret (punto 3).
3. Nella pagina del repository: **Add file → Upload files**, trascina TUTTO il contenuto
   di questa cartella (compresa la cartella `.github`) e conferma con **Commit changes**.
   Se la cartella `.github` non viene caricata (è nascosta su Mac/Windows), creala a mano:
   **Add file → Create new file**, nome `.github/workflows/raccolta.yml`, incolla il contenuto; idem per `previsione.yml`.

### 3. Secret (chiave e indirizzi)
**Settings → Secrets and variables → Actions → New repository secret**, crea:

| Nome | Valore |
|---|---|
| `TOMTOM_API_KEY` | la chiave TomTom |
| `PARTENZA` | `Via Roma 1, Città` |
| `ARRIVO` | l'indirizzo preciso di arrivo, con numero civico (es. `Via Verdi 10, Città`) |

Se la strada è lunga: senza civico TomTom sceglie un punto qualsiasi.
In alternativa puoi mettere le coordinate prese da Google Maps (tasto destro sul punto), es. `41.9028,12.4964`.

### 4. Dashboard
**Settings → Pages** → Source: **Deploy from a branch** → Branch `main`, cartella **/docs** → Save.
Dopo un minuto trovi l'indirizzo della dashboard in cima a quella pagina (tipo `https://tuonome.github.io/traffico/`).
Aggiungila alla schermata Home del telefono.

### 5. Primo avvio
**Actions** → se richiesto, abilita i workflow → **Previsione giornaliera** → **Run workflow**.
In 1–2 minuti la dashboard mostra già la previsione (all'inizio basata sulla stima TomTom).
Da lì in poi tutto è automatico.

## Cosa aspettarsi
- **Prima settimana**: la previsione è quella di TomTom, già utile.
- **Dalla 2ª–4ª settimana**: lo storico reale del tuo percorso pesa sempre di più e la stima TomTom viene corretta
  sullo scarto osservato. Dopo ~4 settimane la previsione è tarata sul tuo tragitto.
- Incidenti, scioperi e chiusure improvvise non sono prevedibili: la forchetta mostra la variabilità normale.

## Personalizzare
Tutto in `config.json`: nomi mostrati, fasce orarie di raccolta e "preferite", giorni lavorativi,
quanti giorni prevedere, periodi di vacanza scolastica (già inseriti quelli della Campania 2026/27:
aggiungi le vacanze estive quando esce il calendario 2027/28).

## Note
- GitHub può ritardare i job programmati di qualche minuto: lo script arrotonda all'orario più vicino.
- GitHub sospende i workflow programmati dopo 60 giorni senza attività nel repository; i commit automatici
  dei dati di norma bastano, ma se ricevi una mail di avviso basta riattivarli da **Actions**.
- I dati grezzi sono in `data/rilevamenti.csv` (apribile con Excel).
- Test in locale: `pip install -r requirements.txt`, imposta le variabili `TOMTOM_API_KEY`, `PARTENZA`, `ARRIVO`
  e lancia `python raccolta.py --forza` e `python previsione.py --scarica`.

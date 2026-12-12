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
| `PARTENZA` | l'indirizzo di partenza, con numero civico (es. `Via Roma 1, Città`) |
| `ARRIVO` | l'indirizzo preciso di arrivo, con numero civico (es. `Via Verdi 10, Città`) |

Se la strada è lunga, senza civico TomTom sceglie un punto qualsiasi.
In alternativa puoi mettere le coordinate prese da Google Maps (tasto destro sul punto), es. `41.9028,12.4964`.

### 4. Dashboard
**Settings → Pages** → Source: **Deploy from a branch** → Branch `main`, cartella **/docs** → Save.
Dopo un minuto trovi l'indirizzo della dashboard in cima a quella pagina (tipo `https://tuonome.github.io/traffico/`).
Aggiungila alla schermata Home del telefono.

### 5. Primo avvio
**Actions** → se richiesto, abilita i workflow → **Previsione giornaliera** → **Run workflow**.
In 1–2 minuti la dashboard mostra già la previsione (all'inizio basata sulla stima TomTom).
Da lì in poi tutto è automatico.

## Cosa tiene in conto la previsione
- **Storico reale** del percorso (stesso giorno della settimana e orario, ultime 10 settimane), escludendo i giorni di pioggia ed eventi.
- **Stima TomTom** per data e ora, corretta con lo scarto osservato sul percorso.
- **Pioggia** prevista da Open-Meteo (gratuito, senza chiave). All'inizio aumenta i tempi del 10%;
  dopo 8 rilevamenti con pioggia usa l'effetto misurato sul tuo percorso.
- **Eventi** che inserisci tu in `config.json` (partite, scioperi, chiusure), es.:
  `"eventi": [{"data": "2026-12-16", "da": "16:30", "a": "19:00", "nome": "Partita al Maradona", "impatto_percento": 25}]`
- **Traffico di adesso**: per le ore successive di oggi, se il traffico misurato è anomalo la previsione si corregge
  e la correzione si attenua col passare del tempo.
- **Incidenti in corso** sul percorso (TomTom), mostrati nella scheda "Adesso". Contano solo quelli veri
  (incidente, corsia o strada chiusa, veicolo in panne, allagamento, lavori con ritardo) che corrono lungo il
  tracciato; le "code" segnalate da TomTom sono il traffico stesso e non contano. Un rilevamento in cui un
  incidente ha davvero rallentato il viaggio (almeno il 10% sopra il traffico tipico) non entra nello storico (né nella misura di pioggia ed eventi) e non conta nell'errore della
  sezione "Previsto vs reale": un incidente di un giorno non sposta le previsioni dei giorni dopo.
  Per le ore successive di oggi, invece, il rallentamento c'è davvero e la previsione si corregge
  (nota "incidente in corso"). Per privacy i nomi delle strade
  non vengono salvati; per vederli metti `"mostra_strade_incidenti": true` in `config.json`
  (ma il repository è pubblico: diventerebbero visibili a tutti).

La sezione **Previsto vs reale** confronta ogni giorno la previsione delle 5 del mattino con i tempi misurati
e mostra l'errore medio degli ultimi 15 giorni lavorativi.

## Più percorsi
I percorsi sono elencati in `config.json` (`percorsi`), con nomi neutri (Percorso A: Punto 1 ⇄ Punto 2,
Percorso B: Punto 3 ⇄ Punto 4). Gli indirizzi stanno solo nei secret del repository:
`PARTENZA`/`ARRIVO` per il percorso 1, `PARTENZA_2`/`ARRIVO_2` per il percorso 2 (opzionale
`TANGENZIALE_PERCORSO_2`). Un percorso senza secret viene semplicemente saltato.
I dati del percorso 2 stanno in `data/percorso-2/`; nella dashboard si passa da un percorso all'altro
con i pulsanti in alto (l'ultima scelta viene ricordata).

## Weekend e festivi
Sabato, domenica e festivi hanno una previsione propria per tutta la giornata (8:00-21:00), sia
all'andata sia al ritorno, con il momento migliore per partire. Le fasce si cambiano in `config.json`
(`fasce_festivi`).

## Sul cellulare
Apri la dashboard dal telefono e aggiungila alla schermata Home: si apre a schermo intero come un'app,
con l'icona "Traffico".
- **iPhone (Safari)**: tasto Condividi → "Aggiungi alla schermata Home".
- **Android (Chrome)**: menu ⋮ → "Aggiungi a schermata Home" (o "Installa app").

In cima trovi subito la prossima partenza consigliata (si aggiorna da sola col passare delle ore);
toccando i grafici compaiono i dettagli di ogni orario.

## Chiusure della Tangenziale
Ogni mattina l'app legge gli avvisi settimanali su tangenzialedinapoli.it e mostra le chiusure notturne
nella scheda "Chiusure notturne Tangenziale" e sulla scheda del giorno (🚧).
Per vedere solo quelle che ti riguardano, crea il secret `TANGENZIALE_PERCORSO` con gli svincoli/gallerie
del tuo tragitto separati da virgola, es. `SvincoloA, SvincoloB, SvincoloC` (senza secret = tutte).
Il repository è pubblico: non scrivere il percorso nei file.
Le chiusure sono notturne (23–6), fuori dalle fasce della previsione: sono solo informative.

## Altre variabili locali
- **Rientro dopo festivi, ponti e vacanze scolastiche** (+8% di partenza, poi misurato).
- **Periodi di shopping** (`periodi_shopping` in `config.json`, solo pomeriggio, +5% di partenza, poi misurato).
- **Eventi per categoria**: per partite, concorsi, fiere, concerti, scioperi e chiusure l'app impara
  quanto pesano davvero rispetto all'impatto scritto in `config.json` (dopo 2 giorni con quel tipo di evento).
- **Confronto con TomTom da solo** nella sezione "Previsto vs reale": mostra se e quanto questa app
  è più precisa della stima "di serie" (simile a quella dei navigatori).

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

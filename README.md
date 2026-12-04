# J.A.R.V.I.S. HUD

Assistente vocale con interfaccia olografica: server locale in Python (aiohttp) e frontend web senza build.

## Avvio

Doppio clic su `start_jarvis.bat`, oppure:

```powershell
.\.jarvis_venv\Scripts\python.exe main.py
```

Si apre `http://127.0.0.1:8765` in una finestra di Chrome o Edge. Opzioni: `--no-browser`, `--port N`.
Chiudendo la finestra il server si ferma dopo circa 20 secondi (non con `--no-browser`).

Prima installazione:

```powershell
py -3.12 -m venv .jarvis_venv
```

```powershell
.\.jarvis_venv\Scripts\python.exe -m pip install -r requirements.txt
```

Al primo avvio Supertonic scarica il modello (circa 400 MB) in `%USERPROFILE%\.cache\supertonic3`.

## Voce

| Motore | Dove gira | Note |
|---|---|---|
| **Automatico** (predefinito) | — | Cartesia se è presente la chiave API, altrimenti Supertonic |
| **Supertonic 3** | locale, solo CPU | 44,1 kHz, 10 voci, italiano. Licenza modello: OpenRAIL-M |
| Piper | locale, solo CPU | usa i modelli in `models/`, il più leggero |
| Cartesia Sonic | cloud | chiave da [play.cartesia.ai](https://play.cartesia.ai); piano gratuito di 20.000 caratteri al mese, senza uso commerciale |

La risposta viene sintetizzata frase per frase mentre il modello sta ancora scrivendo.

**Crediti Cartesia.** Quando Cartesia risponde `quota_exceeded` (crediti finiti) J.A.R.V.I.S. passa a Supertonic per
tutte le frasi successive, senza ritentare Cartesia a ogni frase e senza modificare le impostazioni: la voce scelta per
Cartesia e quella scelta per Supertonic restano ciascuna la propria. Un avviso lo segnala, e il modulo SINTESI in
alto a sinistra mostra il motore in uso. Il ritorno a Cartesia avviene così:

- **con la chiave admin** (facoltativa, `sk_car_admin_...` da [play.cartesia.ai/keys/admin](https://play.cartesia.ai/keys/admin),
  oppure variabile `CARTESIA_ADMIN_API_KEY`): il saldo si legge ogni 2 minuti mentre Cartesia è sospesa
  (ogni 10 altrimenti, e compare nel modulo) e Cartesia riprende da sola quando il credito torna;
- **senza**: il saldo non è leggibile con la chiave normale. Controlla il credito sul sito e premi
  «Riattiva Cartesia» in Impostazioni. Salvare una chiave Cartesia nuova la riattiva subito.

Errori di rete o del server Cartesia fanno ripiegare su Supertonic per 30 secondi, poi si riprova da sole.
Una chiave rifiutata (401/403) sospende Cartesia finché non la cambi o premi «Riattiva».

## Wake-word

È attiva di default (si può spegnere da Impostazioni). Le frasi sono libere, separate da virgola; il valore iniziale è
`ciao jarvis, svegliati jarvis`. Si può dire il comando nello stesso fiato: «ciao Jarvis, che ore sono?».
Dopo l'attivazione, a ogni risposta si torna in ascolto senza ripetere la frase; dopo qualche secondo
di silenzio (o con `Esc`) si torna ad aspettare la wake-word.

Il riconoscimento è locale (faster-whisper `base`, circa 145 MB scaricati al primo uso): il browser invia al
server solo gli spezzoni in cui sente parlare. La wake-word è sospesa mentre l'assistente parla.
La finestra deve restare aperta; dopo l'avvio può servire un clic perché il browser abiliti l'audio.

## Modello IA

Tre modelli in catena: **Grok** (xAI, `grok-4.7`) → **Gemini** → **Ollama** (locale). Si parte da quello scelto in
Impostazioni e si scende: un modello senza chiave API viene saltato, uno che fallisce (chiave rifiutata, credito
finito, sovraccarico, rete, nessun testo entro 20-25 secondi, risposta vuota) lascia il posto al successivo con un avviso.
Il modello locale è l'ultimo ripiego e viene sempre provato.

- Ogni modello usa la **propria** impostazione (`grok_model`, `gemini_model`, `ollama_model`): ripiegare non cambia
  nulla di ciò che hai scelto. Scegliendo «Gemini» la catena parte da Gemini, scegliendo «Ollama» resta solo il locale.
- Un modello che ha fallito viene escluso dai turni successivi, per non pagare ogni volta il tentativo a vuoto:
  60 secondi dopo sovraccarico, errori di rete o 429; 10 minuti dopo 401/402/403/404 (chiave, credito, permessi).
  Poi si riprova da soli e un avviso segnala il ritorno. «Riprova ora» in Impostazioni (o salvare una chiave nuova) non
  aspetta la scadenza: utile dopo aver ricaricato il credito.
- Se un modello fallisce **dopo** aver iniziato a rispondere, l'errore viene mostrato e non si passa a un altro modello:
  non si può ricucire una risposta a metà.
- Grok usa la Responses API di xAI con ragionamento `low`: al livello predefinito (`high`) il primo testo arriva
  troppo tardi per un assistente vocale. Con `grok_model` diverso da `grok-4.7` che rifiuta il parametro, si riprova senza.
- Gemini: modello predefinito `gemini-3.5-flash-lite`; in caso di sovraccarico si prova
  `gemini-3.1-flash-lite` e poi `gemma-4-26b-a4b-it`, prima di passare a Ollama.

Le chiavi API si inseriscono in Impostazioni o con le variabili d'ambiente `XAI_API_KEY`, `GEMINI_API_KEY`,
`CARTESIA_API_KEY`.

## Comandi

`Spazio` parla / interrompi ascolto · `Invio` invia · `Esc` ferma tutto.
La barra in basso ha: microfono, stop, registro, conversazione continua, voce, memoria, impostazioni,
azzera, schermo intero.

## Privacy

- Il server ascolta solo su `127.0.0.1` e rifiuta richieste da altri siti.
- La wake-word è riconosciuta sul PC e l'audio non viene salvato.
- Il riconoscimento dei comandi è quello del browser: l'audio del microfono va ai server di Google (Chrome) o Microsoft (Edge).
- Con Grok il testo e la memoria vanno a xAI, con Gemini a Google (solo se non c'è un modello cloud disponibile restano sul PC con Ollama); con Cartesia il testo da leggere va a Cartesia.
- Il meteo è attivo solo se imposti una città (inviata a Open-Meteo).
- Le chiavi API in `jarvis_settings.json` sono cifrate con AES-256-GCM (`enc:v1:...`). La chiave maestra da 256 bit
  si crea al primo salvataggio in `%LOCALAPPDATA%\JARVIS\master.key` (Linux/macOS: `~/.config/jarvis/master.key`),
  fuori dal progetto: copiare, zippare o committare la cartella non la porta con sé. Un file di impostazioni con chiavi
  in chiaro viene riscritto cifrato al primo avvio. Il file è comunque escluso da git.
  Protegge da condivisioni accidentali, backup e repository, non da un programma che gira con il tuo utente su questo PC.
  **Fai un backup di `master.key`**: se la perdi le chiavi cifrate non si recuperano e vanno reinserite
  (J.A.R.V.I.S. non ne crea una nuova da solo, e non cancella le chiavi cifrate che non riesce a leggere).
  Spostando J.A.R.V.I.S. su un altro PC copia anche `master.key`, oppure reinserisci le chiavi.

## Struttura

```
main.py          avvio server + browser
jarvis/          server, llm, tts, memoria, telemetria, impostazioni
web/             index.html, style.css, app.js, reactor.js, voice.js, wake.js
tests/           python -m unittest discover -s tests
```

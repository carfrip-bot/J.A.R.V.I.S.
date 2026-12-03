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
| **Supertonic 3** (predefinito) | locale, solo CPU | 44,1 kHz, 10 voci, italiano. Licenza modello: OpenRAIL-M |
| Piper | locale, solo CPU | usa i modelli in `models/`, il più leggero |
| Cartesia Sonic | cloud | chiave da [play.cartesia.ai](https://play.cartesia.ai); piano gratuito di 20.000 caratteri al mese, senza uso commerciale |

La risposta viene sintetizzata frase per frase mentre il modello sta ancora scrivendo. Se il motore scelto
fallisce (es. quota Cartesia finita) si passa automaticamente a quello locale.

## Wake-word

È attiva di default (si può spegnere da Impostazioni). Le frasi sono libere, separate da virgola; il valore iniziale è
`ciao jarvis, svegliati jarvis`. Si può dire il comando nello stesso fiato: «ciao Jarvis, che ore sono?».
Dopo l'attivazione, a ogni risposta si torna in ascolto senza ripetere la frase; dopo qualche secondo
di silenzio (o con `Esc`) si torna ad aspettare la wake-word.

Il riconoscimento è locale (faster-whisper `base`, circa 145 MB scaricati al primo uso): il browser invia al
server solo gli spezzoni in cui sente parlare. La wake-word è sospesa mentre l'assistente parla.
La finestra deve restare aperta; dopo l'avvio può servire un clic perché il browser abiliti l'audio.

## Modello IA

Ollama (locale) o Gemini (cloud), dalle impostazioni. Le chiavi API si inseriscono lì o con le variabili
d'ambiente `GEMINI_API_KEY` e `CARTESIA_API_KEY`.
Il modello Gemini predefinito è `gemini-3.5-flash-lite`; in caso di sovraccarico si prova
`gemini-3.1-flash-lite` e poi `gemma-4-26b-a4b-it`.

## Comandi

`Spazio` parla / interrompi ascolto · `Invio` invia · `Esc` ferma tutto.
La barra in basso ha: microfono, stop, registro, conversazione continua, voce, memoria, impostazioni,
azzera, schermo intero.

## Privacy

- Il server ascolta solo su `127.0.0.1` e rifiuta richieste da altri siti.
- La wake-word è riconosciuta sul PC e l'audio non viene salvato.
- Il riconoscimento dei comandi è quello del browser: l'audio del microfono va ai server di Google (Chrome) o Microsoft (Edge).
- Con Gemini il testo e la memoria vanno a Google; con Cartesia il testo da leggere va a Cartesia.
- Il meteo è attivo solo se imposti una città (inviata a Open-Meteo).
- `jarvis_settings.json` contiene le chiavi API in chiaro ed è escluso da git.

## Struttura

```
main.py          avvio server + browser
jarvis/          server, llm, tts, memoria, telemetria, impostazioni
web/             index.html, style.css, app.js, reactor.js, voice.js, wake.js
tests/           python -m unittest discover -s tests
```

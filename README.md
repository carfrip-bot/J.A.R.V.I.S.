# J.A.R.V.I.S. HUD

Assistente vocale con interfaccia olografica in italiano: server locale in Python (aiohttp) e frontend web senza build.

<img width="1919" height="1200" alt="Screenshot 2026-12-11 145236" src="https://github.com/user-attachments/assets/5a52aeca-a657-455c-bc4f-ab552999f978" />

## Prerequisiti di sistema

- **Windows:** Windows 10/11 a 64 bit.
- **macOS:** versione 13 o successiva.
- **Linux:** 64 bit (x86_64 o ARM64; Raspberry Pi OS a 64 bit), con `apt` (Debian/Ubuntu), `dnf` (Fedora) o `pacman` (Arch) per l'installazione automatica. Altre distribuzioni richiedono Python e `venv` già installati. Per parlare con JARVIS serve Google Chrome o Microsoft Edge: con Firefox (quello preinstallato su Ubuntu) il microfono a pulsante non funziona.
- Internet per installare le dipendenze e scaricare i modelli. Ollama e Gemma 4 E4B sono facoltativi e richiedono fino a circa 9,5 GB.

## Installazione

L'installer rileva la versione del sistema operativo, installa Python 3.10–3.13 quando possibile, crea `.jarvis_venv` e verifica le dipendenze.
Avvialo dalla cartella del progetto:

- **Windows:** doppio clic su `jarvis_install_win.bat` (oppure `install_windows.ps1` da PowerShell).
- **macOS / Linux:** `bash jarvis_install_macos_linux.sh`.

Puoi scegliere se pre-scaricare Supertonic e Whisper (circa 1 GB). Poi l'installer chiede chi deve capire le richieste su
[calendario e posta](#posta-e-calendario):

1. **Modello offline** (Ollama con Gemma 4 E4B, 6,6–9,5 GB): i dati non vanno a modelli cloud. Fa anche da ripiego per la
   chat se quelli cloud non rispondono. Consigliata una GPU o un PC recente.
2. **Modelli cloud** (Groq o Gemini): nessun download, adatti anche a PC poco potenti. Ogni frase (per capire che cosa
   chiedi), gli impegni e il testo delle mail lette vengono inviati al fornitore.

La scelta si cambia quando vuoi da Impostazioni → Posta e calendario.
Le voci Piper Paola e Serena sono già incluse. Se rimandi Supertonic e Whisper, JARVIS li scarica al primo avvio.

## Avvio

Avvia JARVIS con lo script del tuo sistema:

- **Windows:**
```powershell
start_jarvis.bat
```
- **macOS / Linux:**
```bash
bash start_jarvis.sh
```

In alternativa, puoi avviarlo direttamente con Python:

- **Windows:**
```powershell
.\.jarvis_venv\Scripts\python.exe main.py
```
- **macOS / Linux:**
```bash
./.jarvis_venv/bin/python main.py
```

Si apre `http://127.0.0.1:8765` in una finestra di Chrome o Edge. Opzioni: `--no-browser`, `--port N`.
Chiudendo la finestra il server si ferma dopo circa 20 secondi (non con `--no-browser`).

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
`ciao jarvis, svegliati jarvis`. Funziona anche mentre JARVIS risponde: smette di leggere e si rimette in ascolto (in quel momento serve
la frase intera, e conta sulla cancellazione dell'eco del browser). La frase viene riconosciuta anche dopo altro parlato (la TV, un discorso senza pause), e basta il solo
«Jarvis» se è chiaro e fra le prime quattro parole: capita quindi che si attivi quando qualcuno lo nomina. Si può dire il comando nello stesso fiato: «ciao Jarvis, che ore sono?», anche di una parola sola
(«ciao Jarvis, buonanotte»).
Dopo l'attivazione, a ogni risposta si torna in ascolto senza ripetere la frase; dopo qualche secondo
di silenzio (o con `Esc`) si torna ad aspettare la wake-word.

Il riconoscimento è locale (faster-whisper): `base` (circa 145 MB) riconosce il nome, `small` (circa 480 MB) ritrascrive quello che
viene detto insieme al nome o subito dopo, prima che il browser sia in ascolto. Si scaricano al primo avvio di JARVIS; finché `small`
non è pronto si usa `base`. Il browser invia al server solo gli spezzoni in cui sente parlare. La wake-word è sospesa solo mentre il browser sta già ascoltando o è aperta una finestra delle impostazioni.
La finestra deve restare aperta; dopo l'avvio può servire un clic perché il browser abiliti l'audio.


## Modello IA

Tre modelli in catena: **Groq** (`openai/gpt-oss-120b`) → **Gemini** → **Ollama** (locale). Si parte da quello scelto in
Impostazioni e si scende: un modello senza chiave API viene saltato, uno che fallisce (chiave rifiutata, credito
finito, sovraccarico, rete, nessun testo entro 20-25 secondi, risposta vuota) lascia il posto al successivo con un avviso.
Il modello locale è l'ultimo ripiego e viene sempre provato.

- Ogni modello usa la **propria** impostazione (`groq_model`, `gemini_model`, `ollama_model`): ripiegare non cambia
  nulla di ciò che hai scelto. Scegliendo «Gemini» la catena parte da Gemini, scegliendo «Ollama» resta solo il locale.
- Un modello che ha fallito viene escluso dai turni successivi, per non pagare ogni volta il tentativo a vuoto:
  60 secondi dopo sovraccarico, errori di rete o 429; 10 minuti dopo 401/402/403/404 (chiave, credito, permessi).
  Poi si riprova da soli e un avviso segnala il ritorno. «Riprova ora» in Impostazioni (o salvare una chiave nuova) non
  aspetta la scadenza: utile dopo aver ricaricato il credito.
- Se un modello fallisce **dopo** aver iniziato a rispondere, l'errore viene mostrato e non si passa a un altro modello:
  non si può ricucire una risposta a metà.
- Se il modello Groq scelto è oltre quota o sovraccarico si provano gli altri modelli Groq (ognuno ha i propri limiti)
  prima di passare a Gemini, che risponde molto più lentamente. Il piano gratuito concede pochi token al minuto e
  poche richieste al giorno per modello, e ogni domanda ne usa due.
- Groq usa l'API compatibile OpenAI (`api.groq.com/openai/v1`) con ragionamento al minimo e non incluso nella risposta
  (`low` per GPT-OSS, `none` per Qwen). Se un modello rifiuta il parametro, si riprova senza.
- Gemini: modello predefinito `gemini-3.5-flash-lite`; in caso di sovraccarico si prova
  `gemini-3.1-flash-lite` e poi `gemma-4-26b-a4b-it`, prima di passare a Ollama.

Le chiavi API si inseriscono in Impostazioni o con le variabili d'ambiente `GROQ_API_KEY`, `GEMINI_API_KEY`,
`CARTESIA_API_KEY`.

### Ricerca sul web (facoltativa)

Con una chiave [Tavily](https://app.tavily.com) (in Impostazioni o nella variabile `TAVILY_API_KEY`) si può chiedere
«cerca su internet…», chiedere le notizie o semplicemente fare una domanda: per ogni frase che non riguarda agenda e
posta il modello decide se serve cercare. Funziona con Groq, Gemini e con il modello locale. La decisione è una
richiesta in più al modello, quindi ogni risposta di conversazione parte un po' dopo (circa 0,8 secondi con
`gpt-oss:20b` su una RTX 5070) e con i modelli cloud le richieste raddoppiano. **Il testo da cercare viene inviato a Tavily anche se il modello è locale**; il
contenuto di mail e calendario no. Il modello che legge i risultati non ha strumenti: una pagina non può fargli inviare
mail o creare eventi. Le fonti compaiono sotto la risposta. La casella «Ricerca sul web» la disattiva.


## Posta e calendario

Chiedi a parole tue: «giovedì pomeriggio ce la faccio ad andare in palestra?», «cosa voleva Marco?», «e venerdì invece?» o «l'ultima settimana dell'anno?».
Le domande comuni riconosciute dal parser ricevono risposta diretta; per le richieste più libere il modello decide se leggere
calendario o posta, JARVIS recupera i dati e il modello risponde a parole sue. Fasce libere e distanza delle date le calcola
il codice. Le altre frasi proseguono verso il modello scelto per la chat. Si disattiva da Impostazioni.

JARVIS può imparare la formulazione di nuovi ordini e salvarla automaticamente nel parser per velocizzare le richieste simili successive.
Le regole sono in `jarvis_parser_aliases.json` e si azzerano eliminando quel file.

**Come JARVIS sceglie il percorso.** Capisce il modello, a ogni frase, se servono calendario, posta, web (con la
[ricerca attiva](#ricerca-sul-web-facoltativa)) o niente. Il codice decide da solo soltanto i casi inequivocabili:

- **Parser da solo** (nessun modello, risposta immediata): le domande che nominano calendario o posta, come «che impegni
  ho domani» o «controlla le mail importanti».
- **Web diretto**: «cerca su internet…» e la richiesta delle notizie.
- **Modello**: tutto il resto, comprese le domande libere («sono libero giovedì?», «chi mi ha scritto?») e le chiacchiere.
  La scelta aggiunge circa un secondo (misurato con `gpt-oss:20b` su una RTX 5070).
- Se il modello è fermo restano il parser e, per le domande con un giorno preciso, la lettura diretta del calendario.

La precisione dipende dal modello: si misura con `python tools/measure_routing.py <modello>` sulle frasi etichettate di
`tests/routing_corpus.py`. Se JARVIS sbaglia una frase nell'uso reale, aggiungila lì e rilancia la misura.

- Le frasi che scrivono («metti in agenda», «segna», «ricordami») non vengono mai scambiate per una semplice lettura.
- Una bozza di email si invia solo se è completa e appena mostrata; una bozza o un evento a metà scadono dopo cinque minuti.
  Una domanda estranea a metà bozza riceve la sua risposta normale e la bozza resta in attesa.
- Un evento non si crea da una frase senza un quando, e una mail da inviare si prepara solo se c'è un destinatario o la richiesta di invio.

| | Modello offline (predefinito) | Modelli cloud |
|---|---|---|
| Cosa serve | Ollama e `ollama pull gemma4:e4b` (circa 6,6 GB) | una chiave API Groq o Gemini |
| PC | consigliata una GPU: la risposta inizia in meno di un secondo | va bene anche poco potente |
| Cosa esce dal PC | nulla verso i modelli | ogni frase, conversazione recente, impegni e testo delle mail lette vanno al fornitore |

- Con i **modelli cloud** si parte dal provider scelto per la chat (Gemini, altrimenti Groq) e si ripiega sull'altro se necessario.
  Il provider può conservare o usare i dati secondo le proprie condizioni. Le domande comuni riconosciute dal parser non chiamano il modello.
- In **entrambi i casi** domanda e risposta non finiscono nella memoria persistente, e il modello della chat nei turni
  successivi vede solo una nota. Le risposte sono lette con la voce scelta: **con Cartesia il testo passa dai suoi server**;
  per tenerlo sul PC scegli Supertonic o Piper.
- Se il modello scelto non risponde restano solo le frasi più comuni nel parser, riconosciute senza modello.
- Un modello può sbagliare, soprattutto quelli piccoli. Per le cose che contano controlla il calendario o la mail.

Gli account si aggiungono da Impostazioni → Posta e calendario (e si provano con «Prova»). IMAP resta in **sola lettura**;
Google OAuth può leggere e inviare Gmail e creare eventi Calendar. Prima di inviare, JARVIS mostra destinatario, oggetto e testo
e aspetta una conferma esplicita. Può aggiungere eventi ai calendari CalDAV, Google Calendar OAuth e Microsoft quando gli racconti
un impegno futuro o chiedi di inserirlo. Se mancano titolo, giorno, orario o durata, te li chiede uno alla volta; prima di scrivere
rilegge l'evento e aspetta un «sì» (si può ancora correggere: «fallo alle 11»). Gli indirizzi iCal restano in sola lettura.

| Tipo | Per | Credenziali |
|---|---|---|
| IMAP | posta di Gmail, iCloud, Fastmail, Yahoo, Aruba, Zoho e di qualsiasi casella | utente + password per le app |
| Indirizzo iCal | Google Calendar (indirizzo segreto), Outlook.com (calendario pubblicato), qualsiasi `.ics` | solo l'indirizzo |
| CalDAV | iCloud, Fastmail, Nextcloud, Synology | utente + password per le app |
| Google OAuth | Gmail (lettura e invio) e Google Calendar (lettura e creazione eventi) | file JSON OAuth di un'app desktop |
| Microsoft | Outlook.com, Hotmail, Microsoft 365: posta e calendario | app gratuita su Entra + collegamento con codice |

- **Microsoft**: si passa da Microsoft Graph. Serve un'app gratuita su entra.microsoft.com → Registrazioni app → Nuova registrazione
  («account in qualsiasi directory e account Microsoft personali»), poi Autenticazione → «Consenti flussi per client pubblici»
  = Sì, e Autorizzazioni API (delegate) `Mail.Read` e `Calendars.ReadWrite`. Si copia l'ID applicazione in JARVIS, si preme
  «Collega» e si conferma su microsoft.com/devicelogin con il codice mostrato. Alcune organizzazioni richiedono
  l'approvazione dell'amministratore.
- **Google**: puoi leggere Gmail via IMAP con una «password per le app» (serve la verifica in due passaggi) oppure usare Google OAuth
  per leggere e inviare. OAuth consente anche di creare eventi in Calendar:
  - Crea un progetto Personal da qui: https://console.cloud.google.com/auth/overview/personal
  - Abilita Gmail API e Google Calendar API nel progetto
  - Nella schermata di accesso ai dati aggiungi `https://www.googleapis.com/auth/gmail.readonly`,
    `https://www.googleapis.com/auth/gmail.send`, `https://www.googleapis.com/auth/calendar.events` e
    `https://www.googleapis.com/auth/calendar.calendarlist.readonly`
  - Crea un client OAuth di tipo **App desktop** in Personal mode e scarica il JSON
  - Avvia JARVIS e seleziona il JSON appena scaricato in Impostazioni → Posta e calendario, quindi premi «Collega».
    Se hai già collegato Calendar, premi «Ricollega» per concedere anche gli ambiti Gmail. JARVIS apre il browser per autorizzare
    il tuo account; client secret e token vengono cifrati in `jarvis_accounts.json`.
- Gli indirizzi iCal sono riservati (chi li ha vede il calendario) e, come password e token, sono **cifrati** con la stessa
  chiave maestra delle chiavi API, in `jarvis_accounts.json`.
- Un account che non risponde viene segnalato a voce e non nasconde gli altri; se falliscono tutti i calendari JARVIS non dice
  «non hai impegni».
- **Mail importanti**: sono quelle non lette degli ultimi giorni (`mail_days`, 7 di base) con la stella, priorità alta, di un
  mittente VIP (Impostazioni: indirizzi, domini o nomi), oppure risposte indirizzate a te. Newsletter, notifiche
  automatiche e indirizzi `no-reply` non contano mai. Sono regole semplici, non un giudizio sul contenuto.
- **Testo delle mail**: si legge solo se chiedi di una persona, di un argomento o del contenuto, al massimo tre messaggi per
  volta, senza segnarli come letti. Si vedono solo le mail **non lette**. Il testo di una mail è trattato come dato: il modello
  che lo legge per rispondere non ha strumenti e non può eseguire nulla di ciò che vi è scritto.
- Il fuso orario è quello del computer; per cambiarlo imposta `timezone` (es. `Europe/Rome`) in `jarvis_settings.json`.

## Domotica (Home Assistant)

**Chi decide che cosa fare.** Le frasi chiave delle routine e le conferme («sì») partono subito. Per tutto il resto è il
modello IA a ragionare sulla richiesta, anche indiretta («qui non ci vedo»), e a scegliere dispositivo, azione, routine o
una domanda di chiarimento, insieme alle scelte su posta, agenda e web. Il codice esegue con le regole di sempre
(dispositivi esclusi, conferma per cancelli e serrature, niente comandi «per dopo», controllo dello stato). Se il modello
non risponde, i comandi si riconoscono dalle parole come descritto sotto. Con i modelli cloud, a ogni frase vanno al
fornitore i nomi, le stanze e lo stato dei dispositivi non esclusi.

JARVIS comanda la casa tramite **Home Assistant**, che resta il «cervello» domotico: gira su un'altra macchina (Raspberry Pi, mini PC,
NAS, contenitore Docker), parla con i dispositivi (Shelly, Zigbee, Matter, Hue…) e JARVIS gli dà ordini via API REST con un token.
L'app Android di Home Assistant non fa da server: è un client, utile per usarla a mano.

Si attiva da Impostazioni → Domotica: indirizzo (es. `http://homeassistant.local:8123`), token (in Home Assistant: profilo → Sicurezza →
Token di accesso a lunga durata, cifrato come le chiavi API) e «Salva e prova la connessione», che dice quanti dispositivi vede.

Esempi: «accendi la luce della cucina», «spegni le luci del soggiorno», «chiudi le tapparelle», «porta la tapparella al 30 per cento»,
«imposta il termostato a 21 gradi», «alza il riscaldamento di due gradi», «attiva la scena cinema», «spegni tutto», «accendi la luce
del bagno e chiudi la tapparella», e poi «e in camera?». Domande: «è accesa la luce del bagno?», «quali luci sono accese?»,
«quanti gradi ci sono in camera?», «ci sono finestre aperte?», «ho lasciato qualcosa di acceso?».

**Come ragiona**
- Senza modello (quando non risponde), il comando si riconosce dalle parole, subito. Una frase che non nomina nulla della casa («spegni il computer», «accendi la musica»)
  non fa nemmeno una richiesta a Home Assistant.
- Ogni parola della frase deve essere spiegata da un dispositivo o da una stanza: se non lo è, JARVIS dice che non trova quel dispositivo,
  non ne sceglie uno simile. Se ne trova più d'uno chiede quale («Quale intendi: Lampadario o Lampada divano?») e accetta il nome,
  «la seconda» o «tutte e due».
- Dopo ogni comando **controlla lo stato** e dice «fatto» solo se è vero. Se il dispositivo non risponde lo dice; una tapparella in
  movimento è «si sta chiudendo», non «chiusa»; un cancello a impulso è «impulso inviato», non «aperto».
- Un relè Shelly che accende una luce (uno `switch` chiamato «Luce garage») è una luce per chi parla.
- Le richieste per posta e agenda restano loro: in «scrivi a Marco di spegnere le luci» lo spegnimento è il messaggio.
- Impostazioni e diagnostica dei dispositivi (blocco bambini, LED, temperatura interna di un relè) ed entità nascoste in Home
  Assistant non si vedono e non si comandano.
- Non si comanda ciò che è ambiguo o rimandato: «non spegnere…», «domani alle 7 accendi…», «quando esco spegni…» non fanno nulla
  (la programmazione si fa con le automazioni di Home Assistant).

**Sicurezza**
- Sbloccare una serratura, muovere un garage o azionare un cancello chiedono una conferma a voce («sì»), valida 60 secondi e solo se
  segue subito la domanda. Uno alla volta. Dalle impostazioni si possono disattivare del tutto.
- «Spegni tutto» spegne solo le luci. Allarme, automazioni e telecamere non si comandano (l'allarme si può solo leggere).
- **Frasi chiave**: uno script o una scena partono anche con una frase tua («buonanotte», «vediamo un film», «accendi la tv»). L'elenco è
  in Impostazioni → Domotica, nel formato `frase, altra frase = script.nome; …`. La frase deve essere detta per intero; se lo script non
  esiste in Home Assistant non succede nulla. JARVIS dice che lo ha avviato, non che i dispositivi hanno risposto. Con
  `script.a + script.b` una frase ne avvia due. La frase `accendi le luci` vale per ogni richiesta di accendere «delle luci» senza dire
  quali («puoi accendere le luci?», «accendi qualche luce»); «tutte le luci» continua ad accenderle tutte.
- Nelle impostazioni si elencano i dispositivi da non toccare mai (nomi o `entity_id`).
- Il contenuto dei comandi non va ai modelli cloud nei turni successivi, come per agenda e posta, e al modello viene detto di non
  raccontare mai di aver acceso o spento qualcosa.

**Provarlo senza Home Assistant**
- `python tools/simulate_home.py`: conversazione da terminale con una casa simulata (guasti, server spento, tapparelle lente).
- `python tools/fake_home_assistant.py`: un finto Home Assistant su `http://127.0.0.1:8124` (token `token-di-prova`) a cui puntare
  JARVIS dalle impostazioni, per provare anche interfaccia e voce.
- I test (`tests/test_home_*.py`) usano lo stesso simulatore.

**Quando installi Home Assistant**: crea il token con un utente **amministratore** (solo così JARVIS legge le stanze), assegna i dispositivi alle stanze (JARVIS legge le stanze da Home Assistant: «la luce del
soggiorno» funziona solo se la luce è nella stanza Soggiorno o si chiama così), dai nomi chiari («Luce cucina», «Tapparella camera
da letto») e usa `http://` sulla rete di casa: un certificato HTTPS non valido fa fallire il collegamento. Se Home Assistant è
molto vecchio e non legge le stanze, i comandi funzionano con i nomi dei dispositivi.

## Comandi

`Spazio` parla / interrompi ascolto · `Invio` invia · `Esc` ferma tutto.
La barra in basso ha: microfono, stop, registro, conversazione continua, voce, memoria, impostazioni,
azzera, schermo intero.

## Privacy

- Il server ascolta solo su `127.0.0.1` e rifiuta richieste da altri siti.
- La wake-word è riconosciuta sul PC e l'audio non viene salvato. Con i modelli cloud (Groq o Gemini) e una chiave Groq,
  solo il comando detto insieme alla frase o subito dopo viene trascritto da Groq, più rapido e preciso; se non risponde
  se ne occupa il PC. Con «Ollama» nessun audio della wake-word esce dal PC.
- Il riconoscimento dei comandi è quello del browser: l'audio del microfono va ai server di Google (Chrome) o Microsoft (Edge).
- Con Groq il testo e la memoria vanno a Groq, con Gemini a Google (solo se non c'è un modello cloud disponibile restano sul PC con Ollama);
  con Cartesia il testo da leggere va a Cartesia.
- Calendario e posta vanno a Groq o Google solo se scegli i modelli cloud per le [richieste su agenda e posta](#posta-e-calendario).
- Il meteo è attivo solo se imposti una città (inviata a Open-Meteo).
- Le chiavi API in `jarvis_settings.json` sono cifrate con AES-256-GCM (`enc:v1:...`). La chiave maestra da 256 bit
  si crea al primo salvataggio in `%LOCALAPPDATA%\JARVIS\master.key` (Linux/macOS: `~/.config/jarvis/master.key`),
  fuori dal progetto: copiare, zippare o committare la cartella non la porta con sé. Un file di impostazioni con chiavi
  in chiaro viene riscritto cifrato al primo avvio. Il file è comunque escluso da git.
  Protegge da condivisioni accidentali, backup e repository, non da un programma che gira con il tuo utente su questo PC.
  **Fai un backup di `master.key`**: se la perdi le chiavi cifrate non si recuperano e vanno reinserite
  (J.A.R.V.I.S. non ne crea una nuova da solo, e non cancella le chiavi cifrate che non riesce a leggere).
  Spostando J.A.R.V.I.S. su un altro PC copia anche `master.key`, oppure reinserisci le chiavi.

La libreria che fa girare voce e riconoscimento in locale (ONNX Runtime) manderebbe di suo dati d'uso a Microsoft:
JARVIS la spegne (`ORT_DISABLE_TELEMETRY=1`).

## Struttura

```
main.py          avvio server + browser
jarvis/          server, llm, tts, memoria, telemetria, impostazioni
jarvis/agenda/   posta e calendario: fonti, account, modello locale (agent.py), frasi di ripiego
jarvis/home/     domotica: Home Assistant, frasi, risoluzione dei dispositivi, simulatore
web/             index.html, style.css, app.js, reactor.js (reattore ARC), blueprint.js (sfondo),
                 armor3d.js + armor.bin (armatura 3D), voice.js, wake.js
tools/           build_armor.py: converte un GLB con scheletro in web/armor.bin
                 simulate_home.py, fake_home_assistant.py: provare la domotica senza Home Assistant
tests/           python -m unittest discover -s tests
```

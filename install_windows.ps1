$ErrorActionPreference = "Stop"
# La libreria della voce (ONNX Runtime) non deve mandare dati d'uso a Microsoft.
$env:ORT_DISABLE_TELEMETRY = "1"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Test-Python([string]$Path, [string[]]$Prefix = @()) {
    if (-not (Test-Path $Path)) { return $false }
    try {
        & $Path @Prefix -c "import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] < (3,14) else 1)" 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

$Python = $null
$PythonPrefix = @()
# Cerca tra tutte le versioni installate (3.10-3.13), in ordine di preferenza, prima di installarne una nuova.
$Wanted = @("3.12", "3.13", "3.11", "3.10")
$PyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($PyLauncher) {
    foreach ($Version in $Wanted) {
        if (Test-Python $PyLauncher.Source @("-$Version")) {
            $Python = $PyLauncher.Source
            $PythonPrefix = @("-$Version")
            break
        }
    }
}
if (-not $Python) {
    $Candidates = @()
    foreach ($Version in $Wanted) {
        $Tag = $Version.Replace(".", "")
        $Candidates += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python$Tag\python.exe")
        $Candidates += (Join-Path $env:ProgramFiles "Python$Tag\python.exe")
        $Command = Get-Command "python$Version" -ErrorAction SilentlyContinue
        if ($Command) { $Candidates += $Command.Source }
    }
    foreach ($Name in @("python3", "python")) {
        # Get-Command -All trova anche le copie dietro la prima nel PATH, escluso il falso python del Microsoft Store.
        foreach ($Command in @(Get-Command $Name -All -ErrorAction SilentlyContinue)) {
            if ($Command.Source -and $Command.Source -notlike "*\WindowsApps\*") { $Candidates += $Command.Source }
        }
    }
    $Python = $Candidates | Where-Object { Test-Python $_ } | Select-Object -First 1
}

if (-not $Python) {
    $Winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $Winget) {
        Start-Process "https://www.python.org/downloads/windows/"
        throw "Serve Python da 3.10 a 3.13 e winget non è disponibile. Installa Python 3.12 dal sito appena aperto, poi rilancia questo script."
    }
    Write-Host "Python non trovato: installo Python 3.12 tramite winget..."
    & $Winget.Source install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "Installazione di Python non riuscita (winget, codice $LASTEXITCODE)." }
    $Candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        "$env:ProgramFiles\Python312\python.exe"
    )
    $Python = $Candidates | Where-Object { Test-Python $_ } | Select-Object -First 1
    if (-not $Python) {
        $PyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($PyLauncher -and (Test-Python $PyLauncher.Source @("-3.12"))) { $Python = $PyLauncher.Source; $PythonPrefix = @("-3.12") }
    }
    if (-not $Python) { throw "Python 3.12 è stato installato ma non riesco a trovarlo. Chiudi e riapri PowerShell, poi rilancia l'installer." }
}

$VenvPython = Join-Path $Root ".jarvis_venv\Scripts\python.exe"
$VenvRoot = Join-Path $Root ".jarvis_venv"
if (Test-Path $VenvPython) {
    if (-not (Test-Python $VenvPython)) {
        throw "L'ambiente .jarvis_venv esistente non è valido o usa una versione Python fuori dal supporto (3.10-3.13). Rimuovi solo la cartella .jarvis_venv e rilancia l'installer."
    }
} else {
    if (Test-Path $VenvRoot) { throw "Esiste .jarvis_venv ma non è un ambiente Windows valido. Rimuovi solo la cartella .jarvis_venv e rilancia l'installer." }
    Write-Host "Creo l'ambiente Python isolato..."
    & $Python @PythonPrefix -m venv (Join-Path $Root ".jarvis_venv")
    if ($LASTEXITCODE -ne 0) { throw "Creazione dell'ambiente virtuale non riuscita." }
}

Write-Host "Installo/verifico le dipendenze di JARVIS..."
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Aggiornamento di pip non riuscito." }
& $VenvPython -m pip install -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Installazione delle dipendenze non riuscita." }
& $VenvPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "Sono presenti conflitti tra dipendenze Python." }
& $VenvPython -c "import aiohttp, psutil, supertonic, piper, faster_whisper, cryptography, dateutil, tzdata"
if ($LASTEXITCODE -ne 0) { throw "La verifica delle librerie installate non è riuscita." }

Write-Host ""
Write-Host "Installazione completata. Python:"
& $VenvPython --version
$Model = Join-Path $Root "models\it_IT-paola-medium.onnx"
$NeedPiperModel = -not ((Test-Path $Model) -and (Test-Path "$Model.json"))
$PiperLabel = if ($NeedPiperModel) { "Piper Paola 63 MB (se manca)" } else { "Piper Paola e Serena già incluse" }
$SpeechModels = Read-Host "Scarico ora i modelli locali mancanti? Supertonic circa 400 MB + Whisper base e small circa 625 MB; $PiperLabel"
if ($SpeechModels -match "^(s|si|sì|y|yes)$") {
    if ($NeedPiperModel) {
        & $VenvPython -m piper.download_voices --download-dir (Join-Path $Root "models") it_IT-paola-medium
        if ($LASTEXITCODE -ne 0) { throw "Download della voce Piper non riuscito." }
    }
    & $VenvPython (Join-Path $Root "tools\download_speech_models.py")
    if ($LASTEXITCODE -ne 0) { throw "Download Supertonic/Whisper non riuscito." }
}

Write-Host ""
Write-Host "Chi deve capire le richieste su calendario e posta?"
Write-Host "  1) Modello offline (Ollama + Gemma 4 E4B): calendario e mail non vengono inviati a modelli in cloud."
Write-Host "     Fa anche da ripiego per la chat se il cloud non risponde. Download di circa 6,6-9,5 GB oltre a Ollama;"
Write-Host "     consigliata una GPU o un PC recente."
Write-Host "  2) Modelli in cloud (Groq o Gemini): più efficienti, adatti anche a PC poco potenti, nessun download."
Write-Host "     Serve la chiave API, da inserire in Impostazioni."
Write-Host "     ATTENZIONE: ogni tua frase, gli impegni e il testo delle mail lette vengono inviati ai server del"
Write-Host "     fornitore, che può conservarli o usarli secondo le proprie condizioni." -ForegroundColor Yellow
Write-Host "  In entrambi i casi, con la voce Cartesia il testo letto ad alta voce passa dai suoi server."
$AiChoice = ""
for ($i = 0; $i -lt 5 -and $AiChoice -notin @("1", "2"); $i++) { $AiChoice = "$(Read-Host 'Scelta (1 o 2)')".Trim() }
if ($AiChoice -in @("1", "2")) {
    $AiMode = if ($AiChoice -eq "1") { "local" } else { "cloud" }
    & $VenvPython (Join-Path $Root "tools\set_agenda_ai.py") $AiMode
    if ($LASTEXITCODE -ne 0) { throw "Salvataggio della scelta non riuscito." }
} else {
    Write-Warning "Nessuna scelta: resta il modello offline (senza scaricarlo ora). Puoi cambiare da Impostazioni."
}
if ($AiChoice -eq "1") {
    $ModelPath = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $env:USERPROFILE ".ollama\models" }
    $FreeBytes = [System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot($ModelPath)).AvailableFreeSpace
    if ($FreeBytes -lt 12GB) { Write-Warning ("Sul disco dei modelli Ollama restano {0:N1} GB. Gemma può occuparne fino a circa 9,5 GB, oltre ai file temporanei." -f ($FreeBytes / 1GB)) }
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        $Winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($Winget) {
            & $Winget.Source install --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements
            if ($LASTEXITCODE -ne 0) { throw "Installazione di Ollama non riuscita." }
        } else {
            Invoke-RestMethod https://ollama.com/install.ps1 | Invoke-Expression
        }
    }
    $OllamaCommand = Get-Command ollama -ErrorAction SilentlyContinue
    $OllamaExe = if ($OllamaCommand) { $OllamaCommand.Source } else { Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
    if (-not (Test-Path $OllamaExe) -and -not $OllamaCommand) { throw "Ollama installato ma comando non trovato. Riapri PowerShell e rilancia lo script." }
    try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 } catch {
        Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WindowStyle Hidden
        $Ready = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Seconds 1
            try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2; $Ready = $true; break } catch {}
        }
        if (-not $Ready) { throw "Ollama è installato ma il servizio locale non si avvia. Apri Ollama dal menu Start e rilancia lo script." }
    }
    & $OllamaExe pull gemma4:e4b
    if ($LASTEXITCODE -ne 0) { throw "Download Gemma 4 E4B non riuscito. Avvia Ollama e rilancia: ollama pull gemma4:e4b" }
}

$RunNow = Read-Host "Vuoi avviare JARVIS adesso? (S/N)"
if ($RunNow -match "^(s|si|sì|y|yes)$") { & $VenvPython (Join-Path $Root "main.py") }

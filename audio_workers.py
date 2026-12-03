import os
import asyncio
import tempfile
import wave
import re
from PySide6.QtCore import QThread, Signal

try:
    import azure.cognitiveservices.speech as speechsdk
    HAS_AZURE_SPEECH = True
except ImportError:
    HAS_AZURE_SPEECH = False

try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

try:
    import pyttsx3
    HAS_PYTTSX3 = True
except ImportError:
    HAS_PYTTSX3 = False

try:
    from piper import PiperVoice
    HAS_PIPER = True
except ImportError:
    HAS_PIPER = False


class VoiceInputWorker(QThread):
    text_recognized = Signal(str)
    level_updated = Signal(float)
    status_changed = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, device_index: int | None = None):
        super().__init__()
        self.device_index = device_index
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            import speech_recognition as sr
        except ImportError:
            self.error_occurred.emit(
                "Libreria 'SpeechRecognition' o 'PyAudio' mancante.\n"
                "Installa con: pip install SpeechRecognition pyaudio"
            )
            return

        recognizer = sr.Recognizer()
        recognizer.pause_threshold = 0.8
        recognizer.dynamic_energy_threshold = True

        try:
            with sr.Microphone(device_index=self.device_index) as source:
                self.status_changed.emit("Calibrazione rumore...")
                recognizer.adjust_for_ambient_noise(source, duration=0.25)
                if self._is_cancelled:
                    return

                self.status_changed.emit("In ascolto... parla ora")
                self.level_updated.emit(0.45)

                audio = recognizer.listen(source, timeout=8, phrase_time_limit=25)
                if self._is_cancelled:
                    return

                self.level_updated.emit(0.15)
                self.status_changed.emit("Trascrizione vocale...")
                text = recognizer.recognize_google(audio, language="it-IT")
                if text and not self._is_cancelled:
                    self.text_recognized.emit(text.strip())
                else:
                    self.error_occurred.emit("Nessun parlato rilevato.")
        except sr.WaitTimeoutError:
            if not self._is_cancelled:
                self.error_occurred.emit("Timeout ascolto: nessun comando vocale rilevato.")
        except sr.UnknownValueError:
            if not self._is_cancelled:
                self.error_occurred.emit("Audio non comprensibile, riprova.")
        except Exception as e:
            if not self._is_cancelled:
                self.error_occurred.emit(f"Errore microfono/STT: {e}")


class TTSWorker(QThread):
    audio_ready = Signal(str)
    finished_offline = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        text: str,
        voice: str = "it-IT-DiegoNeural",
        engine: str = "auto",
        rate: str = "+12%",
        pitch: str = "+0Hz",
        azure_key: str | None = None,
        azure_region: str | None = None,
        azure_endpoint: str | None = None,
    ):
        super().__init__()
        self.text = self._clean_for_speech(text)
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        self.engine = engine  # "auto" | "azure" | "edge" | "pyttsx3"
        self.azure_key = (
            azure_key
            or os.environ.get("AZURE_SPEECH_KEY")
            or os.environ.get("SPEECH_KEY")
            or ""
        ).strip()
        self.azure_region = (
            azure_region
            or os.environ.get("AZURE_SPEECH_REGION")
            or os.environ.get("SPEECH_REGION")
            or ""
        ).strip()
        self.azure_endpoint = (
            azure_endpoint
            or os.environ.get("AZURE_SPEECH_ENDPOINT")
            or os.environ.get("SPEECH_ENDPOINT")
            or ""
        ).strip()
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        cleaned = (
            text.replace("**", "")
            .replace("*", "")
            .replace("#", "")
            .replace("`", "")
            .replace("\r\n", "\n")
        )
        # Rimuove prefissi di elenchi puntati/numerati a inizio riga per evitare pause innaturali
        cleaned = re.sub(r"(?m)^\s*(?:[-•*]|\d+\.)\s+", "", cleaned)
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
        return " ".join(lines)

    def _synth_azure(self) -> str | None:
        if not HAS_AZURE_SPEECH or not self.azure_key:
            return None
        if not self.azure_region and not self.azure_endpoint:
            return None

        tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
        tmp_path = tmp_file.name
        tmp_file.close()

        if self.azure_endpoint:
            speech_config = speechsdk.SpeechConfig(
                endpoint=self.azure_endpoint,
                subscription=self.azure_key,
            )
        else:
            speech_config = speechsdk.SpeechConfig(
                subscription=self.azure_key,
                region=self.azure_region,
            )

        speech_config.speech_synthesis_voice_name = self.voice
        audio_config = speechsdk.audio.AudioOutputConfig(filename=tmp_path)
        synthesizer = speechsdk.SpeechSynthesizer(
            speech_config=speech_config,
            audio_config=audio_config,
        )

        result = synthesizer.speak_text_async(self.text).get()
        if self._is_cancelled:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            return None

        if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
                return tmp_path

        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

        if result.reason == speechsdk.ResultReason.Canceled:
            details = result.cancellation_details
            raise RuntimeError(f"Azure TTS annullato: {details.reason} - {details.error_details}")

        raise RuntimeError(f"Sintesi Azure TTS non completata (reason={result.reason}).")

    def _synth_edge(self) -> str | None:
        if not HAS_EDGE_TTS:
            return None

        tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
        tmp_path = tmp_file.name
        tmp_file.close()

        async def _synth():
            communicate = edge_tts.Communicate(
                self.text,
                self.voice,
                rate=self.rate,
                pitch=self.pitch,
            )
            await communicate.save(tmp_path)

        asyncio.run(_synth())
        if not self._is_cancelled and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            return tmp_path
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return None

    def _synth_piper(self) -> str | None:
        if not HAS_PIPER:
            raise RuntimeError(
                "Piper non installato. Attiva l'ambiente del progetto e installa con: pip install piper-tts"
            )

        model_path = self.voice if self.voice.lower().endswith(".onnx") else ""
        model_path = model_path or os.environ.get("PIPER_MODEL", "").strip()
        if not model_path:
            project_dir = os.path.dirname(os.path.abspath(__file__))
            candidates = (
                os.path.join(project_dir, "models", "it_IT-paola-medium.onnx"),
                os.path.join(project_dir, "models", "it_IT-serena-medium.onnx"),
                os.path.join(project_dir, "models", "it_IT-serena-high.onnx"),
            )
            model_path = next((path for path in candidates if os.path.isfile(path)), "")
        if not model_path:
            raise RuntimeError(
                "Modello Piper non trovato. Scarica una voce italiana in 'models' oppure imposta PIPER_MODEL."
            )
        if not os.path.isfile(model_path):
            raise RuntimeError(f"Modello Piper non trovato: {model_path}")

        tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
        tmp_path = tmp_file.name
        tmp_file.close()
        try:
            voice = PiperVoice.load(model_path)
            with wave.open(tmp_path, "wb") as wav_file:
                voice.synthesize_wav(self.text, wav_file)
            if self._is_cancelled:
                return None
            if os.path.getsize(tmp_path) > 44:
                return tmp_path
            raise RuntimeError("Piper ha prodotto un file audio vuoto.")
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def run(self):
        if not self.text or self._is_cancelled:
            self.finished_offline.emit()
            return
        
        if HAS_EDGE_TTS:
            try:
                mp3_path = self._synth_edge()
                if mp3_path and not self._is_cancelled:
                    self.audio_ready.emit(mp3_path)
                    return
            except Exception:
                pass

        if HAS_PYTTSX3 and not self._is_cancelled:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 195)
                for v in engine.getProperty("voices"):
                    if any(
                        k in v.name.lower() or k in v.id.lower()
                        for k in ("italian", "it-it", "elsa", "cosimo")
                    ):
                        engine.setProperty("voice", v.id)
                        break
                engine.say(self.text)
                engine.runAndWait()
                self.finished_offline.emit()
                return
            except Exception as e:
                self.error_occurred.emit(f"Errore sintesi vocale offline: {e}")
                return

        self.error_occurred.emit("Nessun motore TTS disponibile.")

        # 1. Edge-TTS (se richiesto o in modalità auto)
        if self.engine in ("edge", "auto"):
            try:
                mp3_path = self._synth_edge()
                if mp3_path and not self._is_cancelled:
                    self.audio_ready.emit(mp3_path)
                    return
            except Exception:
                if self.engine == "edge":
                    self.error_occurred.emit("Errore durante la sintesi con edge-tts.")
                    return

        # 2. Piper TTS locale
        if self.engine == "piper":
            try:
                wav_path = self._synth_piper()
                if wav_path and not self._is_cancelled:
                    self.audio_ready.emit(wav_path)
                    return
                self.finished_offline.emit()
                return
            except Exception as e:
                self.error_occurred.emit(f"Errore Piper TTS: {e}")
                return

        # 3. Fallback locale pyttsx3
        if self.engine in ("pyttsx3", "auto") and HAS_PYTTSX3:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 185)
                for v in engine.getProperty("voices"):
                    if any(
                        k in v.name.lower() or k in v.id.lower()
                        for k in ("italian", "it-it", "elsa", "cosimo")
                    ):
                        engine.setProperty("voice", v.id)
                        break
                engine.say(self.text)
                engine.runAndWait()
                self.finished_offline.emit()
                return
            except Exception as e:
                self.error_occurred.emit(f"Errore sintesi vocale offline: {e}")
                return

        self.error_occurred.emit("Nessun motore TTS disponibile o configurato.")

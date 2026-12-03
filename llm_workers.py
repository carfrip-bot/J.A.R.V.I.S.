import json
import urllib.request
import urllib.error
from PySide6.QtCore import QThread, Signal
from config import OLLAMA_URL

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False


class OllamaWorker(QThread):
    token_received = Signal(str)
    finished_success = Signal()
    error_occurred = Signal(str)

    def __init__(self, model_name: str, messages: list[dict], system_prompt: str):
        super().__init__()
        self.model_name = model_name
        self.messages = messages
        self.system_prompt = system_prompt
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        full_messages = [{"role": "system", "content": self.system_prompt}] + self.messages
        payload = {
            "model": self.model_name,
            "messages": full_messages,
            "stream": True,
            "think": False,
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            OLLAMA_URL,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                for line in response:
                    if self._is_cancelled:
                        break
                    if not line:
                        continue
                    chunk = json.loads(line.decode("utf-8"))
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        self.token_received.emit(content)
                    if chunk.get("done", False):
                        break
            self.finished_success.emit()
        except urllib.error.URLError as e:
            self.error_occurred.emit(
                f"Impossibile connettersi a Ollama ({OLLAMA_URL}).\n"
                f"Assicurati che Ollama sia avviato e che il modello '{self.model_name}' sia scaricato.\n\nDettagli: {e}"
            )
        except Exception as e:
            self.error_occurred.emit(f"Errore imprevisto: {e}")


class GeminiWorker(QThread):
    token_received = Signal(str)
    finished_success = Signal()
    error_occurred = Signal(str)

    def __init__(self, api_key: str, model_name: str, messages: list[dict], system_prompt: str):
        super().__init__()
        self.api_key = api_key.strip()
        self.model_name = model_name
        self.messages = messages
        self.system_prompt = system_prompt
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def _build_contents(self) -> list[types.Content]:
        contents: list[types.Content] = []
        for msg in self.messages:
            role = "model" if msg.get("role") == "assistant" else "user"
            text = msg.get("content", "")
            if not text:
                continue
            contents.append(
                types.Content(
                    role=role,
                    parts=[types.Part.from_text(text=text)],
                )
            )
        return contents

    def run(self):
        if not HAS_GENAI:
            self.error_occurred.emit(
                "Il pacchetto 'google-genai' non è installato.\n"
                "Installalo con: pip install google-genai"
            )
            return

        if not self.api_key:
            self.error_occurred.emit(
                "API Key Gemini mancante.\n"
                "Clicca su '🔑 API KEY' in alto per configurarla."
            )
            return

        try:
            client = genai.Client(api_key=self.api_key)
            stream = client.models.generate_content_stream(
                model=self.model_name,
                contents=self._build_contents()[-12:],
                config=types.GenerateContentConfig(
                    system_instruction=self.system_prompt,
                    max_output_tokens=512,
                    thinking_config=types.ThinkingConfig(
                        thinking_level=types.ThinkingLevel.MINIMAL,
                    ),
                ),
            )
            for chunk in stream:
                if self._is_cancelled:
                    break
                text = getattr(chunk, "text", None)
                if text:
                    self.token_received.emit(text)
            self.finished_success.emit()
        except Exception as e:
            self.error_occurred.emit(f"Errore Gemini API ({self.model_name}):\n{e}")

import os
from collections import deque
from PySide6.QtCore import Qt, QThread, QTimer, QSettings, QUrl
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QMessageBox,
    QScrollArea,
    QFrame,
    QComboBox,
    QInputDialog,
    QLineEdit,
    QCheckBox,
    QDialog,
    QPlainTextEdit,
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput

from config import (
    OLLAMA_MODELS,
    GEMINI_MODELS,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_GEMINI_MODEL,
    TTS_VOICES,
    DEFAULT_TTS_VOICE,
    JARVIS_SYSTEM_PROMPT,
)
from memory_store import MemoryStore
from llm_workers import OllamaWorker, GeminiWorker
from audio_workers import VoiceInputWorker, TTSWorker
from hud_widgets import JarvisCoreWidget, ChatInput, MessageBubble

DEFAULT_TTS_RATE = "+12%"
DEFAULT_TTS_PITCH = "+0Hz"
TTS_CHUNK_MIN_CHARS = 70
MAX_PREFETCH_AHEAD = 2


class JarvisHudWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("MyChatbotStudio", "HybridChat")
        self.memory = MemoryStore()

        self.messages: list[dict] = []
        self.bubbles: list[MessageBubble] = []
        self.llm_worker: QThread | None = None
        self.stt_worker: VoiceInputWorker | None = None
        self.prefetch_worker: TTSWorker | None = None
        self.active_ai_bubble: MessageBubble | None = None
        self.current_audio_file: str | None = None

        self.pending_text_queue: deque[str] = deque()
        self.ready_audio_queue: deque[str] = deque()
        self.tts_buffer: str = ""
        self.is_playing_audio: bool = False

        saved_provider = self.settings.value("provider", "ollama")
        self.provider: str = saved_provider if saved_provider in ("ollama", "gemini") else "ollama"
        self.ollama_model: str = self.settings.value("ollama_model", DEFAULT_OLLAMA_MODEL)
        self.gemini_model: str = self.settings.value("gemini_model", DEFAULT_GEMINI_MODEL)
        self.tts_voice: str = self.settings.value("tts_voice", DEFAULT_TTS_VOICE)
        self.tts_rate: str = self.settings.value("tts_rate", DEFAULT_TTS_RATE)
        self.tts_pitch: str = self.settings.value("tts_pitch", DEFAULT_TTS_PITCH)

        self.resize(1180, 740)
        self.setMinimumSize(860, 560)

        self._setup_audio_player()
        self._setup_ui()
        self._sync_model_combo()
        self._refresh_header_info()
        self._apply_jarvis_theme()

    def _setup_audio_player(self):
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(1.0)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.playbackStateChanged.connect(self._on_playback_state_changed)

    def _get_gemini_api_key(self) -> str:
        saved_key = (self.settings.value("gemini_api_key", "") or "").strip()
        if saved_key:
            return saved_key
        return (os.environ.get("GEMINI_API_KEY") or "").strip()

    def _current_model(self) -> str:
        return self.ollama_model if self.provider == "ollama" else self.gemini_model

    def _setup_ui(self):
        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # --- BARRA SUPERIORE TELEMETRIA HUD ---
        header = QFrame()
        header.setObjectName("topHeader")
        header.setFixedHeight(60)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 0, 16, 0)
        header_layout.setSpacing(8)

        self.status_dot = QLabel("◈")
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setFont(QFont("Consolas", 13, QFont.Weight.Bold))

        self.title_lbl = QLabel("J.A.R.V.I.S. // HUD")
        self.title_lbl.setObjectName("headerTitle")
        self.title_lbl.setFont(QFont("Consolas", 11, QFont.Weight.Bold))

        self.provider_combo = QComboBox()
        self.provider_combo.setObjectName("hudCombo")
        self.provider_combo.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.provider_combo.addItem("LOCAL // OLLAMA", "ollama")
        self.provider_combo.addItem("CLOUD // GEMINI", "gemini")
        idx = self.provider_combo.findData(self.provider)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.currentIndexChanged.connect(self.on_provider_changed)

        self.model_combo = QComboBox()
        self.model_combo.setObjectName("hudCombo")
        self.model_combo.setEditable(True)
        self.model_combo.setFont(QFont("Consolas", 9))
        self.model_combo.currentTextChanged.connect(self.on_model_changed)

        self.voice_combo = QComboBox()
        self.voice_combo.setObjectName("hudCombo")
        self.voice_combo.setFont(QFont("Consolas", 9))
        for label, voice_id in TTS_VOICES:
            self.voice_combo.addItem(label, voice_id)
        v_idx = self.voice_combo.findData(self.tts_voice)
        if v_idx >= 0:
            self.voice_combo.setCurrentIndex(v_idx)
        self.voice_combo.currentIndexChanged.connect(self.on_voice_changed)

        self.api_key_btn = QPushButton("🔑 API KEY")
        self.api_key_btn.setObjectName("secBtn")
        self.api_key_btn.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.api_key_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.api_key_btn.clicked.connect(self.configure_api_key)

        self.memory_btn = QPushButton(f"🧠 MEMORIA ({self.memory.count()})")
        self.memory_btn.setObjectName("secBtn")
        self.memory_btn.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.memory_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.memory_btn.setToolTip("Visualizza o cancella la memoria persistente globale")
        self.memory_btn.clicked.connect(self.open_memory_dialog)

        self.clear_btn = QPushButton("RESET LOG")
        self.clear_btn.setObjectName("secBtn")
        self.clear_btn.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setToolTip("Pulisce la finestra chat corrente mantenendo la memoria globale")
        self.clear_btn.clicked.connect(self.clear_chat)

        header_layout.addWidget(self.status_dot)
        header_layout.addWidget(self.title_lbl)
        header_layout.addWidget(self.provider_combo)
        header_layout.addWidget(self.model_combo)
        header_layout.addWidget(self.voice_combo)
        header_layout.addWidget(self.api_key_btn)
        header_layout.addStretch()
        header_layout.addWidget(self.memory_btn)
        header_layout.addWidget(self.clear_btn)
        root_layout.addWidget(header)

        # --- CORPO PRINCIPALE ---
        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        left_panel = QFrame()
        left_panel.setObjectName("leftHudPanel")
        left_panel.setFixedWidth(300)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(18, 22, 18, 22)
        left_layout.setSpacing(14)

        sys_tag = QLabel("CORE TELEMETRY // MK-VII")
        sys_tag.setObjectName("hudSubLabel")
        sys_tag.setFont(QFont("Consolas", 8.5, QFont.Weight.Bold))
        sys_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.core_widget = JarvisCoreWidget()

        self.status_label = QLabel("SISTEMA PRONTO")
        self.status_label.setObjectName("hudStatusMain")
        self.status_label.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)

        self.mic_btn = QPushButton("🎙  PARLA CON J.A.R.V.I.S.")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setFixedHeight(46)
        self.mic_btn.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.clicked.connect(self.toggle_listening)

        self.tts_enabled_chk = QCheckBox("Risposta vocale attiva (TTS)")
        self.tts_enabled_chk.setObjectName("hudCheck")
        self.tts_enabled_chk.setFont(QFont("Segoe UI", 9.5))
        self.tts_enabled_chk.setChecked(True)

        self.loop_mode_chk = QCheckBox("Conversazione continua (Auto-ascolto)")
        self.loop_mode_chk.setObjectName("hudCheck")
        self.loop_mode_chk.setFont(QFont("Segoe UI", 9.5))
        self.loop_mode_chk.setChecked(False)

        self.stop_voice_btn = QPushButton("■  SILENZIA VOCE")
        self.stop_voice_btn.setObjectName("secBtn")
        self.stop_voice_btn.setFixedHeight(34)
        self.stop_voice_btn.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.stop_voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_voice_btn.clicked.connect(self.stop_all_activity)

        left_layout.addWidget(sys_tag)
        left_layout.addStretch(1)
        left_layout.addWidget(self.core_widget, alignment=Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(self.status_label)
        left_layout.addStretch(1)
        left_layout.addWidget(self.mic_btn)
        left_layout.addWidget(self.tts_enabled_chk)
        left_layout.addWidget(self.loop_mode_chk)
        left_layout.addWidget(self.stop_voice_btn)

        body_layout.addWidget(left_panel)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("chatScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.chat_container = QWidget()
        self.chat_container.setObjectName("chatContainer")
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(24, 18, 24, 18)
        self.chat_layout.setSpacing(10)

        self.welcome_widget = QWidget()
        welcome_layout = QVBoxLayout(self.welcome_widget)
        welcome_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome_layout.setSpacing(8)

        welcome_title = QLabel("INTERFACCIA VOCALE J.A.R.V.I.S. ATTIVA")
        welcome_title.setObjectName("welcomeTitle")
        welcome_title.setFont(QFont("Consolas", 14, QFont.Weight.Bold))
        welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.welcome_sub = QLabel("")
        self.welcome_sub.setObjectName("welcomeSub")
        self.welcome_sub.setFont(QFont("Segoe UI", 9.5))
        self.welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        welcome_layout.addWidget(welcome_title)
        welcome_layout.addWidget(self.welcome_sub)

        self.chat_layout.addStretch(1)
        self.chat_layout.addWidget(self.welcome_widget)
        self.chat_layout.addStretch(1)

        self.scroll_area.setWidget(self.chat_container)
        right_layout.addWidget(self.scroll_area, stretch=1)

        bottom_wrapper = QWidget()
        bottom_wrapper.setObjectName("bottomWrapper")
        bottom_outer = QVBoxLayout(bottom_wrapper)
        bottom_outer.setContentsMargins(24, 8, 24, 16)
        bottom_outer.setSpacing(4)

        self.input_container = QFrame()
        self.input_container.setObjectName("inputContainer")
        composer_layout = QHBoxLayout(self.input_container)
        composer_layout.setContentsMargins(14, 6, 8, 6)
        composer_layout.setSpacing(8)

        self.input_box = ChatInput()
        self.input_box.setObjectName("chatInput")
        self.input_box.setFont(QFont("Segoe UI", 10))
        self.input_box.send_requested.connect(self.send_text_message)

        self.action_btn = QPushButton("↑")
        self.action_btn.setObjectName("sendBtn")
        self.action_btn.setFixedSize(36, 36)
        self.action_btn.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.clicked.connect(self.on_action_clicked)

        composer_layout.addWidget(self.input_box, stretch=1)
        composer_layout.addWidget(self.action_btn, alignment=Qt.AlignmentFlag.AlignBottom)

        bottom_outer.addWidget(self.input_container)
        right_layout.addWidget(bottom_wrapper)

        body_layout.addWidget(right_panel, stretch=1)
        root_layout.addLayout(body_layout, stretch=1)

    def _sync_model_combo(self):
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        if self.provider == "ollama":
            models = list(OLLAMA_MODELS)
            if self.ollama_model not in models:
                models.insert(0, self.ollama_model)
            self.model_combo.addItems(models)
            self.model_combo.setCurrentText(self.ollama_model)
        else:
            models = list(GEMINI_MODELS)
            if self.gemini_model not in models:
                models.insert(0, self.gemini_model)
            self.model_combo.addItems(models)
            self.model_combo.setCurrentText(self.gemini_model)
        self.model_combo.blockSignals(False)

    def _refresh_header_info(self):
        model = self._current_model()
        self.memory_btn.setText(f"🧠 MEMORIA ({self.memory.count()})")
        if self.provider == "ollama":
            self.setWindowTitle(f"J.A.R.V.I.S. HUD // Ollama ({model})")
            self.api_key_btn.setVisible(False)
            self.input_box.setPlaceholderText(f"Invia comando testuale o usa il microfono ({model})...")
            self.welcome_sub.setText(
                f"Motore locale Ollama ({model}) • Memoria globale attiva: {self.memory.count()} voci"
            )
        else:
            self.setWindowTitle(f"J.A.R.V.I.S. HUD // Gemini Cloud ({model})")
            self.api_key_btn.setVisible(True)
            has_key = bool(self._get_gemini_api_key())
            self.api_key_btn.setText("🔑 KEY OK" if has_key else "🔑 KEY !")
            self.input_box.setPlaceholderText(f"Invia comando testuale o usa il microfono ({model})...")
            self.welcome_sub.setText(
                f"Motore cloud Gemini API ({model}) • Memoria globale attiva: {self.memory.count()} voci"
            )

    def on_provider_changed(self):
        self.stop_all_activity()
        new_provider = self.provider_combo.currentData()
        if new_provider in ("ollama", "gemini"):
            self.provider = new_provider
            self.settings.setValue("provider", self.provider)
            self._sync_model_combo()
            self._refresh_header_info()
            self._set_hud_state("idle", "MOTORE AGGIORNATO")

    def on_model_changed(self, text: str):
        model_name = text.strip()
        if not model_name:
            return
        if self.provider == "ollama":
            self.ollama_model = model_name
            self.settings.setValue("ollama_model", model_name)
        else:
            self.gemini_model = model_name
            self.settings.setValue("gemini_model", model_name)
        self._refresh_header_info()

    def on_voice_changed(self):
        voice = self.voice_combo.currentData()
        if voice:
            self.tts_voice = voice
            self.settings.setValue("tts_voice", voice)

    def configure_api_key(self):
        current_key = self._get_gemini_api_key()
        key, ok = QInputDialog.getText(
            self,
            "Configura Gemini API Key",
            "Inserisci la tua API Key di Google AI Studio / Gemini:",
            QLineEdit.EchoMode.Password,
            current_key,
        )
        if ok:
            cleaned = key.strip()
            self.settings.setValue("gemini_api_key", cleaned)
            self._refresh_header_info()

    def open_memory_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Archivio Memoria Persistente Globale")
        dlg.resize(620, 440)
        dlg.setStyleSheet("background-color: #091220; color: #e0f2fe;")

        layout = QVBoxLayout(dlg)
        info = QLabel(
            f"Totale elementi memorizzati: {self.memory.count()} (salvati in {self.memory.path}).\n"
            "Questa memoria rimane attiva anche dopo RESET LOG e tra modelli diversi."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        viewer = QPlainTextEdit()
        viewer.setReadOnly(True)
        viewer.setPlainText(self.memory.format_archive_preview(limit=100))
        viewer.setStyleSheet("background-color: #060b14; color: #bae6fd; border: 1px solid #1e3a5f;")
        layout.addWidget(viewer)

        btn_row = QHBoxLayout()
        wipe_btn = QPushButton("🗑 Cancella tutta la memoria")
        wipe_btn.setStyleSheet("background-color: #7f1d1d; color: #ffffff; padding: 6px 12px; border-radius: 6px;")
        close_btn = QPushButton("Chiudi")
        close_btn.setStyleSheet("background-color: #0f1c2e; color: #7dd3fc; padding: 6px 14px; border-radius: 6px;")

        def _wipe():
            confirm = QMessageBox.question(
                dlg,
                "Conferma cancellazione",
                "Vuoi cancellare definitivamente tutta la memoria persistente su disco?",
            )
            if confirm == QMessageBox.StandardButton.Yes:
                self.memory.clear_all()
                viewer.setPlainText(self.memory.format_archive_preview())
                self._refresh_header_info()

        wipe_btn.clicked.connect(_wipe)
        close_btn.clicked.connect(dlg.accept)

        btn_row.addWidget(wipe_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        dlg.exec()

    def _apply_jarvis_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget#centralWidget, QWidget#chatContainer, QWidget#bottomWrapper {
                background-color: #060b14;
                color: #e0f2fe;
            }
            QFrame#topHeader {
                background-color: #091220;
                border-bottom: 1px solid #16324f;
            }
            QFrame#leftHudPanel {
                background-color: #08101c;
                border-right: 1px solid #16324f;
            }
            QLabel#headerTitle {
                color: #38bdf8;
                letter-spacing: 1px;
            }
            QLabel#statusDot {
                color: #06b6d4;
            }
            QLabel#hudSubLabel {
                color: #64748b;
                letter-spacing: 1.5px;
            }
            QLabel#hudStatusMain {
                color: #7dd3fc;
            }
            QLabel#welcomeTitle {
                color: #38bdf8;
                letter-spacing: 1.5px;
            }
            QLabel#welcomeSub {
                color: #94a3b8;
            }
            QCheckBox#hudCheck {
                color: #cbd5e1;
                spacing: 8px;
            }
            QCheckBox#hudCheck::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #0284c7;
                background-color: #0f172a;
            }
            QCheckBox#hudCheck::indicator:checked {
                background-color: #06b6d4;
                border: 1px solid #67e8f9;
            }
            QComboBox#hudCombo {
                background-color: #0f1c2e;
                color: #bae6fd;
                border: 1px solid #1e3a5f;
                border-radius: 8px;
                padding: 5px 10px;
            }
            QComboBox#hudCombo:hover {
                border: 1px solid #38bdf8;
            }
            QPushButton#secBtn {
                background-color: #0f1c2e;
                color: #7dd3fc;
                border: 1px solid #1e3a5f;
                border-radius: 8px;
                padding: 5px 10px;
            }
            QPushButton#secBtn:hover {
                background-color: #162a45;
                border: 1px solid #38bdf8;
            }
            QPushButton#micBtn {
                background-color: #0369a1;
                color: #ffffff;
                border: 1.5px solid #38bdf8;
                border-radius: 12px;
            }
            QPushButton#micBtn:hover {
                background-color: #0284c7;
            }
            QPushButton#micBtn[listening="true"] {
                background-color: #059669;
                border: 1.5px solid #34d399;
            }
            QScrollArea#chatScroll {
                background-color: #060b14;
                border: none;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 7px;
            }
            QScrollBar::handle:vertical {
                background: #1e3a5f;
                border-radius: 3px;
                min-height: 28px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QFrame#userBubble {
                background-color: #0c4a6e;
                border: 1px solid #0284c7;
                border-radius: 14px;
                border-bottom-right-radius: 3px;
            }
            QLabel#userText {
                color: #f0f9ff;
                background: transparent;
            }
            QFrame#aiBubble {
                background-color: #0b1626;
                border: 1px solid #1e3a5f;
                border-radius: 14px;
                border-bottom-left-radius: 3px;
            }
            QLabel#aiText {
                color: #e2e8f0;
                background: transparent;
            }
            QLabel#aiSenderLabel {
                color: #38bdf8;
                background: transparent;
            }
            QLabel#aiAvatar {
                background-color: #0284c7;
                color: #ffffff;
                border-radius: 10px;
                font-size: 11px;
                font-weight: bold;
            }
            QFrame#inputContainer {
                background-color: #0b1626;
                border: 1px solid #1e3a5f;
                border-radius: 18px;
            }
            QFrame#inputContainer:focus-within {
                border: 1.5px solid #38bdf8;
            }
            QTextEdit#chatInput {
                background: transparent;
                color: #f0f9ff;
                border: none;
                padding: 6px 4px;
            }
            QPushButton#sendBtn {
                background-color: #0284c7;
                color: #ffffff;
                border: none;
                border-radius: 18px;
            }
            QPushButton#sendBtn:hover {
                background-color: #0ea5e9;
            }
            QPushButton#sendBtn[generating="true"] {
                background-color: #dc2626;
            }
        """)

    def _set_hud_state(self, state: str, label_text: str):
        self.core_widget.set_state(state)
        self.status_label.setText(label_text.upper())
        is_listening = state == "listening"
        self.mic_btn.setProperty("listening", "true" if is_listening else "false")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        self.mic_btn.setText("⏹  INTERROMPI ASCOLTO" if is_listening else "🎙  PARLA CON J.A.R.V.I.S.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        viewport_w = self.scroll_area.viewport().width() - 48
        for bubble in self.bubbles:
            bubble.set_max_bubble_width(viewport_w)

    def _scroll_to_bottom(self):
        QTimer.singleShot(
            10,
            lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            ),
        )

    def _add_bubble(self, role: str, text: str = "", sender_name: str = "J.A.R.V.I.S.") -> MessageBubble:
        if self.welcome_widget.isVisible():
            self.welcome_widget.hide()
            if self.chat_layout.count() > 0:
                item = self.chat_layout.takeAt(0)
                del item

        bubble = MessageBubble(role, text, sender_name=sender_name)
        viewport_w = self.scroll_area.viewport().width() - 48
        bubble.set_max_bubble_width(viewport_w)

        insert_pos = max(0, self.chat_layout.count() - 1)
        self.chat_layout.insertWidget(insert_pos, bubble)
        self.bubbles.append(bubble)
        self._scroll_to_bottom()
        return bubble

    def toggle_listening(self):
        if self.stt_worker and self.stt_worker.isRunning():
            self.stt_worker.cancel()
            self._set_hud_state("idle", "ASCOLTO ANNULLATO")
            return

        self._stop_audio_playback()
        if self.llm_worker and self.llm_worker.isRunning():
            return

        self._set_hud_state("listening", "IN ASCOLTO...")
        self.stt_worker = VoiceInputWorker()
        self.stt_worker.level_updated.connect(self.core_widget.set_audio_level)
        self.stt_worker.status_changed.connect(lambda msg: self.status_label.setText(msg.upper()))
        self.stt_worker.text_recognized.connect(self._on_voice_recognized)
        self.stt_worker.error_occurred.connect(self._on_voice_error)
        self.stt_worker.start()

    def _on_voice_recognized(self, text: str):
        self._set_hud_state("thinking", "COMANDO RICEVUTO")
        self._dispatch_user_prompt(text)

    def _on_voice_error(self, err_msg: str):
        self._set_hud_state("idle", err_msg)

    def on_action_clicked(self):
        if self.llm_worker and self.llm_worker.isRunning():
            self.llm_worker.cancel()
            if self.active_ai_bubble:
                self.active_ai_bubble.finalize_markdown()
            self._set_generating(False)
            self._set_hud_state("idle", "ELABORAZIONE INTERROTTA")
        else:
            self.send_text_message()

    def send_text_message(self):
        if self.llm_worker and self.llm_worker.isRunning():
            return
        user_text = self.input_box.toPlainText().strip()
        if not user_text:
            return
        self.input_box.clear()
        self._dispatch_user_prompt(user_text)

    def _clear_tts_queues(self):
        self.pending_text_queue.clear()
        self.tts_buffer = ""
        self.is_playing_audio = False
        if self.prefetch_worker and self.prefetch_worker.isRunning():
            self.prefetch_worker.cancel()
        while self.ready_audio_queue:
            queued_path = self.ready_audio_queue.popleft()
            if os.path.exists(queued_path):
                try:
                    os.remove(queued_path)
                except OSError:
                    pass

    def _dispatch_user_prompt(self, user_text: str):
        if self.provider == "gemini" and not self._get_gemini_api_key():
            self.configure_api_key()
            if not self._get_gemini_api_key():
                self._set_hud_state("idle", "API KEY MANCANTE")
                return

        self._stop_audio_playback()
        self._clear_tts_queues()

        self.memory.add_entry(user_text, role="user", backend=self.provider)
        self._refresh_header_info()

        self.messages.append({"role": "user", "content": user_text})
        self._add_bubble("user", user_text)

        sender_label = f"J.A.R.V.I.S. // {self._current_model()}"
        self.active_ai_bubble = self._add_bubble("assistant", "", sender_name=sender_label)
        self._set_generating(True)
        self._set_hud_state("thinking", "ELABORAZIONE RISPOSTA...")

        system_prompt = self.memory.build_system_prompt(JARVIS_SYSTEM_PROMPT)
        model_name = self._current_model()

        if self.provider == "ollama":
            self.llm_worker = OllamaWorker(model_name, self.messages, system_prompt)
        else:
            self.llm_worker = GeminiWorker(
                self._get_gemini_api_key(),
                model_name,
                self.messages,
                system_prompt,
            )

        self.llm_worker.token_received.connect(self._append_stream_text)
        self.llm_worker.finished_success.connect(self._on_generation_finished)
        self.llm_worker.error_occurred.connect(self._on_generation_error)
        self.llm_worker.start()

    def _append_stream_text(self, text: str):
        if self.active_ai_bubble:
            self.active_ai_bubble.append_token(text)
            self._scroll_to_bottom()

        if self.tts_enabled_chk.isChecked():
            self.tts_buffer += text
            self._extract_ready_speech_chunks(force_flush=False)

    def _extract_ready_speech_chunks(self, force_flush: bool = False):
        separators = ".!?"
        while True:
            split_idx = -1
            for i, ch in enumerate(self.tts_buffer):
                if ch in separators and i >= TTS_CHUNK_MIN_CHARS:
                    prev_is_digit = i > 0 and self.tts_buffer[i - 1].isdigit()
                    next_is_digit = (i + 1) < len(self.tts_buffer) and self.tts_buffer[i + 1].isdigit()
                    if ch == "." and prev_is_digit and next_is_digit:
                        continue
                    split_idx = i + 1
                    break

            if split_idx == -1:
                if force_flush and self.tts_buffer.strip():
                    chunk = self.tts_buffer.strip()
                    self.tts_buffer = ""
                    self.pending_text_queue.append(chunk)
                break

            chunk = self.tts_buffer[:split_idx].strip()
            self.tts_buffer = self.tts_buffer[split_idx:].lstrip()
            if chunk:
                self.pending_text_queue.append(chunk)

        self._pump_tts_pipeline()

    def _pump_tts_pipeline(self):
        if not self.is_playing_audio and self.ready_audio_queue:
            next_file = self.ready_audio_queue.popleft()
            self.is_playing_audio = True
            self._play_tts_file(next_file)

        prefetch_busy = bool(self.prefetch_worker and self.prefetch_worker.isRunning())
        if not prefetch_busy and self.pending_text_queue and len(self.ready_audio_queue) < MAX_PREFETCH_AHEAD:
            next_chunk = self.pending_text_queue.popleft()
            self.prefetch_worker = TTSWorker(
                next_chunk,
                voice=self.tts_voice,
                rate=self.tts_rate,
                pitch=self.tts_pitch,
            )
            self.prefetch_worker.audio_ready.connect(self._on_prefetch_audio_ready)
            self.prefetch_worker.finished_offline.connect(self._on_prefetch_offline_done)
            self.prefetch_worker.error_occurred.connect(self._on_prefetch_error)
            self.prefetch_worker.start()
            return

        llm_running = bool(self.llm_worker and self.llm_worker.isRunning())
        if (
            not self.is_playing_audio
            and not self.ready_audio_queue
            and not self.pending_text_queue
            and not prefetch_busy
            and not llm_running
        ):
            self._set_hud_state("idle", "SISTEMA PRONTO")
            if self.loop_mode_chk.isChecked():
                QTimer.singleShot(450, self.toggle_listening)

    def _on_prefetch_audio_ready(self, file_path: str):
        self.ready_audio_queue.append(file_path)
        self._pump_tts_pipeline()

    def _on_prefetch_offline_done(self):
        self._pump_tts_pipeline()

    def _on_prefetch_error(self, err_msg: str):
        if err_msg:
            self._set_hud_state("idle", err_msg[:45])
        self._pump_tts_pipeline()

    def _on_generation_finished(self):
        reply_text = ""
        if self.active_ai_bubble:
            reply_text = self.active_ai_bubble.raw_text
            self.active_ai_bubble.finalize_markdown()
            if reply_text:
                self.messages.append({"role": "assistant", "content": reply_text})
        self.active_ai_bubble = None
        self._set_generating(False)

        if self.tts_enabled_chk.isChecked():
            self._extract_ready_speech_chunks(force_flush=True)
        else:
            self._set_hud_state("idle", "SISTEMA PRONTO")
            if self.loop_mode_chk.isChecked():
                QTimer.singleShot(400, self.toggle_listening)

    def _on_generation_error(self, err_msg: str):
        self._clear_tts_queues()
        self._set_generating(False)
        self._set_hud_state("error", "ERRORE SISTEMA")
        QMessageBox.critical(self, "Errore J.A.R.V.I.S.", err_msg)

    def _start_player_if_current(self):
        if self.current_audio_file and self.is_playing_audio:
            self.media_player.play()

    def _play_tts_file(self, file_path: str):
        self._cleanup_audio_file()
        self.current_audio_file = file_path
        self._set_hud_state("speaking", "J.A.R.V.I.S. STA PARLANDO")
        self.media_player.setSource(QUrl.fromLocalFile(file_path))
        QTimer.singleShot(120, self._start_player_if_current)

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.is_playing_audio = True
            self._set_hud_state("speaking", "J.A.R.V.I.S. STA PARLANDO")
        elif state == QMediaPlayer.PlaybackState.StoppedState:
            self._cleanup_audio_file()
            self.is_playing_audio = False
            self._pump_tts_pipeline()

    def _stop_audio_playback(self):
        if self.media_player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self.media_player.stop()
        self._cleanup_audio_file()

    def _cleanup_audio_file(self):
        if self.current_audio_file and os.path.exists(self.current_audio_file):
            try:
                os.remove(self.current_audio_file)
            except OSError:
                pass
        self.current_audio_file = None

    def stop_all_activity(self):
        self.loop_mode_chk.setChecked(False)
        self._clear_tts_queues()
        if self.stt_worker and self.stt_worker.isRunning():
            self.stt_worker.cancel()
        if self.llm_worker and self.llm_worker.isRunning():
            self.llm_worker.cancel()
            self._set_generating(False)
        self._stop_audio_playback()
        self._set_hud_state("idle", "SISTEMA IN STANDBY")

    def _set_generating(self, active: bool):
        self.input_box.setReadOnly(active)
        self.provider_combo.setEnabled(not active)
        self.model_combo.setEnabled(not active)
        self.action_btn.setProperty("generating", "true" if active else "false")
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)
        self.action_btn.setText("■" if active else "↑")
        if not active:
            self.input_box.setFocus()

    def clear_chat(self):
        self.stop_all_activity()
        self.messages.clear()
        self.active_ai_bubble = None

        for bubble in self.bubbles:
            self.chat_layout.removeWidget(bubble)
            bubble.deleteLater()
        self.bubbles.clear()

        self.chat_layout.insertStretch(0, 1)
        self.welcome_widget.show()
        self._set_hud_state("idle", "LOG AZZERATO (MEMORIA MANTENUTA)")

    def closeEvent(self, event):
        self.stop_all_activity()
        super().closeEvent(event)
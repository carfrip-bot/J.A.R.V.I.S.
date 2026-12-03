import math
from PySide6.QtCore import Qt, Signal, QTimer, QPointF, QRectF
from PySide6.QtGui import (
    QFont,
    QTextOption,
    QPainter,
    QColor,
    QPen,
    QBrush,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTextEdit,
    QLabel,
    QFrame,
    QSizePolicy,
)


class JarvisCoreWidget(QWidget):
    """Nucleo olografico animato stile J.A.R.V.I.S."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(210, 210)
        self.setMaximumSize(240, 240)

        self.state = "idle"
        self.audio_level = 0.0
        self.target_level = 0.0
        self.angle_outer = 0.0
        self.angle_mid = 0.0
        self.angle_inner = 0.0
        self.pulse_phase = 0.0

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._tick)
        self.anim_timer.start(25)

    def set_state(self, state: str):
        self.state = state
        if state == "idle":
            self.target_level = 0.0

    def set_audio_level(self, level: float):
        self.target_level = max(0.0, min(1.0, level))

    def _tick(self):
        self.pulse_phase += 0.08
        speed_mult = {
            "idle": 1.0,
            "listening": 2.2,
            "thinking": 4.5,
            "speaking": 3.0,
            "error": 0.5,
        }.get(self.state, 1.0)

        self.angle_outer = (self.angle_outer + 0.6 * speed_mult) % 360
        self.angle_mid = (self.angle_mid - 1.1 * speed_mult) % 360
        self.angle_inner = (self.angle_inner + 1.8 * speed_mult) % 360

        if self.state == "speaking":
            wave = (
                0.35
                + 0.35 * abs(math.sin(self.pulse_phase * 2.3))
                + 0.2 * abs(math.cos(self.pulse_phase * 3.7))
            )
            self.target_level = wave
        elif self.state == "thinking":
            self.target_level = 0.25 + 0.15 * math.sin(self.pulse_phase * 2.0)

        self.audio_level += (self.target_level - self.audio_level) * 0.25
        self.update()

    def _palette_for_state(self):
        if self.state == "listening":
            return QColor("#10b981"), QColor("#34d399")
        if self.state == "thinking":
            return QColor("#f59e0b"), QColor("#fbbf24")
        if self.state == "speaking":
            return QColor("#06b6d4"), QColor("#67e8f9")
        if self.state == "error":
            return QColor("#ef4444"), QColor("#f87171")
        return QColor("#0284c7"), QColor("#38bdf8")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        center = QPointF(cx, cy)
        base_r = min(w, h) * 0.38

        primary, secondary = self._palette_for_state()
        breath = math.sin(self.pulse_phase) * 2.5
        dynamic_r = base_r + breath + (self.audio_level * 14.0)

        glow = QRadialGradient(center, dynamic_r * 1.35)
        c_glow = QColor(primary)
        c_glow.setAlpha(int(65 + self.audio_level * 90))
        glow.setColorAt(0.0, c_glow)
        glow.setColorAt(0.65, QColor(primary.red(), primary.green(), primary.blue(), 22))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(glow))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(center, dynamic_r * 1.35, dynamic_r * 1.35)

        painter.save()
        painter.translate(center)
        painter.rotate(self.angle_outer)
        pen_outer = QPen(primary, 2.2)
        pen_outer.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_outer)
        r_out = dynamic_r + 12
        rect_out = QRectF(-r_out, -r_out, r_out * 2, r_out * 2)
        for i in range(6):
            painter.drawArc(rect_out, i * 60 * 16, 36 * 16)
        painter.restore()

        num_bars = 36
        painter.save()
        painter.translate(center)
        for i in range(num_bars):
            ang = (360.0 / num_bars) * i + self.angle_mid * 0.3
            rad = math.radians(ang)
            wave_mod = abs(math.sin(rad * 3 + self.pulse_phase * 1.6))
            bar_len = 4.0 + (self.audio_level * 18.0 * wave_mod)

            r1 = dynamic_r - 2
            r2 = r1 + bar_len
            p1 = QPointF(math.cos(rad) * r1, math.sin(rad) * r1)
            p2 = QPointF(math.cos(rad) * r2, math.sin(rad) * r2)

            bar_color = QColor(secondary)
            bar_color.setAlpha(int(120 + self.audio_level * 135))
            painter.setPen(QPen(bar_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(p1, p2)
        painter.restore()

        painter.save()
        painter.translate(center)
        painter.rotate(self.angle_mid)
        pen_mid = QPen(secondary, 3.0)
        painter.setPen(pen_mid)
        r_mid = dynamic_r * 0.76
        rect_mid = QRectF(-r_mid, -r_mid, r_mid * 2, r_mid * 2)
        for i in range(3):
            painter.drawArc(rect_mid, i * 120 * 16, 75 * 16)
        painter.restore()

        core_r = dynamic_r * 0.46
        core_grad = QRadialGradient(center, core_r)
        core_grad.setColorAt(0.0, QColor(255, 255, 255, 230))
        core_grad.setColorAt(0.45, secondary)
        core_grad.setColorAt(1.0, QColor(primary.red(), primary.green(), primary.blue(), 40))
        painter.setBrush(QBrush(core_grad))
        painter.setPen(QPen(secondary, 1.5))
        painter.drawEllipse(center, core_r, core_r)

        state_labels = {
            "idle": "ONLINE",
            "listening": "ASCOLTO",
            "thinking": "ANALISI",
            "speaking": "VOCE",
            "error": "ALERT",
        }
        painter.setPen(QColor("#e0f2fe"))
        painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        text_rect = QRectF(cx - 50, cy + dynamic_r + 18, 100, 18)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, state_labels.get(self.state, "ONLINE"))


class ChatInput(QTextEdit):
    send_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(False)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(44)
        self.textChanged.connect(self._adjust_height)

    def _adjust_height(self):
        doc_height = int(self.document().size().height())
        new_height = max(44, min(doc_height + 14, 130))
        if self.height() != new_height:
            self.setFixedHeight(new_height)

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ):
            event.accept()
            self.send_requested.emit()
        else:
            super().keyPressEvent(event)


class MessageBubble(QFrame):
    def __init__(self, role: str, text: str = "", sender_name: str = "J.A.R.V.I.S.", parent=None):
        super().__init__(parent)
        self.role = role
        self.raw_text = text

        outer_layout = QHBoxLayout(self)
        outer_layout.setContentsMargins(0, 4, 0, 4)
        outer_layout.setSpacing(10)

        self.bubble = QFrame()
        self.bubble.setObjectName("userBubble" if role == "user" else "aiBubble")
        self.bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)

        bubble_layout = QVBoxLayout(self.bubble)
        bubble_layout.setContentsMargins(14, 10, 14, 10)
        bubble_layout.setSpacing(4)

        if role == "assistant":
            header_layout = QHBoxLayout()
            header_layout.setSpacing(8)
            header_layout.setContentsMargins(0, 0, 0, 0)

            avatar = QLabel("◈")
            avatar.setObjectName("aiAvatar")
            avatar.setFixedSize(20, 20)
            avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)

            sender_lbl = QLabel(sender_name)
            sender_lbl.setObjectName("aiSenderLabel")
            sender_lbl.setFont(QFont("Consolas", 9, QFont.Weight.Bold))

            header_layout.addWidget(avatar)
            header_layout.addWidget(sender_lbl)
            header_layout.addStretch()
            bubble_layout.addLayout(header_layout)

        self.content_label = QLabel(text)
        self.content_label.setObjectName("userText" if role == "user" else "aiText")
        self.content_label.setFont(QFont("Segoe UI", 10))
        self.content_label.setWordWrap(True)
        self.content_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.content_label.setOpenExternalLinks(True)
        self.content_label.setTextFormat(Qt.TextFormat.PlainText)

        bubble_layout.addWidget(self.content_label)

        if role == "user":
            outer_layout.addStretch(1)
            outer_layout.addWidget(self.bubble, stretch=0)
        else:
            outer_layout.addWidget(self.bubble, stretch=0)
            outer_layout.addStretch(1)

    def set_max_bubble_width(self, container_width: int):
        max_w = max(280, int(container_width * 0.78))
        self.bubble.setMaximumWidth(max_w)
        self.content_label.setMaximumWidth(max_w - 30)

    def append_token(self, token: str):
        self.raw_text += token
        self.content_label.setText(self.raw_text)

    def finalize_markdown(self):
        self.content_label.setTextFormat(Qt.TextFormat.MarkdownText)
        self.content_label.setText(self.raw_text)
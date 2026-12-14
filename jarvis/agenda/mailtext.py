"""Testo di una mail ridotto all'essenziale: senza formattazione e senza le risposte citate."""

import email
import html
import re
from email.policy import default as email_policy

MAX_BODY = 1500
# Da qui in poi comincia il messaggio a cui si risponde, che non interessa.
_QUOTE_START = re.compile(
    r"^\s*(-{3,}\s*(messaggio originale|original message|messaggio inoltrato)|"
    r"il\s.{5,80}\bha scritto:|on\s.{5,80}\bwrote:|da:\s.+\n\s*(inviato|data):|from:\s.+\n\s*sent:)",
    re.I | re.M,
)


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", text)
    text = re.sub(r"(?is)<blockquote\b.*?</blockquote>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", text)
    return html.unescape(re.sub(r"<[^>]*>", " ", text))


def tidy(text: str) -> str:
    text = text.replace("\r", "")
    if quoted := _QUOTE_START.search(text):
        text = text[: quoted.start()]
    lines = (" ".join(line.split()) for line in text.split("\n") if not line.lstrip().startswith(">"))
    text = " ".join(line for line in lines if line)
    text = re.sub(r"https?://\S+", "(link)", text).replace("<<<", "«").replace(">>>", "»")
    return text if len(text) <= MAX_BODY else text[:MAX_BODY].rstrip() + "…"


def message_text(raw: bytes) -> str:
    """Il corpo leggibile di un messaggio RFC 822, anche se troncato; gli allegati si ignorano."""
    message = email.message_from_bytes(raw, policy=email_policy)
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError, KeyError):  # codifica sconosciuta o dichiarata male
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_subtype() == "html":
        text = strip_html(text)
    return tidy(text)

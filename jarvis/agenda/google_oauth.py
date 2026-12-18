"""OAuth desktop per collegare Gmail e Google Calendar dell'utente."""

from .sources import GOOGLE_SCOPES

GOOGLE_CONSENT_TIMEOUT_S = 300  # senza limite il thread restava in attesa per sempre se la scheda veniva chiusa


def google_desktop_authorize(client_id: str, client_secret: str) -> str:
    """Apre il consenso Google nel browser e restituisce il refresh token."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise RuntimeError("Manca google-auth-oauthlib: aggiorna le dipendenze di JARVIS.") from exc

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }
    flow = InstalledAppFlow.from_client_config(client_config, scopes=GOOGLE_SCOPES)
    try:
        credentials = flow.run_local_server(
            host="127.0.0.1", port=0, open_browser=True, timeout_seconds=GOOGLE_CONSENT_TIMEOUT_S,
            authorization_prompt_message="", success_message="JARVIS è collegato a Google: puoi chiudere questa scheda.",
            access_type="offline", prompt="consent",
        )
    except Exception as exc:  # scaduto o annullato: la libreria in quel caso solleva errori poco chiari
        raise RuntimeError("Collegamento Google non completato: tempo scaduto o consenso annullato. Riprova con «Ricollega».") from exc
    return credentials.refresh_token or ""

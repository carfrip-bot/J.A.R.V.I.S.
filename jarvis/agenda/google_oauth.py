"""OAuth desktop per collegare al proprio account Google Calendar personale."""

from .sources import GOOGLE_SCOPES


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
    credentials = flow.run_local_server(
        host="127.0.0.1", port=0, open_browser=True,
        access_type="offline", prompt="consent",
    )
    return credentials.refresh_token or ""

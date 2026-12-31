import os

import pytest

# Before anything imports steps.rutas: tests never touch the real outputs/ folder.
os.environ["MODO_NUBE"] = ""
for v in ("GEMINI_API_KEY", "TAVILY_API_KEY", "FACTCHECK_API_KEY", "ANTHROPIC_API_KEY", "VERCEL"):
    os.environ[v] = ""


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    """No test may reach the internet: each one says what the outside answers."""
    import steps.http_json as h

    def cerrada(req, *a, **k):
        raise AssertionError(f"llamada real a la red: {getattr(req, 'full_url', req)}")

    monkeypatch.setattr(h.urllib.request, "urlopen", cerrada)
    monkeypatch.setattr("time.sleep", lambda s: None)
    # Pages of official sources are opened with their own opener, not with urlopen.
    monkeypatch.setattr(h.urllib.request.OpenerDirector, "open", cerrada)
    import steps.paginas

    steps.paginas._leidas.clear()

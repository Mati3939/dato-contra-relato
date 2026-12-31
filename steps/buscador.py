"""Evidence found on the web, with free services.

  - Tavily: web search that can be restricted to the domains in sources.json
    and returns the text of each page (1.000 free searches a month, no card).
  - Google Fact Check Tools: claims already checked by professional fact-checkers.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from .evidencia import es_oficial, pasajes, url_segura
from .http_json import HttpError, request_json

_TAVILY = "https://api.tavily.com/search"
_FACTCHECK = "https://factchecktools.googleapis.com/v1alpha1/claims:search"

# Never evidence on their own: anyone can write there, or they only repeat others.
_EXCLUIDOS = [
    "wikipedia.org", "reddit.com", "quora.com", "x.com", "twitter.com", "facebook.com", "instagram.com",
    "tiktok.com", "youtube.com", "blogspot.com", "wordpress.com", "medium.com", "substack.com",
]


class BuscadorError(Exception):
    pass


def buscar(key: str, consulta: str, afirmacion: str, dominios: list[str], abierta: bool = False, maximo: int = 5) -> list[dict]:
    """Search once and keep, for each page, the literal passages closest to the claim."""
    cuerpo: dict = {
        "query": consulta[:380],
        "search_depth": "basic",
        "max_results": maximo,
        "include_raw_content": True,
    }
    if abierta:
        cuerpo["exclude_domains"] = _EXCLUIDOS
    else:
        cuerpo["include_domains"] = dominios
    try:
        r = request_json(_TAVILY, payload=cuerpo, headers={"Authorization": f"Bearer {key}"}, timeout=40)
    except HttpError as e:
        if e.status in (401, 403):
            raise BuscadorError("Tavily no aceptó la clave. Revisa que esté completa.") from e
        if e.status in (429, 432, 433):
            raise BuscadorError("Se acabaron las búsquedas gratis de Tavily por ahora.") from e
        raise BuscadorError("El buscador no está respondiendo.") from e
    except (OSError, ValueError) as e:
        raise BuscadorError("El buscador no está respondiendo.") from e

    hoy = date.today().isoformat()
    evidencia = []
    for res in r.get("results") or []:
        url = url_segura(res.get("url"))
        if not url or (not abierta and not es_oficial(url, dominios)):
            continue
        pagina = res.get("raw_content") or ""
        citas = pasajes(pagina, f"{afirmacion} {consulta}", n=1)
        literal = bool(citas)
        if not citas and res.get("content"):
            citas = [res["content"][:420]]
        for cita in citas:
            evidencia.append(
                {
                    "title": (res.get("title") or url)[:200],
                    "url": url,
                    "retrieved_date": hoy,
                    "excerpt": cita,
                    "data_point": "",
                    "source_tier": "official_allowlist" if es_oficial(url, dominios) else "open_web",
                    "tipo": "pagina",
                    "literal": literal,
                }
            )
    return evidencia


def verificaciones_previas(key: str, afirmacion: str, maximo: int = 2) -> list[dict]:
    """Published fact-checks in Spanish about something similar. Optional: any failure returns nothing."""
    if not key:
        return []
    q = urlencode({"query": afirmacion[:300], "languageCode": "es", "pageSize": maximo})
    try:
        r = request_json(f"{_FACTCHECK}?{q}", headers={"x-goog-api-key": key}, timeout=15)
    except (HttpError, OSError, ValueError):
        return []
    hoy = date.today().isoformat()
    salida = []
    for c in (r.get("claims") or [])[:maximo]:
        rev = (c.get("claimReview") or [{}])[0]
        url = url_segura(rev.get("url"))
        if not url or not rev.get("textualRating"):
            continue
        medio = (rev.get("publisher") or {}).get("name") or "Verificador"
        salida.append(
            {
                "title": rev.get("title") or f"Verificación de {medio}",
                "url": url,
                "retrieved_date": hoy,
                "excerpt": f"{medio} revisó «{c.get('text', '')}» y lo calificó como: {rev['textualRating']}.",
                "data_point": "",
                "source_tier": "fact_check",
                "tipo": "verificacion",
                "literal": False,
            }
        )
    return salida

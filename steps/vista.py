"""What a reader sees of each claim. Shared by the web pages, the live updates and the report file."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape

from .downloader import youtube_id
from .evidencia import dominio, url_segura
from .rutas import BASE_DIR, MODO_NUBE

TEMPLATES_DIR = BASE_DIR / "web" / "templates"
CSS_PATH = BASE_DIR / "web" / "static" / "styles.css"

VEREDICTOS = {  # stored value -> (css name, label, singular and plural for the summary)
    "Exacto": ("exacto", "Exacto", "exacta", "exactas"),
    "Parcialmente exacto": ("parcial", "Parcialmente exacto", "parcialmente exacta", "parcialmente exactas"),
    "Inexacto": ("inexacto", "Inexacto", "inexacta", "inexactas"),
    "Ridiculo": ("ridiculo", "Ridículo", "ridícula", "ridículas"),
}
_PROBABILIDADES = {
    "exacto": "Exacto",
    "parcial": "Parcialmente exacto",
    "inexacto": "Inexacto",
    "ridiculo": "Ridículo",
    "sin_evidencia": "Falta evidencia",
}
_TIPOS_FUENTE = {
    "official_allowlist": ("oficial", "Fuente oficial"),
    "fact_check": ("verificador", "Verificador"),
    "open_web": ("web", "Otra fuente"),
}
_MESES = (
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
)


def minuto(s) -> str:
    try:
        total = int(s)
    except (TypeError, ValueError):
        return ""
    h, resto = divmod(total, 3600)
    m, seg = divmod(resto, 60)
    return f"{h}:{m:02d}:{seg:02d}" if h else f"{m}:{seg:02d}"


def fecha(crudo) -> str:
    try:
        d = datetime.strptime(str(crudo).replace("-", ""), "%Y%m%d")
    except ValueError:
        return ""
    return f"{d.day} de {_MESES[d.month - 1]} de {d.year}"


def link_al_minuto(url: str, t) -> str:
    """YouTube links open at the second of the claim. Other platforms do not support it."""
    vid = youtube_id(url or "")
    if vid:
        return f"https://www.youtube.com/watch?v={vid}" + (f"&t={int(t)}s" if t else "")
    return url_segura(url)


def _con_citas(texto: str, fuentes: list[dict]) -> Markup:
    """Escape the text and turn each [2] into a link to that source."""

    def enlace(m: re.Match) -> str:
        n = int(m.group(1))
        if not 1 <= n <= len(fuentes) or not fuentes[n - 1]["url"]:
            return ""
        return f'<a class="cita" href="{escape(fuentes[n - 1]["url"])}" target="_blank" rel="noopener" aria-label="Fuente {n}">{n}</a>'

    limpio = str(escape(texto or ""))
    return Markup(re.sub(r"\s*\[(\d{1,2})\]", enlace, limpio))


def ver_fuente(s: dict) -> dict:
    clase, etiqueta = _TIPOS_FUENTE.get(s.get("source_tier") or "", ("web", "Fuente"))
    return {
        "titulo": s.get("title") or dominio(s.get("url")),
        "url": url_segura(s.get("url")),
        "sitio": dominio(s.get("url")),
        "texto": s.get("excerpt") or "",
        "textual": bool(s.get("literal")) and s.get("tipo") == "pagina",
        "serie": s.get("tipo") == "serie",
        "consultado": s.get("retrieved_date") or "",
        "clase": clase,
        "etiqueta": etiqueta,
    }


def ver_afirmacion(v: dict, video_url: str = "", clave: str = "") -> dict:
    """`v` is a verdict or a skipped claim, as the pipelines emit them."""
    detalles = v.get("details") or {}
    fuentes = [ver_fuente(s) for s in (v.get("sources") or []) if isinstance(s, dict)]
    clase, etiqueta, *_ = VEREDICTOS.get(v.get("verdict") or "", ("saltado", "Sin verificar"))
    prob = detalles.get("probabilidades") or {}
    barras = [
        {"nombre": _PROBABILIDADES[k], "clase": k, "pct": round(p * 100)}
        for k, p in sorted(prob.items(), key=lambda x: -x[1])
        if k in _PROBABILIDADES and p >= 0.03
    ]
    return {
        "id": v.get("id") or "",
        "clave": clave,
        "frase": v.get("claim") or "",
        "quien": v.get("speaker"),
        "t": v.get("t_start"),
        "minuto": minuto(v.get("t_start")),
        "link": link_al_minuto(video_url, v.get("t_start")),
        "clase": clase,
        "etiqueta": etiqueta,
        "dato": detalles.get("dato") or "",
        "explicacion": _con_citas(v.get("correction") or "", fuentes),
        "fuentes": fuentes,
        "barras": barras,
        "motivo": v.get("reason") or "",
        "busqueda": v.get("search_summary") or "",
    }


def resumen(veredictos: list[dict], saltados: int) -> dict:
    """Counts per verdict, for the sentence and the bar at the top."""
    cuenta = Counter(v["clase"] for v in veredictos)
    partes = [
        {"clase": clase, "n": cuenta[clase], "nombre": uno if cuenta[clase] == 1 else varios}
        for clase, _, uno, varios in VEREDICTOS.values()
        if cuenta[clase]
    ]
    if saltados:
        partes.append({"clase": "saltado", "n": saltados, "nombre": "sin verificar"})
    return {"total": sum(p["n"] for p in partes), "partes": partes}


@lru_cache(maxsize=1)
def entorno() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True, trim_blocks=True, lstrip_blocks=True)
    env.filters.update(minuto=minuto, fecha=fecha)
    env.globals.update(nube=MODO_NUBE)
    return env


def tarjeta(v: dict, video_url: str = "", clave: str = "", con_reproductor: bool = False) -> str:
    """HTML of one claim, for live updates."""
    a = ver_afirmacion(v, video_url, clave)
    plantilla = "partials/afirmacion.html" if a["clase"] != "saltado" else "partials/saltada.html"
    return entorno().get_template(plantilla).render(a=a, con_reproductor=con_reproductor)


def css() -> str:
    return Path(CSS_PATH).read_text(encoding="utf-8")

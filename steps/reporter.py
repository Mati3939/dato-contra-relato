"""Standalone HTML report: one file, no JavaScript, nothing loaded from other sites."""
from __future__ import annotations

from pathlib import Path

from .vista import css, entorno, resumen, ver_afirmacion


def render_report_html(verdicts_payload: dict, sources: list[dict] | None = None) -> str:
    video = verdicts_payload.get("video") or {}
    url = video.get("webpage_url") or ""
    veredictos = [ver_afirmacion(v, url) for v in verdicts_payload.get("verdicts") or []]
    saltadas = [ver_afirmacion(s, url) for s in verdicts_payload.get("skipped_claims") or []]
    return entorno().get_template("informe.html").render(
        video=video,
        url=url,
        veredictos=veredictos,
        saltadas=saltadas,
        resumen=resumen(veredictos, len(saltadas)),
        css=css(),
    )


def write_report(verdicts_payload: dict, output_path: str | Path, sources: list[dict] | None = None) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_report_html(verdicts_payload, sources=sources), encoding="utf-8")
    return output_path

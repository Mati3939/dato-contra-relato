"""Free pipeline: Gemini watches the video, free sources provide the evidence.

Same events as pipeline.py, in four steps:
  1. download            title and channel (only TikTok, Instagram and the like are downloaded)
  2. extract_claims      Gemini watches the video and lists the verifiable claims
  3. research_and_judge  per claim, in parallel: official series, web search, verdict
  4. report              standalone HTML
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import AsyncIterator

from steps.claves import Claves
from steps.contraste import contrastar
from steps.downloader import download_video, get_video_metadata, metadata_youtube, youtube_id
from steps.entender import extraer_de_video
from steps.gemini_client import GeminiError, subir_archivo
from steps.reporter import render_report_html
from steps.rutas import MODO_NUBE, OUTPUTS_DIR, SOURCES_PATH, load_sources

TOTAL = 4


def _event(type_: str, **data) -> dict:
    return {"type": type_, **data}


def _paso(tipo: str, n: int, nombre: str, **data) -> dict:
    return _event(tipo, step=n, total=TOTAL, name=nombre, **data)


def _metadata(url: str) -> dict:
    vid = youtube_id(url)
    if vid is None:
        return get_video_metadata(url)
    basica = metadata_youtube(vid)
    if MODO_NUBE:  # YouTube blocks yt-dlp from data centers
        return basica
    try:  # adds the publication date, which matters for "this year" claims
        return get_video_metadata(basica["webpage_url"])
    except Exception:
        return basica


def saltado(resultado: dict) -> dict:
    """claim_skipped payload."""
    claim = resultado["claim"]
    return {
        **{k: claim.get(k) for k in ("id", "claim", "speaker", "claim_type", "t_start", "t_end")},
        "segment_ids": [],
        "reason": resultado["research"]["search_summary"],
        "search_summary": "",
        "sources": resultado["research"]["evidence"],
    }


def _guardar(carpeta: str, nombre: str, contenido) -> Path:
    destino = OUTPUTS_DIR / carpeta
    destino.mkdir(parents=True, exist_ok=True)
    if isinstance(contenido, str):
        ruta = destino / f"{nombre}.html"
        ruta.write_text(contenido, encoding="utf-8")
    else:
        ruta = destino / f"{nombre}.json"
        ruta.write_text(json.dumps(contenido, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta


async def stream_gemini(
    url: str,
    *,
    claves: Claves,
    sources_path: Path = SOURCES_PATH,
    web_abierta: bool = True,
    concurrencia: int = 4,
    desde: float | None = None,
    hasta: float | None = None,
) -> AsyncIterator[dict]:
    hoy = date.today().isoformat()
    if not claves.gemini:
        yield _event("error", step=1, error="Falta la clave de Gemini.")
        return

    # 1. What video is it
    yield _paso("step_started", 1, "download", url=url)
    try:
        metadata = await asyncio.to_thread(_metadata, url)
    except ValueError as e:
        yield _event("error", step=1, error=str(e))
        return
    except Exception as e:
        yield _event("error", step=1, error=f"No se pudo abrir el video. Revisa que el link sea público. ({type(e).__name__})")
        return
    # The id ends up in file names and addresses, and each platform writes it its own way.
    if not re.fullmatch(r"[\w-]{1,64}", str(metadata.get("id") or "")):
        metadata["id"] = hashlib.sha256(url.encode()).hexdigest()[:12]
    yield _event("metadata_ready", metadata=metadata)

    temporal: Path | None = None
    try:
        mime = None
        vid = youtube_id(metadata.get("webpage_url") or url)
        if vid:
            uri = f"https://www.youtube.com/watch?v={vid}"
        else:
            temporal, mime = await asyncio.to_thread(download_video, url, OUTPUTS_DIR / "video")
            uri = await asyncio.to_thread(subir_archivo, claves.gemini, temporal, mime)
    except GeminiError as e:
        yield _event("error", step=1, error=str(e))
        return
    except Exception as e:
        yield _event("error", step=1, error=f"No se pudo descargar el video de esta plataforma. ({type(e).__name__})")
        return
    finally:
        if temporal:
            temporal.unlink(missing_ok=True)
    yield _paso("step_completed", 1, "download", audio_path=None)

    # 2. What it claims
    yield _paso("step_started", 2, "extract_claims")
    try:
        claims = await asyncio.to_thread(
            extraer_de_video, claves.gemini, uri, metadata, hoy, mime=mime, desde=desde, hasta=hasta
        )
    except GeminiError as e:
        yield _event("error", step=2, error=str(e))
        return
    yield _paso("step_completed", 2, "extract_claims", claims=claims)

    # 3. What the sources say
    fuentes = load_sources(sources_path)
    dominios = [s["domain"] for s in fuentes]
    if claims and not claves.tavily:
        yield _event("warn", message="Sin clave de Tavily: solo se contrastan cifras del Banco Mundial.")
    yield _paso(
        "step_started", 3, "research_and_judge", n_claims=len(claims), n_sources=len(fuentes), fallback_enabled=web_abierta
    )
    semaforo = asyncio.Semaphore(max(1, concurrencia))

    async def _uno(claim: dict) -> dict:
        async with semaforo:
            return await asyncio.to_thread(contrastar, claves, claim, dominios, hoy, web_abierta)

    veredictos, saltados, investigacion = [], [], []
    tareas = [asyncio.create_task(_uno(c)) for c in claims]
    try:
        for tarea in asyncio.as_completed(tareas):
            try:
                r = await tarea
            except Exception as e:
                yield _event("warn", message=f"claim fallo: {type(e).__name__}: {e}")
                continue
            investigacion.append(r["research"])
            if r["skipped"]:
                saltados.append(saltado(r))
                yield _event("claim_skipped", **saltados[-1])
            else:
                veredictos.append(r["verdict"])
                yield _event("claim_verdict_ready", verdict=r["verdict"], research_evidence=r["research"]["evidence"])
    finally:
        for t in tareas:
            t.cancel()
    por_minuto = lambda v: (v.get("t_start") is None, v.get("t_start") or 0)  # noqa: E731
    veredictos.sort(key=por_minuto)
    saltados.sort(key=por_minuto)
    extendidos = sum(1 for v in veredictos if v.get("fallback_used"))
    yield _paso(
        "step_completed", 3, "research_and_judge", verdicts=len(veredictos), skipped=len(saltados), used_fallback=extendidos
    )

    # 4. Report
    yield _paso("step_started", 4, "report")
    payload = {"video": metadata, "verdicts": veredictos, "skipped_claims": saltados}
    informe = render_report_html(payload, sources=fuentes)
    final: dict = {"report_html": informe}
    if not MODO_NUBE:
        nombre = metadata["id"]
        _guardar("claims", nombre, {"video": metadata, "claims": claims})
        _guardar("research", nombre, {"video": metadata, "sources_used": fuentes, "research": investigacion})
        final = {
            "verdicts_path": str(_guardar("verdicts", nombre, payload)),
            "report_path": str(_guardar("reports", nombre, informe)),
        }
    yield _paso("step_completed", 4, "report", report_path=final.get("report_path"))
    yield _event(
        "completed",
        video_id=metadata["id"],
        verdicts_count=len(veredictos),
        skipped_count=len(saltados),
        fallback_count=extendidos,
        **final,
    )

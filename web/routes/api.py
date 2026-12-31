"""JSON API: trigger analysis, submit votes, query job status."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session

from pipeline import hay_claude
from steps.claves import Claves
from steps.entender import a_segundos
from steps.evidencia import direccion_publica, url_segura
from steps.informe_claude import EnlaceError, desempacar, revisar
from steps.reporter import contexto_informe, render_report_html
from steps.rutas import load_sources
from steps.vista import entorno
from web.db import Claim, Vote, get_session
from web.jobs import REGISTRY, Job, run_job
from web.routes.pages import _ensure_user_id


router = APIRouter()


_VALID_VOTE_TYPES = {"acuerdo", "desacuerdo", "no-se"}
_VALID_USER_VERDICTS = {"Exacto", "Parcialmente exacto", "Inexacto", "Ridiculo"}


def _segundos(texto: str | None) -> float | None:
    """'2:30' or '150' -> 150. Empty -> None."""
    texto = (texto or "").strip()
    if not texto:
        return None
    s = float(texto) if texto.isdigit() else a_segundos(texto)
    if s is None:
        raise HTTPException(status_code=400, detail="Escribe el tramo como minuto y segundo, por ejemplo 2:30.")
    return s


async def _lineas(job: Job, desde: int = 0):
    """One JSON per line, so the browser can read the answer while it arrives."""
    async for ev in job.seguir(desde):
        yield json.dumps(ev, ensure_ascii=False) + "\n"


def transmitir(job: Job, desde: int = 0) -> StreamingResponse:
    return StreamingResponse(
        _lineas(job, desde),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/analyze")
async def analyze(
    request: Request,
    url: str = Form(...),
    language: str | None = Form("es"),
    desde: str | None = Form(None),
    hasta: str | None = Form(None),
):
    """Start an analysis and stream its events in the same answer."""
    url = url.strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or not direccion_publica(p.hostname):
        raise HTTPException(status_code=400, detail="Eso no parece el link de un video.")
    ini, fin = _segundos(desde), _segundos(hasta)
    if ini is not None and fin is not None and fin <= ini:
        raise HTTPException(status_code=400, detail="El final del tramo tiene que ir después del inicio.")
    propias = Claves(
        gemini=request.headers.get("x-clave-gemini", "").strip(),
        tavily=request.headers.get("x-clave-tavily", "").strip(),
    )
    claves = propias.completar_con(Claves.desde_entorno())
    if not claves.gemini and not hay_claude():
        raise HTTPException(status_code=400, detail="Falta la clave de Gemini. Ponla en «Tus claves».")

    job = REGISTRY.create(url)
    await job.emit({"type": "job", "job_id": job.id})
    job.task = asyncio.create_task(run_job(job, language=language or None, claves=claves, desde=ini, hasta=fin))
    return transmitir(job)


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, desde: int = 0):
    """The same stream from event number `desde`, to continue after a lost connection."""
    job = REGISTRY.get(job_id)
    if not job:
        raise HTTPException(status_code=404)
    return transmitir(job, desde)


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = REGISTRY.get(job_id)
    if not job:
        raise HTTPException(status_code=404)
    return {"id": job.id, "status": job.status, "video_id": job.video_id, "error": job.error, "events": len(job.events)}


@router.post("/informe")
def abrir_informe(datos: str = Body(embed=True, max_length=60_000)):
    """Draw a report made with Claude. Its quotes are looked up again: a link proves nothing by itself."""
    try:
        informe = desempacar(datos)
    except EnlaceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    afirmaciones, _ = revisar(informe, [s["domain"] for s in load_sources()])
    contenido = {
        "video": {"title": informe.titulo, "webpage_url": url_segura(informe.origen), "channel": "Hecho con Claude", "ver": "Ver el original"},
        "verdicts": [a for a in afirmaciones if "verdict" in a],
        "skipped_claims": [a for a in afirmaciones if "verdict" not in a],
    }
    return {
        "titulo": informe.titulo,
        "cuerpo": entorno().get_template("partials/cuerpo_informe.html").render(**contexto_informe(contenido)),
        "informe": render_report_html(contenido),
    }


@router.post("/vote/{claim_id}", response_class=HTMLResponse)
async def vote(
    claim_id: str,
    request: Request,
    vote_type: str = Form(...),
    user_verdict: str | None = Form(None),
    reasoning: str | None = Form(None),
    session: Session = Depends(get_session),
):
    uid = _ensure_user_id(request)
    if vote_type not in _VALID_VOTE_TYPES:
        raise HTTPException(status_code=400, detail="vote_type invalido")
    if user_verdict and user_verdict not in _VALID_USER_VERDICTS:
        raise HTTPException(status_code=400, detail="user_verdict invalido")

    claim = session.get(Claim, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="claim no existe")

    existing = (
        session.query(Vote)
        .filter(Vote.claim_id == claim_id, Vote.user_id == uid)
        .one_or_none()
    )
    if existing:
        existing.vote_type = vote_type
        existing.user_verdict = user_verdict if vote_type == "desacuerdo" else None
        existing.reasoning = reasoning if vote_type == "desacuerdo" else None
    else:
        session.add(
            Vote(
                claim_id=claim_id,
                user_id=uid,
                vote_type=vote_type,
                user_verdict=user_verdict if vote_type == "desacuerdo" else None,
                reasoning=reasoning if vote_type == "desacuerdo" else None,
            )
        )
    session.commit()
    session.refresh(claim)

    tally = Counter(v.vote_type for v in claim.votes)
    user_vote = next((v for v in claim.votes if v.user_id == uid), None)

    templates = request.app.state.templates
    return templates.TemplateResponse(
        request,
        "partials/vote_tally.html",
        {
            "claim_id": claim.id,
            "tally": tally,
            "user_vote": user_vote,
        },
    )

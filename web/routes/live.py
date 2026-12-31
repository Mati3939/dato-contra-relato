"""Routes for the live-stream fact-check feature.

Page routes:   GET  /live, GET /live/{live_id}
API routes:    POST /api/live/start, POST /api/live/stop/{live_id}, POST /api/live/sync/{live_id},
               GET /api/live/{live_id}/events
"""
from __future__ import annotations

import asyncio
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from steps.downloader import youtube_id
from steps.evidencia import direccion_publica
from web.db import LiveSession, Video, get_session
from web.live_jobs import LIVE_REGISTRY, run_live_job
from web.routes.api import transmitir
from web.routes.pages import _ensure_user_id, contexto_video

router = APIRouter()
api_router = APIRouter()

ESTADOS = {"starting": "Empezando", "running": "En curso", "stopped": "Terminada", "failed": "Falló"}


@router.get("/live", response_class=HTMLResponse)
def live_index(request: Request, session: Session = Depends(get_session)):
    sessions = session.query(LiveSession).order_by(desc(LiveSession.started_at)).limit(20).all()
    return request.app.state.templates.TemplateResponse(
        request, "live.html", {"sessions": sessions, "estados": ESTADOS}
    )


@router.get("/live/{live_id}", response_class=HTMLResponse)
def live_session_detail(live_id: str, request: Request, session: Session = Depends(get_session)):
    uid = _ensure_user_id(request)
    live = session.get(LiveSession, live_id)
    if not live:
        return RedirectResponse("/live", status_code=302)

    job = LIVE_REGISTRY.get(live_id)
    en_curso = job is not None and job.status in ("pending", "running")
    contexto = {"veredictos": [], "saltadas": []}
    video = session.get(Video, live.video_id) if live.video_id else None
    if video and not en_curso:  # while it runs, the event stream replays everything
        contexto = contexto_video(video, uid)
        for lista in ("veredictos", "saltadas"):  # a video can have several live sessions
            contexto[lista] = [a for a in contexto[lista] if a["id"].endswith(f"_{live_id[:6]}")]
    return request.app.state.templates.TemplateResponse(
        request,
        "live_session.html",
        {
            **contexto,
            "live": live,
            "url": live.url,
            "estado": ESTADOS.get(live.status, live.status),
            "en_curso": en_curso,
            "youtube": youtube_id(live.url),
            "inicio": int(job.start_offset_seconds) if job else 0,
        },
    )


@api_router.get("/live/{live_id}/events")
async def live_events(live_id: str, desde: int = 0):
    job = LIVE_REGISTRY.get(live_id)
    if not job:
        raise HTTPException(status_code=404)
    return transmitir(job, desde)


@api_router.post("/live/start")
async def live_start(url: str = Form(...)):
    url = url.strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or not direccion_publica(p.hostname):
        raise HTTPException(status_code=400, detail="Eso no parece el link de una transmisión.")
    job = LIVE_REGISTRY.create(url)
    job.task = asyncio.create_task(run_live_job(job))
    return {"live_id": job.id}


@api_router.post("/live/stop/{live_id}")
async def live_stop(live_id: str):
    job = LIVE_REGISTRY.get(live_id)
    if not job:
        raise HTTPException(status_code=404)
    if job.task and not job.task.done():
        job.task.cancel()
    return {"status": "stopping"}


@api_router.post("/live/sync/{live_id}")
async def live_sync(live_id: str, seconds: float = Form(...)):
    """Cancel the current live job and restart it from `seconds` into the source."""
    old_job = LIVE_REGISTRY.get(live_id)
    if not old_job:
        raise HTTPException(status_code=404)
    if old_job.task is not None and not old_job.task.done():
        old_job.task.cancel()  # the finally block in stream_chunks kills ffmpeg
    new_job = LIVE_REGISTRY.create(old_job.url, start_offset_seconds=max(0.0, float(seconds)))
    new_job.task = asyncio.create_task(run_live_job(new_job))
    return {"live_id": new_job.id}

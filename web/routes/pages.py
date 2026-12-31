"""HTML pages: home (form + history), one analysis, and the example."""
from __future__ import annotations

import json
import os
import secrets
from collections import Counter

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from pipeline import hay_claude
from steps.claves import Claves
from steps.downloader import youtube_id
from steps.rutas import BASE_DIR, MODO_NUBE
from steps.vista import resumen, ver_afirmacion
from web.conector import RUTA, origen
from web.db import Claim, Video, get_session


router = APIRouter()


def _ensure_user_id(request: Request) -> str:
    uid = request.session.get("uid")
    if not uid:
        uid = secrets.token_hex(8)
        request.session["uid"] = uid
    return uid


def direccion_conector(request: Request) -> str:
    """Vercel previews sit behind its login, where Claude cannot get in: point to the published address."""
    publicada = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
    return (f"https://{publicada}" if publicada else origen(request.headers)) + RUTA


@router.get("/", response_class=HTMLResponse)
def home(request: Request, session: Session = Depends(get_session)):
    videos = [] if MODO_NUBE else session.query(Video).order_by(desc(Video.analyzed_at)).limit(50).all()
    return request.app.state.templates.TemplateResponse(
        request,
        "home.html",
        {
            "videos": videos,
            "pide_claves": not Claves.desde_entorno().gemini and not hay_claude(),
            "direccion_conector": direccion_conector(request),
        },
    )


@router.get("/analyze")
def analyze_form():
    return RedirectResponse("/", status_code=302)


@router.get("/ejemplo", response_class=HTMLResponse)
def ejemplo(request: Request):
    datos = json.loads((BASE_DIR / "web" / "ejemplo.json").read_text(encoding="utf-8"))
    veredictos = [ver_afirmacion(v) for v in datos["verdicts"]]
    saltadas = [ver_afirmacion(s) for s in datos["skipped_claims"]]
    return request.app.state.templates.TemplateResponse(
        request,
        "video.html",
        {
            "video": datos["video"],
            "url": "",
            "ejemplo": True,
            "veredictos": veredictos,
            "saltadas": saltadas,
            "resumen": resumen(veredictos, len(saltadas)),
            "votos": {},
            "mis_votos": {},
        },
    )


@router.get("/informe", response_class=HTMLResponse)
def informe(request: Request):
    """A report made with Claude. It travels after the # of its link, so the browser asks /api/informe to draw it."""
    return request.app.state.templates.TemplateResponse(request, "abrir_informe.html", {})


def desde_db(c: Claim) -> dict:
    """A stored claim in the shape the pipelines emit, which is what the views expect."""
    base = {"id": c.local_id, "claim": c.text, "speaker": c.speaker, "t_start": c.t_start}
    if c.verdict is None or not c.verdict.verdict:
        motivo = c.skipped_reason or "Quedó sin veredicto."
        return {**base, "reason": motivo, "search_summary": c.search_summary, "sources": c.sources}
    return {
        **base,
        "verdict": c.verdict.verdict,
        "confidence": c.verdict.confidence,
        "correction": c.verdict.correction,
        "sources": c.verdict.sources,
        "details": c.verdict.details,
    }


def contexto_video(video: Video, uid: str) -> dict:
    """Everything a page needs to show the claims of a video with its votes."""
    veredictos, saltadas = [], []
    for c in video.claims:
        a = ver_afirmacion(desde_db(c), video.url, clave=c.id)
        (saltadas if a["clase"] == "saltado" else veredictos).append(a)
    return {
        "video": video,
        "url": video.url,
        "youtube": youtube_id(video.url),
        "veredictos": veredictos,
        "saltadas": saltadas,
        "resumen": resumen(veredictos, len(saltadas)),
        "votos": {c.id: Counter(v.vote_type for v in c.votes) for c in video.claims},
        "mis_votos": {v.claim_id: v for c in video.claims for v in c.votes if v.user_id == uid},
        "votable": True,
        "con_reproductor": bool(youtube_id(video.url)),
    }


@router.get("/v/{video_id}", response_class=HTMLResponse)
def video_detail(video_id: str, request: Request, session: Session = Depends(get_session)):
    uid = _ensure_user_id(request)
    video = session.get(Video, video_id)
    if not video:
        return RedirectResponse("/", status_code=302)
    return request.app.state.templates.TemplateResponse(request, "video.html", contexto_video(video, uid))

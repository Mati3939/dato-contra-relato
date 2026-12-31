"""FastAPI app factory."""
from __future__ import annotations

import logging
import os
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Route

logging.basicConfig(
    level=logging.INFO,
    format="[%(name)s] %(levelname)s: %(message)s",
)

from web.db import _ensure_engine
from steps.rutas import MODO_NUBE
from steps.vista import entorno
from web.conector import RUTA, Conector
from web.routes import api, pages


STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def _lifespan(app: FastAPI):
    async with app.state.conector.encendido():
        yield
    # Shutdown: kill any ffmpeg subprocesses that are still running.
    if MODO_NUBE:
        return
    try:
        from steps.live_capture import kill_all_ffmpegs
        n = kill_all_ffmpegs()
        if n:
            print(f"[shutdown] killed {n} ffmpeg subprocess(es)", file=sys.stderr, flush=True)
    except Exception as e:
        print(f"[shutdown] kill_all_ffmpegs error: {e}", file=sys.stderr, flush=True)


def create_app() -> FastAPI:
    load_dotenv()
    _ensure_engine()

    app = FastAPI(title="DatoContraRelato", docs_url="/docs", redoc_url=None, lifespan=_lifespan)

    secret = os.environ.get("SESSION_SECRET") or secrets.token_hex(32)
    app.add_middleware(SessionMiddleware, secret_key=secret, same_site="lax")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.state.templates = Jinja2Templates(env=entorno())

    app.state.conector = Conector()
    app.router.routes.append(Route(RUTA, app.state.conector))

    app.include_router(pages.router)
    app.include_router(api.router, prefix="/api")
    if not MODO_NUBE:  # live mode needs ffmpeg and a process that stays up for hours
        from web.routes import live as live_routes

        app.include_router(live_routes.router)
        app.include_router(live_routes.api_router, prefix="/api")

    return app


app = create_app()

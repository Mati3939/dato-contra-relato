"""In-memory job registry + background pipeline runner.

A "job" is one invocation of the streaming pipeline. Its events are kept in a
list, already shaped for the browser, and any number of readers can follow it
from any point: that is what lets a phone reconnect after the screen locks.
Job state is lost on server restart; the DB and the files in outputs/ are not.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from pipeline import stream_pipeline
from steps.reporter import render_report_html
from steps.rutas import MODO_NUBE
from steps.vista import entorno, resumen, tarjeta, ver_afirmacion
from web.db import session_scope
from web.persist import guardar_veredicto, insert_skipped_claim, replace_claims, upsert_video

MAX_TRABAJOS = 50


@dataclass
class Job:
    id: str
    url: str
    status: str = "pending"  # pending | running | completed | failed
    video_id: str | None = None
    error: str | None = None
    events: list[dict] = field(default_factory=list)
    task: asyncio.Task | None = None
    _novedad: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def emit(self, event: dict) -> None:
        async with self._novedad:
            self.events.append(event)
            self._novedad.notify_all()

    async def seguir(self, desde: int = 0, latido: float = 15.0) -> AsyncIterator[dict]:
        """Events from position `desde` until the end, with a ping when nothing happens."""
        i = max(0, desde)
        while True:
            while i < len(self.events):
                ev = self.events[i]
                i += 1
                yield ev
                if ev["type"] == "stream_end":
                    return
            async with self._novedad:
                try:
                    await asyncio.wait_for(self._novedad.wait_for(lambda: len(self.events) > i), latido)
                except asyncio.TimeoutError:
                    pass
            if i >= len(self.events):
                yield {"type": "ping"}


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def create(self, url: str) -> Job:
        for viejo in [j for j in self._jobs.values() if j.status in ("completed", "failed")][: max(0, len(self._jobs) - MAX_TRABAJOS + 1)]:
            del self._jobs[viejo.id]
        job = Job(id=uuid.uuid4().hex, url=url)
        self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)


REGISTRY = JobRegistry()

_CLAVE = re.compile(r"(AIza[\w-]{10,}|AQ\.[\w.-]{10,}|tvly-[\w-]{6,}|sk-[\w-]{10,})")


def sin_claves(texto: str) -> str:
    """An error message must never carry a key to a log or a screen."""
    return _CLAVE.sub("[clave]", texto)


async def run_job(job: Job, **pipeline_kwargs) -> None:
    """Run the pipeline, store its results and leave each event ready for the browser."""
    job.status = "running"
    video: dict = {}
    veredictos: list[dict] = []
    saltados: list[dict] = []
    guardar = not MODO_NUBE
    url_video = job.url

    try:
        async for ev in stream_pipeline(job.url, **pipeline_kwargs):
            t = ev["type"]
            if t == "metadata_ready":
                video = ev["metadata"]
                job.video_id = video.get("id")
                url_video = video.get("webpage_url") or job.url
                if guardar and job.video_id:
                    with session_scope() as session:
                        upsert_video(session, job.url, video)
                        replace_claims(session, job.video_id)
                        session.commit()
                await job.emit({"type": t, "title": video.get("title") or "Video"})

            elif t == "claim_verdict_ready":
                v = ev["verdict"]
                if guardar and job.video_id:
                    with session_scope() as session:
                        v = guardar_veredicto(session, job.video_id, v, ev.get("research_evidence"))
                        session.commit()
                veredictos.append(v)
                await job.emit({"type": t, "t": v.get("t_start"), "html": tarjeta(v, url_video)})

            elif t == "claim_skipped":
                if guardar and job.video_id:
                    with session_scope() as session:
                        insert_skipped_claim(session, job.video_id, ev)
                        session.commit()
                saltados.append(ev)
                await job.emit({"type": t, "t": ev.get("t_start"), "html": tarjeta(ev, url_video)})

            elif t == "step_started":
                await job.emit({"type": t, "name": ev.get("name"), "n_claims": ev.get("n_claims")})

            elif t == "completed":
                orden = lambda x: (x.get("t_start") is None, x.get("t_start") or 0)  # noqa: E731
                payload = {
                    "video": video,
                    "verdicts": sorted(veredictos, key=orden),
                    "skipped_claims": sorted(saltados, key=orden),
                }
                cuenta = resumen([ver_afirmacion(v) for v in veredictos], len(saltados))
                await job.emit(
                    {
                        "type": t,
                        "video_id": job.video_id,
                        "resumen_html": entorno().get_template("partials/resumen.html").render(resumen=cuenta),
                        "report_html": render_report_html(payload),
                        "ver": f"/v/{job.video_id}" if guardar and job.video_id else None,
                    }
                )

            elif t == "error":
                job.error = sin_claves(str(ev.get("error")))
                await job.emit({"type": t, "error": job.error})

            elif t == "warn":
                print(f"[job {job.id[:6]}] {sin_claves(str(ev.get('message')))}", flush=True)

        job.status = "failed" if job.error else "completed"

    except Exception as e:
        job.error = "Algo falló durante el análisis. Vuelve a intentarlo."
        job.status = "failed"
        print(f"[job {job.id[:6]}] {type(e).__name__}: {sin_claves(str(e))}", flush=True)
        await job.emit({"type": "error", "error": job.error})

    finally:
        await job.emit({"type": "stream_end", "status": job.status, "video_id": job.video_id})

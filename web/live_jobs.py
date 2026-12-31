"""In-memory registry + background runner for live-stream fact-check jobs.

Mirrors the structure of web/jobs.py but for live HLS pipelines.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from live_pipeline import stream_live_pipeline
from steps.downloader import youtube_id
from steps.vista import tarjeta
from web.db import LiveSession, session_scope
from web.jobs import Job, sin_claves
from web.persist import (
    create_live_session,
    guardar_veredicto,
    insert_skipped_claim,
    mark_live_stopped,
    update_live_session,
    upsert_video,
)


@dataclass
class LiveJob(Job):
    replay_speed: float = 1.0
    start_offset_seconds: float = 0.0


class LiveRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, LiveJob] = {}

    def create(self, url: str, replay_speed: float = 1.0, start_offset_seconds: float = 0.0) -> LiveJob:
        job_id = uuid.uuid4().hex[:12]
        job = LiveJob(id=job_id, url=url, replay_speed=replay_speed, start_offset_seconds=start_offset_seconds)
        self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> LiveJob | None:
        return self._jobs.get(job_id)


LIVE_REGISTRY = LiveRegistry()


async def run_live_job(job: LiveJob) -> None:
    """Async task: runs the live pipeline and persists each event to DB + job log."""
    job.status = "running"
    video_id: str | None = None

    # Create DB row
    with session_scope() as session:
        create_live_session(session, job.id, job.url)
        session.commit()

    try:
        async for ev in stream_live_pipeline(job.url, session_id=job.id, replay_speed=job.replay_speed, start_offset_seconds=job.start_offset_seconds):
            t = ev.get("type")

            if t == "metadata_ready":
                metadata = ev["metadata"]
                video_id = metadata.get("id")
                job.video_id = video_id
                with session_scope() as session:
                    if video_id:
                        upsert_video(session, job.url, metadata, force_platform="youtube_live")
                    update_live_session(
                        session,
                        job.id,
                        video_id=video_id,
                        title=metadata.get("title"),
                        channel=metadata.get("channel") or metadata.get("uploader"),
                        status="running",
                    )
                    session.commit()
                await job.emit(
                    {
                        "type": t,
                        "title": metadata.get("title"),
                        "youtube": youtube_id(metadata.get("webpage_url") or job.url),
                        "is_live": bool(metadata.get("is_live")),
                    }
                )

            elif t == "claim_pending":
                c = ev["claim"]
                await job.emit({"type": t, "id": c["id"], "claim": c.get("claim"), "t": c.get("t_start")})

            elif t == "claim_verdict_ready" and video_id:
                with session_scope() as session:
                    v = guardar_veredicto(session, video_id, ev["verdict"], ev.get("research_evidence"))
                    session.commit()
                await job.emit(
                    {"type": t, "id": v["id"], "t": v.get("t_start"), "html": tarjeta(v, job.url, con_reproductor=True)}
                )

            elif t == "claim_skipped" and video_id:
                with session_scope() as session:
                    insert_skipped_claim(session, video_id, ev)
                    session.commit()
                await job.emit(
                    {"type": t, "id": ev["id"], "t": ev.get("t_start"), "html": tarjeta(ev, job.url, con_reproductor=True)}
                )

            elif t == "live_status":
                with session_scope() as session:
                    update_live_session(
                        session,
                        job.id,
                        pending_count=ev.get("pending", 0),
                        verified_count=ev.get("verified", 0),
                        skipped_count=ev.get("skipped", 0),
                        discarded_count=ev.get("discarded", 0),
                    )
                    session.commit()
                await job.emit(ev)

            elif t == "error":
                job.error = sin_claves(str(ev.get("error")))
                await job.emit({"type": t, "error": job.error})

            elif t == "warn":
                print(f"[live {job.id[:6]}] {sin_claves(str(ev.get('message')))}", flush=True)

        job.status = "failed" if job.error else "stopped"

    except asyncio.CancelledError:
        job.status = "stopped"
        # Don't re-raise; just clean up below
    except Exception as e:
        job.error = sin_claves(f"{type(e).__name__}: {e}")
        job.status = "failed"
        await job.emit({"type": "error", "error": job.error})

    finally:
        final_status = job.status
        with session_scope() as session:
            mark_live_stopped(session, job.id, status=final_status)
            session.commit()
        await job.emit({"type": "stream_end", "status": final_status, "video_id": job.video_id, "error": job.error})

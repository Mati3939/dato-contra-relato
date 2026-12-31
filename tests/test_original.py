"""The original path (Whisper + Claude) keeps working, with Claude and Whisper played by the test."""
import asyncio
import json

import pytest

pytest.importorskip("anthropic")
pytest.importorskip("faster_whisper")

import pipeline
from steps import downloader, extractor, researcher, transcriber, verdicts

CLAIM = {"id": "c1", "claim": "Hay 155 diputados", "t_start": 1, "t_end": 3, "segment_ids": [0], "claim_type": "otro", "rationale": "x"}


def correr(monkeypatch, tmp_path, **k):
    audio = tmp_path / "v1.mp3"
    audio.write_bytes(b"x")
    monkeypatch.setattr(downloader, "get_video_metadata", lambda url: {"id": "v1", "title": "T", "webpage_url": "https://www.tiktok.com/@a/video/1"})
    monkeypatch.setattr(downloader, "download_audio", lambda url, d: audio)
    monkeypatch.setattr(transcriber, "transcribe_audio", lambda *a, **k: {"text": "", "segments": [{"id": 0, "start": 0, "end": 3, "text": "Hay 155 diputados"}]})
    monkeypatch.setattr(extractor, "extract_claims", lambda **k: [CLAIM])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-prueba")
    monkeypatch.setattr(pipeline, "BASE_DIR", tmp_path)
    for n in ("AUDIO", "TRANSCRIPTS", "CLAIMS", "RESEARCH", "VERDICTS", "REPORTS"):
        monkeypatch.setattr(pipeline, f"{n}_DIR", tmp_path / n.lower())

    async def todo():
        return [e async for e in pipeline.stream_pipeline("u", skip_initial_prompt=True, skip_transcript_edit=True, **k)]

    return asyncio.run(todo())


def test_sin_gemini_usa_claude(monkeypatch, tmp_path):
    async def investigar(*a, **k):
        return {"claim_id": "c1", "verifiable": True, "evidence": [{"url": "https://camara.cl/x", "title": "Cámara", "source_tier": "official_allowlist"}]}

    async def juzgar(*a, **k):
        return {**CLAIM, "verdict": "Exacto", "confidence": 0.9, "correction": "Son 155.", "sources": [{"url": "https://camara.cl/x", "title": "Cámara", "excerpt": "e", "retrieved_date": "2026-01-01"}]}

    monkeypatch.setattr(researcher, "_research_one_tiered", investigar)
    monkeypatch.setattr(verdicts, "_judge_one", juzgar)
    evs = correr(monkeypatch, tmp_path)
    assert [e for e in evs if e["type"] == "error"] == [] and evs[-1]["verdicts_count"] == 1
    informe = (tmp_path / "reports" / "v1.html").read_text(encoding="utf-8")
    assert "Son 155." in informe and "Fuente oficial" in informe
    assert "youtube.com" not in informe  # a TikTok link no longer points to YouTube
    assert json.loads((tmp_path / "verdicts" / "v1.json").read_text())["verdicts"][0]["sources"][0]["source_tier"] == "official_allowlist"


def test_error_de_api_no_se_presenta_como_falta_de_evidencia(monkeypatch, tmp_path):
    async def investigar(*a, **k):
        return {"claim_id": "c1", "verifiable": False, "evidence": [], "search_summary": "AuthenticationError", "_error": True}

    monkeypatch.setattr(researcher, "_research_one_tiered", investigar)
    evs = correr(monkeypatch, tmp_path)
    assert next(e for e in evs if e["type"] == "claim_skipped")["reason"] == "No se pudo investigar: AuthenticationError"

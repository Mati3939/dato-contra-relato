"""Live mode with a real ffmpeg over a sound made on the spot. Gemini is played by the test."""
import asyncio
import shutil
import subprocess

import pytest

import live_pipeline


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="necesita ffmpeg")
def test_transmision(tmp_path, monkeypatch):
    audio = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=4", str(audio)], check=True)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setattr(live_pipeline, "OUTPUTS_DIR", tmp_path)
    monkeypatch.setattr(live_pipeline, "SEGUNDOS_POR_FRAGMENTO_GEMINI", 2)
    monkeypatch.setattr(live_pipeline, "resolve_stream_url", lambda url: (str(audio), {"id": "x", "title": "Vivo"}, True, {}))
    oidos = []

    def escuchar(key, mp3, metadata, hoy, inicio):
        oidos.append((len(mp3) > 500, inicio))
        if inicio >= 2:
            return {"tipo": "anuncio", "texto": "Compre", "claims": []}
        return {"tipo": "editorial", "texto": "", "claims": [{"id": "c1", "claim": "Dato uno", "t_start": 1}, {"id": "c2", "claim": "dato UNO.", "t_start": 1}]}

    monkeypatch.setattr(live_pipeline, "escuchar_fragmento", escuchar)
    monkeypatch.setattr(live_pipeline, "contrastar", lambda claves, claim, *a: {"claim": claim, "research": {"evidence": [], "search_summary": "Nada."}, "verdict": None, "skipped": True})

    async def correr():
        return [ev async for ev in live_pipeline.stream_live_pipeline("u", session_id="abcdef123")]

    evs = asyncio.run(asyncio.wait_for(correr(), 40))
    tipos = [e["type"] for e in evs]
    assert "error" not in tipos and oidos[0] == (True, 0) and oidos[1][1] == 2
    assert tipos.count("claim_pending") == 1  # the repeated one is not checked twice
    saltada = next(e for e in evs if e["type"] == "claim_skipped")
    assert saltada["id"] == "lc1_abcdef" and saltada["reason"] == "Nada."
    assert tipos[-1] == "stream_end" and evs[-2]["pending"] == 0 and evs[-2]["discarded"] >= 1


def test_sin_claves(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")

    async def correr():
        return [ev async for ev in live_pipeline.stream_live_pipeline("u", session_id="abcdef123")]

    evs = asyncio.run(correr())
    assert [e["type"] for e in evs] == ["error"]

"""The whole trip through the web app, with Gemini, YouTube and the search engine played by the test."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

import gemini_pipeline
import web.db as db
from steps import vista
from steps.downloader import youtube_id

URL = "https://youtu.be/abcdefghijk?si=x"
MALO = "<img src=x onerror=alert(1)>"


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(gemini_pipeline, "OUTPUTS_DIR", tmp_path)
    from web.app import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def analisis(monkeypatch):
    claims = [{"id": f"c{i}", "claim": f"Afirmación {i} {MALO}", "t_start": t, "speaker": None, "claim_type": "otro"} for i, t in ((1, 90), (2, 30), (3, 60))]
    fuente = {"title": f"Fuente {MALO}", "url": "https://ine.gob.cl/a", "excerpt": "Texto", "retrieved_date": "2026-12-31", "source_tier": "official_allowlist", "tipo": "pagina", "literal": True}
    recibidas = []

    def contrastar(claves, claim, dominios, hoy, abierta):
        recibidas.append(claves)
        if claim["id"] == "c3":
            return {"claim": claim, "research": {"evidence": [fuente], "search_summary": "No apareció nada."}, "verdict": None, "skipped": True}
        v = {**claim, "verdict": "Exacto", "confidence": 0.9, "correction": f"Calza [1] {MALO} [9]", "sources": [fuente], "details": {"dato": "8,7 %", "probabilidades": {"exacto": 0.9, "parcial": 0.1}}}
        return {"claim": claim, "research": {"evidence": [fuente], "search_summary": ""}, "verdict": v, "skipped": False}

    monkeypatch.setattr(gemini_pipeline, "_metadata", lambda url: {"id": "abcdefghijk", "title": f"Debate {MALO}", "channel": "Canal", "webpage_url": "https://www.youtube.com/watch?v=abcdefghijk"})
    monkeypatch.setattr(gemini_pipeline, "extraer_de_video", lambda *a, **k: claims)
    monkeypatch.setattr(gemini_pipeline, "contrastar", contrastar)
    return recibidas


def pedir(cliente, **datos):
    r = cliente.post("/api/analyze", data={"url": URL, **datos}, headers={"X-Clave-Gemini": "clave-secreta", "X-Clave-Tavily": "tvly-secreta"})
    return r, [json.loads(l) for l in r.text.splitlines()] if r.status_code == 200 else []


def test_analisis_completo(cliente, analisis):
    r, evs = pedir(cliente)
    tipos = [e["type"] for e in evs]
    assert tipos[0] == "job" and tipos[-2:] == ["completed", "stream_end"] and evs[-1]["status"] == "completed"
    assert tipos.count("claim_verdict_ready") == 2 and tipos.count("claim_skipped") == 1
    assert "secreta" not in r.text and analisis[0].gemini == "clave-secreta"
    dibujado = "".join(str(e.get(k) or "") for e in evs for k in ("html", "resumen_html", "report_html"))
    assert MALO not in dibujado and "&lt;img" in dibujado  # the title travels as text and is set with textContent
    fin = evs[-2]
    assert fin["ver"] == "/v/abcdefghijk" and "3 afirmaciones" in fin["resumen_html"]
    informe = fin["report_html"]
    assert informe.index("Afirmación 2") < informe.index("Afirmación 1")  # in the order they were said
    assert "<script" not in informe and "watch?v=abcdefghijk&amp;t=90s" in informe

    # reconnecting from the middle gives exactly what was missing
    cola = cliente.get(f"/api/jobs/{evs[0]['job_id']}/events?desde=3").text.splitlines()
    assert [json.loads(l) for l in cola] == evs[3:]

    pagina = cliente.get("/v/abcdefghijk").text
    assert MALO not in pagina and pagina.count('class="afirmacion') == 3 and 'data-ir="90"' in pagina
    assert 'href="https://ine.gob.cl/a"' in pagina and "[9]" not in pagina and "No apareció nada." in pagina
    assert "Debate" in cliente.get("/").text


def test_votar(cliente, analisis):
    pedir(cliente)
    r = cliente.post("/api/vote/abcdefghijk_c1", data={"vote_type": "acuerdo"})
    assert 'aria-pressed="true"' in r.text and "Sí · 1" in r.text
    r = cliente.post("/api/vote/abcdefghijk_c1", data={"vote_type": "desacuerdo", "user_verdict": "Inexacto", "reasoning": MALO})
    assert "Sí · 1" not in r.text and MALO not in r.text
    assert cliente.post("/api/vote/abcdefghijk_c1", data={"vote_type": "otro"}).status_code == 400


@pytest.mark.parametrize("datos, parte", [({"url": "hola"}, "link"), ({"url": "http://127.0.0.1/x"}, "link"), ({"desde": "5:00", "hasta": "2:00"}, "tramo"), ({"desde": "abc"}, "2:30")])
def test_pedidos_malos(cliente, datos, parte):
    r, _ = pedir(cliente, **datos)
    assert r.status_code == 400 and parte in r.json()["detail"]


def test_sin_clave(cliente):
    assert "Tus claves" in cliente.get("/").text
    r = cliente.post("/api/analyze", data={"url": URL})
    assert r.status_code == 400 and "clave de Gemini" in r.json()["detail"]


def test_error_del_pipeline(cliente, monkeypatch):
    def privado(url):
        raise ValueError("El video no existe o no es público.")

    monkeypatch.setattr(gemini_pipeline, "_metadata", privado)
    _, evs = pedir(cliente)
    assert [e["type"] for e in evs][-2:] == ["error", "stream_end"] and "no es público" in evs[-2]["error"] and evs[-1]["status"] == "failed"


def test_ejemplo(cliente):
    t = cliente.get("/ejemplo").text
    assert "el discurso es inventado" in t and "Banco Mundial" in t and "4 afirmaciones" in t


def test_base_antigua_se_actualiza(tmp_path, monkeypatch):
    """A database made by the hackathon version opens, and its analyses still show."""
    ruta = tmp_path / "vieja.db"
    con = sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE videos (id VARCHAR PRIMARY KEY, url VARCHAR, platform VARCHAR, title TEXT, channel VARCHAR, uploader VARCHAR, duration FLOAT, upload_date VARCHAR, description TEXT, embed_html TEXT, analyzed_at DATETIME);
        CREATE TABLE claims (id VARCHAR PRIMARY KEY, video_id VARCHAR, local_id VARCHAR, text TEXT, speaker VARCHAR, t_start FLOAT, t_end FLOAT, claim_type VARCHAR, rationale TEXT, skipped BOOLEAN, skipped_reason TEXT, search_summary TEXT, created_at DATETIME);
        CREATE TABLE verdicts (claim_id VARCHAR PRIMARY KEY, verdict VARCHAR, confidence FLOAT, correction TEXT, sources JSON, judged_at DATETIME);
        INSERT INTO videos VALUES ('v1','https://www.youtube.com/watch?v=abcdefghijk','youtube','Viejo','C',NULL,60,'20260501',NULL,NULL,'2026-05-02 00:00:00');
        INSERT INTO claims VALUES ('v1_c1','v1','c1','Dijo algo',NULL,3,5,'otro',NULL,0,NULL,NULL,'2026-05-02 00:00:00');
        INSERT INTO verdicts VALUES ('v1_c1','Inexacto',0.8,'No calza','[{"title":"BCN","url":"https://bcn.cl/x","excerpt":"t","retrieved_date":"2026-05-02"}]','2026-05-02 00:00:00');
    """)
    con.commit(); con.close()
    monkeypatch.setattr(db, "DB_PATH", ruta)
    monkeypatch.setattr(db, "_engine", None)
    from web.app import create_app

    t = TestClient(create_app()).get("/v/v1").text
    assert "Dijo algo" in t and "No calza" in t and "1 de mayo de 2026" in t


@pytest.mark.parametrize("url, vid", [
    ("https://www.youtube.com/watch?v=abcdefghijk&t=5", "abcdefghijk"), ("https://m.youtube.com/shorts/abcdefghijk?x=1", "abcdefghijk"),
    ("youtu.be/abcdefghijk", "abcdefghijk"), ("https://www.youtube.com/live/abcdefghijk", "abcdefghijk"),
    ("https://youtube.com.example/watch?v=abcdefghijk", None), ("https://www.tiktok.com/@a/video/7", None), ("https://www.youtube.com/@canal", None),
])
def test_youtube_id(url, vid):
    assert youtube_id(url) == vid


def test_link_al_minuto_solo_en_youtube():
    assert vista.link_al_minuto("https://www.tiktok.com/@a/video/7", 12) == "https://www.tiktok.com/@a/video/7"
    assert vista.minuto(3723) == "1:02:03"


def test_fecha_acepta_los_dos_formatos():
    from steps.vista import fecha

    assert fecha("20261231") == fecha("2026-12-31") == "31 de diciembre de 2026"
    assert fecha("") == ""

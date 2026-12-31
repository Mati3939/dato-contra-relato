import pytest

import steps.buscador as buscador
import steps.contraste as c
from steps.claves import Claves
from steps.gemini_client import GeminiError
from steps.http_json import HttpError

CLAVES = Claves(gemini="g", tavily="t")
CLAIM = {"id": "c1", "claim": "El desempleo es de 8,7 por ciento", "busquedas": ["tasa de desocupación INE 2025"], "t_start": 5, "claim_type": "estadistica"}
DOMINIOS = ["ine.gob.cl"]
OFICIAL = {"title": "INE", "url": "https://www.ine.gob.cl/a", "content": "x", "raw_content": "La tasa de desocupación nacional fue de 8,7% en el trimestre móvil de 2025, informó el INE."}
AJENA = {"title": "Copia", "url": "https://ine.gob.cl.example.com/a", "content": "x", "raw_content": OFICIAL["raw_content"]}
PRENSA = {"title": "Diario", "url": "https://diario.example/a", "content": "x", "raw_content": "La tasa de desocupación llegó a 8,7% en 2025 según el instituto de estadísticas."}


def prob(**k):
    return {"veredicto": {"type": "choice", "probabilities": k}}


@pytest.fixture
def mundo(monkeypatch):
    """The outside world, with knobs."""

    class Mundo:
        def __init__(self):
            self.oficial, self.abierta = [OFICIAL], [PRENSA]
            self.decisiones = [prob(exacto=0.9, parcial=0.1)]
            self.textos = [{"dato": "Fue de 8,7 % en 2025.", "explicacion": "El INE informó 8,7 % [1]."}]
            self.busquedas, self.entradas = [], []

    m = Mundo()

    def tavily(url, payload=None, headers=None, timeout=0):
        m.busquedas.append(payload)
        r = m.oficial if "include_domains" in payload else m.abierta
        if isinstance(r, Exception):
            raise r
        return {"results": r}

    def decidir(key, entrada, preguntas, timeout=0):
        m.entradas.append((entrada, preguntas))
        r = m.decisiones.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(buscador, "request_json", tavily)
    monkeypatch.setattr(c, "decidir", decidir)
    monkeypatch.setattr(c, "generar_json", lambda *a, **k: m.textos.pop(0))
    return m


def correr(claim=CLAIM, claves=CLAVES, **k):
    return c.contrastar(claves, claim, DOMINIOS, "2026-12-31", **k)


def test_exacto_con_fuente_oficial(mundo):
    mundo.oficial = [AJENA, OFICIAL]
    r = correr()
    v = r["verdict"]
    assert (v["verdict"], v["confidence"], v["details"]["dato"]) == ("Exacto", 0.9, "Fue de 8,7 % en 2025.")
    assert [s["url"] for s in v["sources"]] == [OFICIAL["url"]]  # the look-alike domain is out
    assert v["sources"][0]["excerpt"] in OFICIAL["raw_content"] and v["sources"][0]["literal"]
    assert mundo.busquedas[0]["include_domains"] == DOMINIOS and "fallback_used" not in v


def test_decide_con_todas_las_preguntas(mundo):
    correr()
    _, preguntas = mundo.entradas[0]
    assert set(preguntas) == {"veredicto", "fuente_1"}
    assert preguntas["veredicto"]["type"] == "choice" and preguntas["fuente_1"]["type"] == "noul"


def test_amplia_la_busqueda_solo_si_hace_falta(mundo):
    mundo.oficial = []
    v = correr()["verdict"]
    assert v["fallback_used"] and v["sources"][0]["source_tier"] == "open_web"
    assert "wikipedia.org" in mundo.busquedas[-1]["exclude_domains"]


def test_sin_margen_no_hay_veredicto(mundo):
    mundo.decisiones = [prob(exacto=0.4, parcial=0.35, sin_evidencia=0.25)] * 2
    r = correr()
    assert r["skipped"] and r["verdict"] is None and "ninguna alcanza" in r["research"]["search_summary"]
    assert len(r["research"]["evidence"]) == 2


def test_inexacto_y_ridiculo_se_suman(mundo):
    d = c.interpretar_decision(prob(inexacto=0.35, ridiculo=0.3, parcial=0.35), 0)
    assert d["veredicto"] == "Inexacto" and d["confianza"] == pytest.approx(0.65)
    assert c.interpretar_decision({}, 0)["veredicto"] is None


def test_descarta_la_evidencia_que_no_viene_al_caso(mundo):
    otra = dict(OFICIAL, url="https://www.ine.gob.cl/b", raw_content="La tasa de desocupación regional de Ñuble fue de 9,9% en 2019, dijo la oficina.")
    mundo.oficial = [otra, OFICIAL]
    mundo.decisiones = [{**prob(exacto=0.9), "fuente_1": {"noul": 0.05}, "fuente_2": {"noul": 0.97}}]
    assert [s["url"] for s in correr()["verdict"]["sources"]] == [OFICIAL["url"]]


def test_una_cifra_inventada_no_llega_al_lector(mundo):
    mala = {"dato": "Fue de 8,7 %.", "explicacion": "Antes era de 5,5 % [1]."}
    mundo.textos = [mala, mala]
    v = correr()["verdict"]
    assert "5,5" not in v["correction"] and OFICIAL["raw_content"] in v["correction"]


def test_una_cifra_inventada_se_corrige(mundo):
    mundo.textos = [{"dato": "x", "explicacion": "Fue de 5,5 % [1]."}, {"dato": "Fue de 8,7 %.", "explicacion": "Calza [1]."}]
    assert correr()["verdict"]["correction"] == "Calza [1]."


@pytest.mark.parametrize("status, parte", [(401, "no aceptó la clave"), (432, "búsquedas gratis"), (500, "no está respondiendo")])
def test_falla_del_buscador_se_dice(mundo, status, parte):
    mundo.oficial = HttpError(status, "")
    r = correr()
    assert r["skipped"] and parte in r["research"]["search_summary"] and len(mundo.busquedas) == 1


def test_sin_tavily(mundo):
    r = correr(claves=Claves(gemini="g"))
    assert r["skipped"] and "Sin el buscador" in r["research"]["search_summary"] and not mundo.busquedas


def test_sin_cuota_no_se_presenta_como_falta_de_evidencia(mundo):
    mundo.decisiones = [GeminiError("cuota", "Se acabó la cuota")]
    r = correr()
    assert r["skipped"] and r["research"]["_error"] and r["research"]["search_summary"] == "Se acabó la cuota"


def test_plan_b_si_no_hay_api_de_decisiones(mundo):
    mundo.decisiones = [GeminiError("servicio", "404")]
    mundo.textos.insert(0, {"veredicto": "exacto"})
    v = correr()["verdict"]
    assert v["verdict"] == "Exacto" and v["details"]["probabilidades"] is None


def test_verificaciones_previas(monkeypatch):
    monkeypatch.setattr(buscador, "request_json", lambda url, headers, timeout: {"claims": [
        {"text": "El desempleo bajó", "claimReview": [{"publisher": {"name": "Medio"}, "url": "https://medio.example/x", "textualRating": "Falso"}]},
        {"text": "x", "claimReview": [{"url": "javascript:alert(1)", "textualRating": "Falso"}]},
    ]})
    r = buscador.verificaciones_previas("k", "El desempleo bajó")
    assert len(r) == 1 and "lo calificó como: Falso" in r[0]["excerpt"] and r[0]["source_tier"] == "fact_check"

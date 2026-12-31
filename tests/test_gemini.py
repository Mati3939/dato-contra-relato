"""The request must match Google's published schema (tests/fixtures/gemini_schema.json is a copy of it)."""
import json
from pathlib import Path

import pytest

import steps.entender as entender
import steps.gemini_client as g
from steps.http_json import HttpError

ESQUEMA = json.loads((Path(__file__).parent / "fixtures" / "gemini_schema.json").read_text())


def validar(valor, tipo, ruta=""):
    if tipo not in ESQUEMA or not isinstance(valor, dict):
        return
    for k, v in valor.items():
        assert k in ESQUEMA[tipo], f"{ruta}.{k} no existe en {tipo}"
        d = ESQUEMA[tipo][k]
        if "enum" in d:
            assert v in d["enum"], f"{ruta}.{k} = {v}"
        if "items" in d:
            assert isinstance(v, list)
            for x in v:
                validar(x, d["items"], f"{ruta}.{k}")
        elif "ref" in d:
            validar(v, d["ref"], f"{ruta}.{k}")


def respuesta(texto, fin="STOP"):
    return {"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True}, {"text": texto}]}, "finishReason": fin}]}


def error(status, mensaje="", detalles=(), headers=None):
    return HttpError(status, json.dumps({"error": {"code": status, "message": mensaje, "details": list(detalles)}}), headers)


POR_DIA = {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}
POR_MINUTO = {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}
ESPERA = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}


class Google:
    """Answers in order and remembers what it was asked."""

    def __init__(self, monkeypatch, *respuestas):
        self.pedidos, self.respuestas = [], list(respuestas)
        monkeypatch.setattr(g, "request_json", self)

    def __call__(self, url, payload=None, headers=None, timeout=0):
        self.pedidos.append((url, payload, headers))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


AFIRMACION = {
    "claim": "La inflación de 2022 fue de treinta por ciento", "momento": "2:11", "speaker": None, "claim_type": "estadistica",
    "que_verificar": "IPC", "busquedas": ["IPC 2022 INE"], "indicador": "inflacion", "pais": "CHL", "anio": 2022, "cifra": 30,
}


def test_pedido_de_video_calza_con_el_esquema(monkeypatch):
    google = Google(monkeypatch, respuesta(json.dumps({"claims": [AFIRMACION, AFIRMACION, {"claim": ""}, "x"]})))
    claims = entender.extraer_de_video("k", "https://www.youtube.com/watch?v=abcdefghijk", {"title": "T"}, "2026-12-31", desde=60, hasta=600)
    url, cuerpo, headers = google.pedidos[0]
    validar(cuerpo, "GenerateContentRequest")
    assert url.endswith("/v1beta/models/gemini-3.8-flash:generateContent")
    assert headers == {"x-goog-api-key": "k"} and "k" not in url.split("?")[1:]
    video = cuerpo["contents"][0]["parts"][0]
    assert video == {"fileData": {"fileUri": "https://www.youtube.com/watch?v=abcdefghijk"}, "videoMetadata": {"startOffset": "60s", "endOffset": "600s"}}
    assert [c["id"] for c in claims] == ["c1"] and claims[0]["t_start"] == 131 and claims[0]["cifra"] == 30


def test_minutos_contados_desde_el_tramo(monkeypatch):
    Google(monkeypatch, respuesta(json.dumps({"claims": [AFIRMACION]})))
    claims = entender.extraer_de_video("k", "u", {}, "2026-12-31", desde=600)
    assert claims[0]["t_start"] == 731


def test_fragmento_en_vivo(monkeypatch):
    google = Google(monkeypatch, respuesta(json.dumps({"tipo": "editorial", "texto": "…", "claims": [dict(AFIRMACION, momento="0:10")]})),
                    respuesta(json.dumps({"tipo": "anuncio", "texto": "Compre", "claims": [AFIRMACION]})))
    r = entender.escuchar_fragmento("k", b"mp3", {}, "2026-12-31", 90)
    validar(google.pedidos[0][1], "GenerateContentRequest")
    assert r["claims"][0]["t_start"] == 100
    assert entender.escuchar_fragmento("k", b"mp3", {}, "2026-12-31", 135)["claims"] == []


@pytest.mark.parametrize("texto, s", [("1:05", 65), ("01:02:03", 3723), ("75:00", 4500), ("", None), ("hola", None), (None, None)])
def test_a_segundos(texto, s):
    assert entender.a_segundos(texto) == s


def test_espera_el_limite_por_minuto(monkeypatch):
    esperas = []
    monkeypatch.setattr("time.sleep", esperas.append)
    Google(monkeypatch, error(429, "quota", [POR_MINUTO, ESPERA]), respuesta('{"a": 1}'))
    assert g.generar_json("k", [{"text": "x"}], sistema="s", esquema={}) == {"a": 1}
    assert esperas == [12.5]


def test_cuota_diaria_pasa_al_modelo_siguiente(monkeypatch):
    google = Google(monkeypatch, error(429, "quota", [POR_DIA]), respuesta("{}"))
    g.generar_json("k", [{"text": "x"}], sistema="s", esquema={})
    assert [u.split("/")[-1].split(":")[0] for u, *_ in google.pedidos] == list(g.MODELOS_TEXTO[:2])


@pytest.mark.parametrize(
    "e, tipo",
    [
        (error(400, "API key not valid. Please pass a valid API key.", [{"@type": "x/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]), "clave"),
        (HttpError(400, json.dumps([{"error": {"message": "x", "details": [{"@type": "google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]}}])), "clave"),
        (error(403, "The caller does not have permission to access this YouTube video"), "video"),
        (error(400, "The input token count exceeds the maximum number of tokens allowed"), "largo"),
    ],
)
def test_errores_que_se_entienden(monkeypatch, e, tipo):
    google = Google(monkeypatch, e)
    with pytest.raises(g.GeminiError) as r:
        g.generar_json("k", [{"text": "x"}], sistema="s", esquema={})
    assert r.value.tipo == tipo and len(google.pedidos) == 1


@pytest.mark.parametrize("r, tipo", [({"promptFeedback": {"blockReason": "SAFETY"}}, "bloqueado"), (respuesta("", "SAFETY"), "bloqueado"), (respuesta("{", "MAX_TOKENS"), "largo"), (respuesta("no es json"), "respuesta")])
def test_respuestas_malas(monkeypatch, r, tipo):
    Google(monkeypatch, r)
    with pytest.raises(g.GeminiError) as e:
        g.generar_json("k", [{"text": "x"}], sistema="s", esquema={})
    assert e.value.tipo == tipo

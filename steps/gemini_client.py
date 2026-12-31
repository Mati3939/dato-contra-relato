"""Thin synchronous client for the Gemini API, built for its free tier.

Three things are used, all free of charge with a key from AI Studio:
  - generateContent, with a JSON schema and with video or audio as input
  - the Files API, for media that is not on YouTube
  - the Decisions API, which answers a closed question with calibrated
    probabilities instead of text

Errors come out as GeminiError with a message in Spanish that can be shown as is.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .http_json import _SSL_CTX, HttpError, request_json

BASE = "https://generativelanguage.googleapis.com"

# First the best one; the others have their own free quota, so they take over
# when a model is retired, overloaded or out of requests for the day.
MODELOS_VIDEO = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite")
MODELOS_TEXTO = ("gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash")
MODELO_DECISION = "gemini-decision-2"

MAX_ESPERA = 45.0  # seconds we accept to wait for a per-minute quota
INTENTOS = 3


class GeminiError(Exception):
    """`tipo`: clave | cuota | bloqueado | video | largo | servicio | respuesta."""

    def __init__(self, tipo: str, mensaje: str):
        super().__init__(mensaje)
        self.tipo = tipo


def _modelos(defecto: tuple[str, ...], variable: str) -> tuple[str, ...]:
    propio = os.environ.get(variable, "").strip()
    return (propio, *[m for m in defecto if m != propio]) if propio else defecto


def _headers(key: str) -> dict:
    if not key:
        raise GeminiError("clave", "Falta la clave de Gemini.")
    return {"x-goog-api-key": key}


def _detalle(err: dict, tipo: str) -> dict:
    for d in (err.get("details") or []):
        if isinstance(d, dict) and str(d.get("@type", "")).endswith(tipo):
            return d
    return {}


def _espera(e: HttpError, err: dict, intento: int) -> float:
    m = re.match(r"([\d.]+)s$", str(_detalle(err, "RetryInfo").get("retryDelay", "")))
    if m:
        return float(m.group(1)) + 0.5
    try:
        return float(e.headers.get("retry-after", ""))
    except ValueError:
        return 2.0 * 2**intento


def _es_cuota_diaria(err: dict) -> bool:
    violaciones = _detalle(err, "QuotaFailure").get("violations") or []
    return any("PerDay" in str(v.get("quotaId", "")) for v in violaciones if isinstance(v, dict))


def _traducir(e: HttpError, err: dict) -> GeminiError:
    msg = str(err.get("message") or "")
    razon = _detalle(err, "ErrorInfo").get("reason", "")
    bajo = msg.lower()
    if razon in ("API_KEY_INVALID", "ACCESS_DENIED") or e.status in (401, 403):
        if "video" in bajo or "youtube" in bajo:
            return GeminiError("video", "Gemini no pudo abrir el video. Tiene que ser público.")
        return GeminiError("clave", "Gemini no aceptó la clave. Revisa que esté completa.")
    if e.status == 429:
        if _es_cuota_diaria(err):
            return GeminiError("cuota", "Se acabó la cuota gratis de Gemini por hoy. Vuelve a cero a medianoche, hora de California.")
        return GeminiError("cuota", "Gemini está limitando las consultas por minuto. Espera un minuto y vuelve a intentar.")
    if e.status == 400 and ("token" in bajo and ("exceed" in bajo or "maximum" in bajo)):
        return GeminiError("largo", "El video es demasiado largo para analizarlo entero. Elige un tramo.")
    if e.status in (400, 404) and any(p in bajo for p in ("video", "youtube", "file_uri", "file uri", "fetch")):
        return GeminiError("video", "Gemini no pudo abrir el video. Tiene que ser público.")
    if e.status >= 500:
        return GeminiError("servicio", "Gemini no está respondiendo. Prueba de nuevo en unos minutos.")
    return GeminiError("servicio", f"Gemini respondió con un error ({e.status}): {msg[:200]}")


def _llamar(url: str, key: str, payload: dict, timeout: float) -> dict:
    """POST with retries for per-minute limits and for a busy server."""
    for intento in range(INTENTOS):
        try:
            return request_json(url, payload=payload, headers=_headers(key), timeout=timeout)
        except HttpError as e:
            err = e.json().get("error") or {}
            espera = _espera(e, err, intento)
            reintentable = e.status in (500, 503) or (e.status == 429 and not _es_cuota_diaria(err))
            if not reintentable or intento == INTENTOS - 1 or espera > MAX_ESPERA:
                raise _traducir(e, err) from e
            time.sleep(espera)
        except (TimeoutError, OSError) as e:
            if intento == INTENTOS - 1:
                raise GeminiError("servicio", "Gemini no está respondiendo. Prueba de nuevo en unos minutos.") from e
            time.sleep(2.0 * 2**intento)
    raise AssertionError("unreachable")


# ------------------------------------------------------------------ generateContent

def parte_video(url: str, desde: float | None = None, hasta: float | None = None, mime: str | None = None) -> dict:
    """A video by URL. YouTube links are read by Google directly: nothing is downloaded."""
    parte: dict = {"fileData": {"fileUri": url}}
    if mime:
        parte["fileData"]["mimeType"] = mime
    recorte = {}
    if desde:
        recorte["startOffset"] = f"{int(desde)}s"
    if hasta:
        recorte["endOffset"] = f"{int(hasta)}s"
    if recorte:
        parte["videoMetadata"] = recorte
    return parte


def cuerpo_generar(
    partes: list[dict],
    *,
    sistema: str,
    esquema: dict | None = None,
    herramientas: list[dict] | None = None,
    max_tokens: int = 8000,
    pensar: str = "LOW",
) -> dict:
    config: dict = {
        "maxOutputTokens": max_tokens,
        "thinkingConfig": {"thinkingLevel": pensar},
        "mediaResolution": "MEDIA_RESOLUTION_LOW",
    }
    if esquema:
        config["responseMimeType"] = "application/json"
        config["responseJsonSchema"] = esquema
    cuerpo = {
        "systemInstruction": {"parts": [{"text": sistema}]},
        "contents": [{"role": "user", "parts": partes}],
        "generationConfig": config,
        "store": False,
    }
    if herramientas:
        cuerpo["tools"] = herramientas
    return cuerpo


def generar(key: str, partes: list[dict], *, modelos: tuple[str, ...] | None = None, timeout: float = 240, **kw) -> dict:
    """Run one prompt and return the first candidate, trying the next model if one is not available."""
    cuerpo = cuerpo_generar(partes, **kw)
    modelos = modelos or _modelos(MODELOS_TEXTO, "GEMINI_MODELO_TEXTO")
    ultimo: GeminiError | None = None
    for modelo in modelos:
        try:
            r = _llamar(f"{BASE}/v1beta/models/{modelo}:generateContent", key, cuerpo, timeout)
        except GeminiError as e:
            if e.tipo not in ("cuota", "servicio"):
                raise
            ultimo = e
            continue
        candidatos = r.get("candidates") or []
        if not candidatos:
            raise GeminiError("bloqueado", "Gemini se negó a analizar este contenido.")
        fin = candidatos[0].get("finishReason")
        if fin == "MAX_TOKENS":
            raise GeminiError("largo", "El video tiene demasiado contenido para analizarlo entero. Elige un tramo.")
        if fin in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII"):
            raise GeminiError("bloqueado", "Gemini se negó a analizar este contenido.")
        return candidatos[0]
    raise ultimo  # type: ignore[misc]


def texto(candidato: dict) -> str:
    partes = (candidato.get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in partes if not p.get("thought")).strip()


def generar_json(key: str, partes: list[dict], *, esquema: dict, **kw) -> dict:
    try:
        data = json.loads(texto(generar(key, partes, esquema=esquema, **kw)))
    except ValueError as e:
        raise GeminiError("respuesta", "Gemini devolvió una respuesta que no se pudo leer.") from e
    if not isinstance(data, dict):
        raise GeminiError("respuesta", "Gemini devolvió una respuesta que no se pudo leer.")
    return data


def modelos_video() -> tuple[str, ...]:
    return _modelos(MODELOS_VIDEO, "GEMINI_MODELO_VIDEO")


# ------------------------------------------------------------------ Decisions API

def decidir(key: str, entrada: str, preguntas: dict[str, dict], timeout: float = 60) -> dict[str, dict]:
    """Ask closed questions about `entrada`. Returns the answers keyed like `preguntas`."""
    r = _llamar(
        f"{BASE}/v1beta/decisions",
        key,
        {"model": MODELO_DECISION, "input": entrada, "questions": preguntas},
        timeout,
    )
    respuestas = r.get("answers")
    if not isinstance(respuestas, dict):
        raise GeminiError("respuesta", "Gemini devolvió una respuesta que no se pudo leer.")
    return respuestas


# ------------------------------------------------------------------ Files API

def subir_archivo(key: str, ruta: str | Path, mime: str, espera_max: float = 120) -> str:
    """Upload a file (deleted by Google after 48 hours) and return its URI once it is ready."""
    ruta = Path(ruta)
    tam = ruta.stat().st_size
    inicio = urllib.request.Request(
        f"{BASE}/upload/v1beta/files",
        data=json.dumps({"file": {"displayName": "video"}}).encode(),
        headers={
            **_headers(key),
            "Content-Type": "application/json",
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(tam),
            "X-Goog-Upload-Header-Content-Type": mime,
        },
    )
    try:
        with urllib.request.urlopen(inicio, context=_SSL_CTX, timeout=60) as r:
            destino = r.headers["X-Goog-Upload-URL"]
        with ruta.open("rb") as f:
            envio = urllib.request.Request(
                destino,
                data=f,
                headers={
                    "Content-Length": str(tam),
                    "X-Goog-Upload-Offset": "0",
                    "X-Goog-Upload-Command": "upload, finalize",
                },
            )
            with urllib.request.urlopen(envio, context=_SSL_CTX, timeout=300) as r:
                archivo = json.loads(r.read())["file"]
        limite = time.monotonic() + espera_max
        while archivo.get("state") == "PROCESSING" and time.monotonic() < limite:
            time.sleep(2)
            archivo = request_json(f"{BASE}/v1beta/{archivo['name']}", headers=_headers(key))
    except urllib.error.HTTPError as e:
        he = HttpError(e.code, e.read().decode("utf-8", "replace"))
        raise _traducir(he, he.json().get("error") or {}) from e
    except HttpError as e:
        raise _traducir(e, e.json().get("error") or {}) from e
    except (OSError, KeyError, ValueError) as e:
        raise GeminiError("servicio", "No se pudo subir el video a Gemini.") from e
    if archivo.get("state") != "ACTIVE":
        raise GeminiError("servicio", "Gemini no terminó de procesar el video.")
    return archivo["uri"]

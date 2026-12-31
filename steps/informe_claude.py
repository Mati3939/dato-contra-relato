"""Reports written by Claude from its own app, through the connector in web/conector.py.

Claude reads, searches and writes with the person's own Claude account. What it
hands over is not taken on trust: this module checks it with the same rules as
the Gemini path (quotes are on the page, figures are in the sources, domains are
official). Nothing is stored: the whole report travels inside its link, and it
is checked again every time the link is opened.
"""
from __future__ import annotations

import base64
import binascii
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .datos_oficiales import INDICADORES, serie_oficial
from .entender import a_segundos
from .evidencia import cifras_sin_respaldo, cita_en_pagina, dominio, es_oficial, url_segura
from .paginas import PaginaError, leer_pagina

VEREDICTOS = ("Exacto", "Parcialmente exacto", "Inexacto", "Ridículo", "Sin verificar")
MAX_AFIRMACIONES = 15
_MAX_ENLACE = 60_000
_MAX_DATOS = 400_000

Corto = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Largo = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)]
Indicador = Literal[tuple(INDICADORES)]


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Fuente(_Base):
    """Una página (url, titulo y cita) o una serie del Banco Mundial (indicador, pais y anio)."""

    url: Corto = Field("", description="Dirección de la página donde se leyó el dato.")
    titulo: Corto = Field("", description="Título de la página.")
    cita: Largo = Field("", description="Frase copiada tal cual de la página. En fuentes oficiales se busca en la página.")
    indicador: Indicador | None = Field(None, description="Solo para usar una serie del Banco Mundial en vez de una página.")
    pais: Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{3}$")] = Field("CHL", description="País de la serie, tres letras.")
    anio: int | None = Field(None, ge=1950, le=2100, description="Año de la serie.")


class Afirmacion(_Base):
    frase: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=600)] = Field(
        description="Lo que se dijo, con las palabras de quien lo dijo."
    )
    quien: Corto = Field("", description="Quién lo dijo, si se sabe.")
    minuto: Annotated[str, StringConstraints(pattern=r"^[0-9:]{0,8}$")] = Field("", description="Minuto del video, por ejemplo 12:40.")
    veredicto: Literal[VEREDICTOS] = Field(description="Sin verificar cuando las fuentes no alcanzan.")
    dato: Corto = Field("", description="Lo que dicen las fuentes, en una frase corta y con su cifra.")
    explicacion: Largo = Field(
        "", description="Dos o tres frases que comparan lo dicho con el dato, citando las fuentes con [1], [2]. Si queda sin verificar, por qué."
    )
    fuentes: list[Fuente] = Field(default_factory=list, max_length=4)


class Informe(_Base):
    titulo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)] = Field(
        description="De qué es: el discurso, la entrevista o la noticia."
    )
    origen: Corto = Field("", description="Dirección del video o de la noticia, si la persona la dio.")
    afirmaciones: list[Afirmacion] = Field(min_length=1, max_length=MAX_AFIRMACIONES)


# ------------------------------------------------------------------ checks

def _leer_fuentes(informe: Informe, dominios: list[str]) -> tuple[dict, dict]:
    """Everything the report leans on, read at once: ({url: text or None}, {(indicator, country, year): evidence})."""
    urls = {f.url for a in informe.afirmaciones for f in a.fuentes if not f.indicador and f.cita and es_oficial(f.url, dominios)}
    series = {(f.indicador, f.pais.upper(), f.anio) for a in informe.afirmaciones for f in a.fuentes if f.indicador}

    def pagina(url: str) -> str | None:
        try:
            return leer_pagina(url, dominios)[1]
        except PaginaError:
            return None

    with ThreadPoolExecutor(max_workers=8) as hilos:
        textos = hilos.map(pagina, urls)
        datos = hilos.map(lambda s: serie_oficial(*s), series)
        return dict(zip(urls, textos)), dict(zip(series, datos))


def _evidencia(f: Fuente, paginas: dict, series: dict, dominios: list[str], hoy: str) -> tuple[dict | None, str]:
    """(source as the rest of the app expects it, problem found)."""
    if f.indicador:
        serie = series.get((f.indicador, f.pais.upper(), f.anio))
        return (serie, "") if serie else (None, f"el Banco Mundial no respondió o no tiene la serie «{f.indicador}» de {f.pais.upper()}")
    url = url_segura(f.url)
    if not url:
        return None, "una fuente no tiene una dirección válida"
    oficial = es_oficial(url, dominios)
    texto = paginas.get(f.url)
    if f.cita and texto is not None and not cita_en_pagina(f.cita, texto):
        return None, f"la cita «{f.cita[:80]}» no aparece en {dominio(url)}"
    return {
        "title": f.titulo or url,
        "url": url,
        "retrieved_date": hoy if texto is not None else "",
        "excerpt": f.cita,
        "data_point": "",
        "source_tier": "official_allowlist" if oficial else "open_web",
        "tipo": "pagina",
        "literal": bool(f.cita) and texto is not None,
    }, ""


def revisar(informe: Informe, dominios: list[str]) -> tuple[list[dict], list[str]]:
    """(claims in the shape of the pipelines, problems found).

    A claim with a problem is returned as unverified, so a report opened from a
    link can never show as checked something that is not.
    """
    hoy = date.today().isoformat()
    paginas, series = _leer_fuentes(informe, dominios)
    salida, problemas = [], []
    for n, a in enumerate(informe.afirmaciones, 1):
        fuentes, fallas = [], []
        for f in a.fuentes:
            ev, falla = _evidencia(f, paginas, series, dominios, hoy)
            if ev:
                fuentes.append(ev)
            if falla:
                fallas.append(falla)
        if a.veredicto != "Sin verificar":
            if not a.fuentes:
                fallas.append("tiene veredicto pero ninguna fuente")
            if not a.dato or not a.explicacion:
                fallas.append("le falta el dato o la explicación")
            respaldo = [a.frase, hoy, *(f["excerpt"] for f in fuentes), *(f["data_point"] for f in fuentes), *(f["title"] for f in fuentes)]
            sobran = cifras_sin_respaldo(f"{a.dato} {a.explicacion}", respaldo)
            if sobran and not fallas:
                fallas.append(f"usa cifras que no están en las citas: {', '.join(dict.fromkeys(sobran))}")
        base = {"id": f"c{n}", "claim": a.frase, "speaker": a.quien or None, "t_start": a_segundos(a.minuto) if a.minuto else None}
        if fallas or a.veredicto == "Sin verificar":
            problemas += [f"Afirmación {n}: {x}." for x in fallas]
            motivo = "No se pudo comprobar con las fuentes que trae: " + "; ".join(fallas) + "." if fallas else a.explicacion
            salida.append({**base, "reason": motivo or "Las fuentes no alcanzan para confirmarla o desmentirla.", "sources": fuentes})
        else:
            salida.append({
                **base,
                "verdict": a.veredicto.replace("Ridículo", "Ridiculo"),
                "correction": a.explicacion,
                "sources": fuentes,
                "details": {"dato": a.dato},
            })
    return salida, problemas


# ------------------------------------------------------------------ the link

class EnlaceError(ValueError):
    pass


def empacar(informe: Informe) -> str:
    crudo = informe.model_dump_json(exclude_defaults=True).encode("utf-8")
    return base64.urlsafe_b64encode(zlib.compress(crudo, 9)).decode().rstrip("=")


def desempacar(texto: str) -> Informe:
    """The inverse. zlib carries a checksum, so a link that lost a letter is noticed."""
    try:
        if len(texto) > _MAX_ENLACE:
            raise ValueError
        comprimido = base64.b64decode(texto + "=" * (-len(texto) % 4), altchars=b"-_", validate=True)
        d = zlib.decompressobj()
        crudo = d.decompress(comprimido, _MAX_DATOS)
        if not d.eof:
            raise ValueError
        return Informe.model_validate_json(crudo)
    except (ValueError, binascii.Error, zlib.error, ValidationError) as e:
        raise EnlaceError("El enlace del informe está incompleto. Pide que te lo manden otra vez.") from e

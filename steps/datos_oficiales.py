"""Official series read straight from the World Bank API (open, no key needed).

A claim about unemployment or inflation is a number: comparing it with the
series itself beats finding a page that mentions it.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date

from .http_json import HttpError, request_json

_API = "https://api.worldbank.org/v2/country/{pais}/indicator/{codigo}?format=json&per_page=30&mrv=30"


@dataclass(frozen=True)
class Indicador:
    codigo: str
    nombre: str
    unidad: str
    decimales: int = 1
    nota: str = ""


# Keys are what the model may choose from, so each one has to explain itself.
INDICADORES: dict[str, Indicador] = {
    "desempleo": Indicador("SL.UEM.TOTL.NE.ZS", "Tasa de desempleo", "%", 1, "promedio del año, según la encuesta nacional"),
    "inflacion": Indicador("FP.CPI.TOTL.ZG", "Inflación", "%", 1, "promedio del año contra el año anterior; no es la variación de diciembre a diciembre"),
    "crecimiento_pib": Indicador("NY.GDP.MKTP.KD.ZG", "Crecimiento del PIB", "%", 1, "variación real anual"),
    "pib_per_capita_ppa": Indicador("NY.GDP.PCAP.PP.CD", "PIB por persona", "dólares PPA", 0, "a paridad de poder adquisitivo, precios corrientes"),
    "poblacion": Indicador("SP.POP.TOTL", "Población", "personas", 0, "estimación a mitad de año"),
    "esperanza_de_vida": Indicador("SP.DYN.LE00.IN", "Esperanza de vida al nacer", "años", 1),
    "mortalidad_infantil": Indicador("SP.DYN.IMRT.IN", "Mortalidad infantil", "por cada 1.000 nacidos vivos", 1),
    "pobreza_nacional": Indicador("SI.POV.NAHC", "Pobreza según la línea nacional", "%", 1),
    "gini": Indicador("SI.POV.GINI", "Índice de Gini", "puntos", 1, "0 es igualdad total y 100 desigualdad total"),
    "homicidios": Indicador("VC.IHR.PSRC.P5", "Homicidios intencionales", "por cada 100.000 habitantes", 1),
    "gasto_salud_pib": Indicador("SH.XPD.CHEX.GD.ZS", "Gasto en salud", "% del PIB", 1, "público y privado"),
    "gasto_publico_educacion_pib": Indicador("SE.XPD.TOTL.GD.ZS", "Gasto público en educación", "% del PIB", 1),
    "electricidad_renovable": Indicador("EG.ELC.RNEW.ZS", "Electricidad de fuentes renovables", "%", 1, "incluye hidroeléctrica"),
    "usuarios_internet": Indicador("IT.NET.USER.ZS", "Personas que usan internet", "%", 1),
}


def formato_cl(valor: float, decimales: int) -> str:
    """1234567.8 -> '1.234.567,8'"""
    return f"{valor:,.{decimales}f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


def _con_unidad(valor: float, ind: Indicador) -> str:
    sep = "\u00a0"
    return f"{formato_cl(valor, ind.decimales)}{sep}{ind.unidad}"


def leer_serie(respuesta) -> tuple[str, str, dict[int, float]]:
    """(iso2, country name, {year: value}) from the API answer. Empty when there is no data."""
    if not (isinstance(respuesta, list) and len(respuesta) > 1 and isinstance(respuesta[1], list)):
        return "", "", {}
    iso2, nombre, serie = "", "", {}
    for fila in respuesta[1]:
        if fila.get("value") is None or not str(fila.get("date", "")).isdigit():
            continue
        iso2, nombre = fila["country"]["id"], fila["country"]["value"]
        serie[int(fila["date"])] = float(fila["value"])
    return iso2, nombre, serie


def armar_evidencia(ind: Indicador, iso2: str, pais: str, serie: dict[int, float], anio: int | None, cifra: float | None) -> dict | None:
    if not serie:
        return None
    ultimo = max(serie)
    central = anio if anio in serie else ultimo
    anios = sorted(a for a in serie if central - 3 <= a <= central + 1)
    valores = "; ".join(f"{a}: {_con_unidad(serie[a], ind)}" for a in anios)
    texto = f"{ind.nombre} de {pais}. {valores}."
    if ind.nota:
        texto += f" Medición: {ind.nota}."
    if anio and anio not in serie:
        texto += f" Aún no hay dato para {anio}; el último es de {ultimo}."
    comparacion = ""
    if cifra is not None and anio in serie:
        dif = cifra - serie[anio]
        comparacion = (
            f"La afirmación dice {formato_cl(cifra, ind.decimales)} y la serie marca "
            f"{formato_cl(serie[anio], ind.decimales)} en {anio}: diferencia de {formato_cl(abs(dif), ind.decimales)}."
        )
    return {
        "title": f"{ind.nombre}, {pais}. Banco Mundial",
        "url": f"https://data.worldbank.org/indicator/{ind.codigo}?locations={iso2}",
        "retrieved_date": date.today().isoformat(),
        "excerpt": texto,
        "data_point": comparacion,
        "source_tier": "official_allowlist",
        "tipo": "serie",
        "literal": True,
    }


def serie_oficial(indicador: str | None, pais: str | None = "CHL", anio: int | None = None, cifra: float | None = None) -> dict | None:
    """Evidence for a claim about a known indicator, or None if it does not apply or cannot be read."""
    ind = INDICADORES.get(indicador or "")
    pais = (pais or "CHL").upper()
    if ind is None or not re.fullmatch(r"[A-Z]{3}", pais):
        return None
    for intento in range(3):  # this API fails now and then for no reason
        try:
            respuesta = request_json(_API.format(pais=pais, codigo=ind.codigo), timeout=15)
            break
        except (HttpError, OSError, ValueError):
            if intento == 2:
                return None
            time.sleep(1 + intento)
    iso2, nombre, serie = leer_serie(respuesta)
    return armar_evidencia(ind, iso2, nombre, serie, anio, cifra)

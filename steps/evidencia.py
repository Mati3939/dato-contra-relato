"""Checks on the evidence that do not depend on any model.

  - pasajes():              picks literal fragments of a page, so a quote can never be invented
  - cita_en_pagina():       whether a quote someone else picked is really on the page
  - cifras_sin_respaldo():  numbers in an explanation that no source contains
  - es_oficial():           whether a URL belongs to the allowlist in sources.json
"""
from __future__ import annotations

import ipaddress
import re
import unicodedata
from urllib.parse import urlparse

_VACIAS = set(
    "a al algo ante asi aun bajo cada como con contra cual cuando de del desde donde dos el ella ellos en entre era "
    "es esa ese eso esta este esto fue ha hace han hasta hay la las le les lo los mas me mi mucho muy no nos o para "
    "pero por porque que quien se ser si sido sin sobre son su sus tambien tan tiene todo un una uno y ya the of and "
    "in to for".split()
)


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.sub(r"\s+", " ", t).strip()


def _terminos(t: str) -> set[str]:
    return {p for p in re.findall(r"[a-z0-9]+", normalizar(t)) if len(p) > 2 and p not in _VACIAS}


# ------------------------------------------------------------------ domains

def url_segura(url: str | None) -> str:
    """Only http(s) links are ever shown: a source could carry a javascript: URL."""
    url = (url or "").strip()
    p = urlparse(url)
    return url if p.scheme in ("http", "https") and p.hostname else ""


def direccion_publica(host: str) -> bool:
    """False for localhost, private networks and bare IPs, so a pasted link cannot reach inside the server's network."""
    host = host.strip("[]").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")) or "." not in host:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # "2130706433" and "0x7f.1" are also ways of writing an IP
        return bool(re.fullmatch(r"[a-z][a-z0-9-]*", host.rsplit(".", 1)[-1]))
    return False


def dominio(url: str | None) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def es_oficial(url: str, dominios: list[str]) -> bool:
    host = dominio(url)
    return any(host == d or host.endswith("." + d) for d in (x.lower().removeprefix("www.") for x in dominios))


# ------------------------------------------------------------------ passages

def _limpiar_pagina(texto: str) -> str:
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", texto or "")          # images
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                  # links keep their text
    t = re.sub(r"[ \t]*[|#*_`>]+[ \t]*", " ", t)                    # tables and marks
    return re.sub(r"[ \t\u00a0]+", " ", t)


def _frases(texto: str) -> list[tuple[str, bool]]:
    """Sentences of the page, each with whether it directly follows the previous one."""
    frases: list[tuple[str, bool]] = []
    for linea in _limpiar_pagina(texto).splitlines():
        seguida = False
        for f in re.split(r"(?<=[.!?;])\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"“(0-9])", linea.strip()):
            f = f.strip()
            if len(f) >= 25:
                frases.append((f[:600], seguida))
                seguida = len(f) <= 600
            else:
                seguida = False
    return frases


def pasajes(texto: str, consulta: str, n: int = 2, largo: int = 420) -> list[str]:
    """The `n` fragments of `texto` closest to `consulta`, copied literally.

    Score: shared words, rarer ones counting more, plus a bonus for sharing or
    having figures, because most claims are about a number.
    """
    partes = _frases(texto)
    frases = [f for f, _ in partes]
    buscados = _terminos(consulta)
    if not frases or not buscados:
        return []
    por_frase = [_terminos(f) for f in frases]
    frecuencia = {t: sum(t in fs for fs in por_frase) for t in buscados}
    cifras = _cifras(consulta)

    def puntaje(i: int) -> float:
        comunes = buscados & por_frase[i]
        if not comunes:
            return 0.0
        s = sum(1 / (1 + frecuencia[t] / len(frases) * 10) for t in comunes)
        propias = _cifras(frases[i])
        if propias:
            s += 0.4
        if any(_coincide(c, p) for c in cifras for p in propias):
            s += 0.8
        return s

    orden = sorted(range(len(frases)), key=lambda i: (-puntaje(i), i))
    elegidos: list[str] = []
    usadas: set[int] = set()
    minimo = 0.8 if len(buscados) > 2 else 0.4
    for i in orden:
        if len(elegidos) == n or puntaje(i) < minimo:
            break
        if i in usadas:
            continue
        fragmento, j = frases[i], i + 1
        usadas.add(i)
        # A short sentence rarely explains itself: add what follows it on the page.
        while j < len(frases) and j not in usadas and len(fragmento) + len(frases[j]) + 1 <= largo:
            fragmento += (" " if partes[j][1] else " […] ") + frases[j]
            usadas.add(j)
            j += 1
        elegidos.append(fragmento)
    return elegidos


def cita_en_pagina(cita: str, texto: str) -> bool:
    """Whether `cita` is written in the page. Accents, case, spaces and kinds of quotation marks do not count."""

    def plano(t: str) -> str:
        t = re.sub(r"[«»“”„\"'‘’`]", "", _limpiar_pagina(t))
        return normalizar(re.sub(r"[‐-―−]", "-", t))

    pagina = plano(texto)
    partes = [plano(p).strip(" .…") for p in re.split(r"\[(?:…|\.\.\.)\]", cita)]
    partes = [p for p in partes if p]
    return sum(map(len, partes)) >= 15 and all(p in pagina for p in partes)


# ------------------------------------------------------------------ figures

_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _valores(crudo: str) -> list[tuple[float, int]]:
    """Readings of a written number as (value, decimals). '1.234' is ambiguous, so it gives two."""
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", crudo):
        entero, _, dec = crudo.partition(",")
        lecturas = [(float(entero.replace(".", "") + ("." + dec if dec else "")), len(dec))]
        if crudo.count(".") == 1 and not dec:
            lecturas.append((float(crudo), 3))
        return lecturas
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", crudo):
        entero, _, dec = crudo.partition(".")
        lecturas = [(float(entero.replace(",", "") + ("." + dec if dec else "")), len(dec))]
        if crudo.count(",") == 1 and not dec:
            lecturas.append((float(crudo.replace(",", ".")), 3))
        return lecturas
    if re.fullmatch(r"\d+[.,]\d+", crudo):
        return [(float(crudo.replace(",", ".")), len(re.split(r"[.,]", crudo)[1]))]
    if crudo.isdigit():
        return [(float(crudo), 0)]
    return []  # dates such as 12.03.2024, versions, law articles


def _cifras(t: str) -> list[str]:
    return _NUM.findall(re.sub(r"\[\d+\]", " ", t or ""))


def _coincide(a: str, b: str) -> bool:
    """`a` is the same number as `b`, or `b` rounded."""
    return any(
        abs(va - vb) < 1e-9 or (da < db and abs(round(vb, da) - va) < 1e-9)
        for va, da in _valores(a)
        for vb, db in _valores(b)
    )


def cifras_sin_respaldo(texto: str, fuentes: list[str]) -> list[str]:
    """Figures written in `texto` that appear in none of `fuentes`, not even rounded."""
    disponibles = [c for f in fuentes for c in _cifras(f)]
    return [c for c in _cifras(texto) if not any(c == d or _coincide(c, d) for d in disponibles)]

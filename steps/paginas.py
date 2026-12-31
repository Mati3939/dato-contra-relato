"""Reads a page of an official source, to copy its words or to check a quote against it.

Only the domains in sources.json can be read, redirects included: this runs on
a public server and must not become a way to open any address from it.
"""
from __future__ import annotations

import http.client
import re
import ssl
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urlparse

from .evidencia import direccion_publica, es_oficial

_MAX_BYTES = 3_000_000
_MAX_TEXTO = 400_000
_VIGENCIA = 600  # seconds: a report is checked right after reading its sources
_CABEZA = {"User-Agent": "Mozilla/5.0 (compatible; DatoContraRelato/1.0)", "Accept": "text/html,text/plain;q=0.9"}
_FUERA = {"script", "style", "noscript", "template", "svg", "head"}
_BLOQUES = set("p div section article li ul ol table tr h1 h2 h3 h4 h5 h6 br blockquote header footer nav main dd dt figcaption".split())


class PaginaError(Exception):
    """The message is written for a person."""


def permitida(url: str, dominios: list[str]) -> bool:
    p = urlparse(url or "")
    try:
        puerto = p.port
    except ValueError:
        return False
    return (
        p.scheme in ("http", "https")
        and puerto in (None, 80, 443)
        and p.username is None
        and direccion_publica(p.hostname or "")
        and es_oficial(url, dominios)
    )


class _SoloOficiales(urllib.request.HTTPRedirectHandler):
    def __init__(self, dominios: list[str]):
        self.dominios = dominios

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not permitida(newurl, self.dominios):
            raise PaginaError("La página lleva a un sitio que no está en la lista de fuentes oficiales.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _abrir(url: str, dominios: list[str], timeout: float = 12) -> tuple[str, bytes]:
    """(content type, body) of an allowed page."""
    abridor = urllib.request.build_opener(
        _SoloOficiales(dominios), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    with abridor.open(urllib.request.Request(url, headers=_CABEZA), timeout=timeout) as r:
        return r.headers.get("Content-Type", ""), r.read(_MAX_BYTES)


class _Texto(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.titulo = ""
        self._fuera = 0
        self._en_titulo = False

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.titulo:
            self._en_titulo = True
        if tag == "body":
            self._fuera = 0  # a <head> that was never closed must not hide the page
        elif tag in _FUERA:
            self._fuera += 1
        elif tag in _BLOQUES:
            self.partes.append("\n")
        elif tag in ("td", "th"):
            self.partes.append(" ")

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOQUES:
            self.partes.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._en_titulo = False
        if tag in _FUERA:
            self._fuera = max(0, self._fuera - 1)
        elif tag in _BLOQUES:
            self.partes.append("\n")

    def handle_data(self, data):
        if self._en_titulo:
            self.titulo += data
        elif not self._fuera:
            # A line break inside the HTML is only a space for the reader.
            self.partes.append(re.sub(r"\s+", " ", data))


def a_texto(html: str) -> tuple[str, str]:
    """(title, readable text) of an HTML page."""
    p = _Texto()
    p.feed(html)
    p.close()
    lineas = (re.sub(r"[ \t\u00a0]+", " ", l).strip() for l in "".join(p.partes).splitlines())
    return re.sub(r"\s+", " ", p.titulo).strip(), "\n".join(l for l in lineas if l)[:_MAX_TEXTO]


def _decodificar(tipo: str, cuerpo: bytes) -> str:
    m = re.search(r"charset=[\"']?([\w-]+)", tipo, re.I) or re.search(rb"charset=[\"']?([\w-]+)", cuerpo[:2048], re.I)
    declarado = (m.group(1).decode() if isinstance(m.group(1), bytes) else m.group(1)) if m else "utf-8"
    for c in (declarado, "utf-8"):
        try:
            return cuerpo.decode(c)
        except (LookupError, UnicodeDecodeError):
            continue
    return cuerpo.decode("latin-1")


_leidas: dict[str, tuple[float, tuple[str, str]]] = {}


def leer_pagina(url: str, dominios: list[str]) -> tuple[str, str]:
    """(title, text). Raises PaginaError when it cannot be read or is not official."""
    if not permitida(url, dominios):
        raise PaginaError("Esa dirección no está en la lista de fuentes oficiales.")
    guardada = _leidas.get(url)
    if guardada and time.monotonic() - guardada[0] < _VIGENCIA:
        return guardada[1]
    try:
        tipo, cuerpo = _abrir(url, dominios)
    except urllib.error.HTTPError as e:
        raise PaginaError(f"La página respondió con un error ({e.code}).") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise PaginaError("La página no respondió.") from e
    if "html" not in tipo.lower() and "text/plain" not in tipo.lower():
        raise PaginaError("No es una página de texto (puede ser un PDF o una planilla), así que aquí no se puede leer.")
    texto = _decodificar(tipo, cuerpo)
    titulo, texto = a_texto(texto) if "html" in tipo.lower() else ("", texto[:_MAX_TEXTO])
    if len(texto) < 200:
        raise PaginaError("La página arma su contenido al abrirla en un navegador, así que aquí llega vacía.")
    if len(_leidas) >= 64:
        _leidas.pop(next(iter(_leidas)))
    _leidas[url] = (time.monotonic(), (titulo, texto))
    return titulo, texto

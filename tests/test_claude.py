"""The connector for Claude: what it reads, what it refuses to believe and how a report travels."""
import base64
import json
import zlib

import pytest
from fastapi.testclient import TestClient

import steps.informe_claude as ic
import steps.paginas as paginas
import web.db as db
from steps.evidencia import cita_en_pagina
from steps.informe_claude import EnlaceError, Informe, desempacar, empacar

LEY = "https://www.mintrab.gob.cl/40horas/"
FRASE_LEY = "La jornada baja a 42 horas al tercer año y a 40 horas al quinto año"
HTML = f"""<!doctype html><html><head><title>Ley de 40&nbsp;horas</title><style>p{{}}</style><script>var x="42 horas inventadas por un script";</script></head>
<body><nav>Inicio</nav><h1>La ley</h1><p>{FRASE_LEY.replace("tercer", "<b>tercer</b>")}.</p><p>{"Más texto del ministerio sobre la implementación gradual. " * 5}</p></body></html>"""
SERIE = {"title": "Inflación, Chile. Banco Mundial", "url": "https://data.worldbank.org/indicator/X?locations=CL", "retrieved_date": "2026-12-31",
         "excerpt": "Inflación de Chile. 2024: 4,3 %.", "data_point": "", "source_tier": "official_allowlist", "tipo": "serie", "literal": True}


def informe(**cambios) -> dict:
    a = {
        "frase": "En Chile ya se trabajan cuarenta horas",
        "quien": "Candidata",
        "minuto": "1:05",
        "veredicto": "Parcialmente exacto",
        "dato": "El límite es de 42 horas y llega a 40 al quinto año.",
        "explicacion": "La ley existe, pero rige por etapas [1].",
        "fuentes": [{"url": LEY, "titulo": "Ley de 40 horas", "cita": FRASE_LEY}],
        **cambios,
    }
    return {"titulo": "Discurso de prueba", "afirmaciones": [a]}


@pytest.fixture
def red(monkeypatch):
    sitio = {LEY: ("text/html; charset=utf-8", HTML.encode())}
    pedidas = []

    def abrir(url, dominios, timeout=12):
        pedidas.append(url)
        if url not in sitio:
            raise OSError
        return sitio[url]

    monkeypatch.setattr(paginas, "_abrir", abrir)
    monkeypatch.setattr(ic, "serie_oficial", lambda ind, pais, anio: SERIE if (ind, pais, anio) == ("inflacion", "CHL", 2024) else None)
    sitio["pedidas"] = pedidas
    return sitio


@pytest.fixture
def cliente(tmp_path, monkeypatch, red):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_engine", None)
    from web.app import create_app

    with TestClient(create_app(), base_url="https://dato.example") as c:
        yield c


def rpc(cliente, metodo, params=None, **cabezas):
    r = cliente.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": metodo, "params": params or {}},
        headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25", **cabezas},
    )
    assert r.status_code == 200, r.text
    return r.json()["result"]


def llamar(cliente, nombre, **argumentos):
    r = rpc(cliente, "tools/call", {"name": nombre, "arguments": argumentos})
    return r, "".join(c.get("text", "") for c in r["content"])


# ---------------------------------------------------------------- reading official pages

@pytest.mark.parametrize("url", [
    "https://evil.com/", "https://bcn.cl.evil.com/", "http://127.0.0.1/", "https://ine.gob.cl:8443/x", "file:///etc/passwd",
    "https://u:p@ine.gob.cl/", "http://169.254.169.254/latest", "https://evil.com/?ine.gob.cl", "https://ine.gob.cl:x/", "",
])
def test_solo_abre_fuentes_oficiales(url, red):
    with pytest.raises(paginas.PaginaError):
        paginas.leer_pagina(url, ["ine.gob.cl", "bcn.cl"])
    assert red["pedidas"] == []


def test_una_redireccion_no_saca_de_las_fuentes_oficiales():
    h = paginas._SoloOficiales(["ine.gob.cl"])
    req = paginas.urllib.request.Request("https://ine.gob.cl/a")
    assert h.redirect_request(req, None, 302, "", {}, "https://www.ine.gob.cl/b").full_url == "https://www.ine.gob.cl/b"
    for destino in ("http://169.254.169.254/", "https://evil.com/", "http://localhost:8000/"):
        with pytest.raises(paginas.PaginaError):
            h.redirect_request(req, None, 302, "", {}, destino)


def test_texto_de_la_pagina(red):
    titulo, texto = paginas.leer_pagina(LEY, ["mintrab.gob.cl"])
    assert titulo == "Ley de 40 horas" and "inventadas" not in texto and "p{}" not in texto
    assert cita_en_pagina(FRASE_LEY, texto)
    paginas.leer_pagina(LEY, ["mintrab.gob.cl"])
    assert red["pedidas"] == [LEY]  # the second time it is remembered


def test_paginas_que_no_se_pueden_leer(red):
    for tipo, cuerpo in (("application/pdf", b"%PDF" * 200), ("text/html", b"<div id=app></div>")):
        red[LEY] = (tipo, cuerpo)
        with pytest.raises(paginas.PaginaError):
            paginas.leer_pagina(LEY, ["mintrab.gob.cl"])


@pytest.mark.parametrize("cita,esta", [
    ("la jornada BAJA a 42 horas al tercer ano", True),
    ("«La jornada baja a 42 horas» […] «a 40 horas al quinto año.»", True),
    ("La jornada baja a 45 horas al tercer año", False),
    ("42 horas", False),  # too short to prove anything
    ("[…]", False),
])
def test_cita_en_pagina(cita, esta):
    assert cita_en_pagina(cita, f"Aviso.\n{FRASE_LEY}. Fin.") is esta


# ---------------------------------------------------------------- the report is checked

def revisar(**cambios):
    return ic.revisar(Informe.model_validate(informe(**cambios)), ["mintrab.gob.cl", "data.worldbank.org"])


def test_informe_correcto(red):
    [a], problemas = revisar()
    assert not problemas and a["verdict"] == "Parcialmente exacto" and a["t_start"] == 65
    assert a["sources"][0]["literal"] and a["sources"][0]["source_tier"] == "official_allowlist"


@pytest.mark.parametrize("cambios,falla", [
    ({"fuentes": [{"url": LEY, "titulo": "Ley", "cita": "La jornada baja a 40 horas de inmediato para todos"}]}, "no aparece"),
    ({"dato": "El límite es de 44 horas."}, "44"),
    ({"fuentes": []}, "ninguna fuente"),
    ({"dato": ""}, "le falta el dato"),
    ({"fuentes": [{"url": "javascript:alert(1)", "titulo": "x", "cita": "42 40"}]}, "dirección válida"),
    ({"fuentes": [{"indicador": "gini", "anio": 1999}]}, "Banco Mundial"),
])
def test_lo_que_no_calza_queda_sin_verificar(red, cambios, falla):
    [a], problemas = revisar(**cambios)
    assert "verdict" not in a and any(falla in p for p in problemas) and falla in a["reason"]


def test_serie_y_fuentes_que_no_se_pueden_comprobar(red):
    [a], problemas = revisar(dato="Fue de 4,3 %.", explicacion="Calza con la serie [1].", fuentes=[{"indicador": "inflacion", "anio": 2024}])
    assert not problemas and a["sources"] == [SERIE]
    # A newspaper, or an official page that does not answer: the quote stays, without claiming it was checked.
    for url, nivel in (("https://diario.example/n", "open_web"), ("https://mintrab.gob.cl/caida", "official_allowlist")):
        [a], problemas = revisar(fuentes=[{"url": url, "titulo": "Nota", "cita": FRASE_LEY}])
        assert not problemas and a["sources"][0]["source_tier"] == nivel and not a["sources"][0]["literal"]


# ---------------------------------------------------------------- the link

def test_enlace_ida_y_vuelta():
    i = Informe.model_validate(informe())
    texto = empacar(i)
    assert desempacar(texto) == i and len(texto) < 900
    bomba = base64.urlsafe_b64encode(zlib.compress(b" " * 5_000_000)).decode()
    for malo in ("", "abc", texto[:-5], texto[:40] + "A" + texto[41:], "x" * 70_000, bomba, "ñandú"):
        with pytest.raises(EnlaceError):
            desempacar(malo)


def test_abrir_un_enlace_vuelve_a_comprobar(cliente):
    datos = empacar(Informe.model_validate(informe()))
    r = cliente.post("/api/informe", json={"datos": datos}).json()
    assert "Parcialmente exacto" in r["cuerpo"] and "Cita copiada de la página" in r["cuerpo"] and "<script" not in r["informe"]
    falso = informe(frase="Hola <img src=x onerror=alert(1)>", fuentes=[{"url": LEY, "titulo": "Ley", "cita": "Esto nunca lo dijo el ministerio"}])
    r = cliente.post("/api/informe", json={"datos": empacar(Informe.model_validate(falso))}).json()
    assert "Sin verificar" in r["cuerpo"] and "no aparece" in r["cuerpo"] and "<img" not in r["cuerpo"] + r["informe"]
    assert cliente.post("/api/informe", json={"datos": datos[:-3]}).status_code == 400
    assert cliente.get("/informe").status_code == 200


# ---------------------------------------------------------------- the connector

def test_lo_que_ve_claude(cliente):
    r = rpc(cliente, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert r["protocolVersion"] == "2025-11-25" and "Trata igual a todos los sectores" in r["instructions"]
    tools = {t["name"]: t for t in rpc(cliente, "tools/list")["tools"]}
    assert set(tools) == {"fuentes_oficiales", "serie_oficial", "leer_fuente", "crear_informe"}
    assert all(t["annotations"]["readOnlyHint"] and t["description"] for t in tools.values())
    uri = tools["crear_informe"]["_meta"]["ui"]["resourceUri"]
    [vista] = rpc(cliente, "resources/read", {"uri": uri})["contents"]
    assert vista["mimeType"] == "text/html;profile=mcp-app" and "ui/initialize" in vista["text"] and "http" not in vista["text"].split("<body>")[0]


def test_leer_y_crear(cliente):
    _, texto = llamar(cliente, "fuentes_oficiales")
    assert "ine.gob.cl" in texto and "inflacion" in texto
    _, texto = llamar(cliente, "leer_fuente", url=LEY, sobre="jornada de 42 horas")
    assert FRASE_LEY in texto
    r, texto = llamar(cliente, "leer_fuente", url="https://evil.com/", sobre="jornada")
    assert r["isError"] and "fuentes oficiales" in texto

    r, texto = llamar(cliente, "crear_informe", informe=informe(dato="Son 44 horas."))
    assert r["isError"] and "44" in texto and "structuredContent" not in r

    r, texto = llamar(cliente, "crear_informe", informe=informe(quien="<script>alert(1)</script>"))
    datos = r["structuredContent"]
    assert not r.get("isError") and "1 parcialmente exacta" in texto and "<script" not in datos["html"]
    assert datos["enlace"].startswith("https://dato.example/informe#") and datos["enlace"] in texto
    assert desempacar(datos["enlace"].split("#")[1]).titulo == "Discurso de prueba"


def test_protocolo_nuevo_sin_saludo(cliente):
    """MCP 2026-07-28 drops the opening handshake: every request says who it is."""
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
    cab = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    assert len(rpc(cliente, "tools/list", {"_meta": meta}, **cab)["tools"]) == 4


def test_otra_pagina_web_no_puede_usarlo(cliente):
    cuerpo = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    cab = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    assert cliente.post("/mcp", content=cuerpo, headers={**cab, "Origin": "https://evil.com"}).status_code == 403
    assert cliente.post("/mcp", content=cuerpo, headers={**cab, "Origin": "https://claude.ai"}).status_code == 200


def test_direccion_del_conector_en_la_portada(cliente, monkeypatch):
    from steps.vista import entorno

    assert "/mcp" not in cliente.get("/").text  # on a personal computer Claude could not reach it
    monkeypatch.setitem(entorno().globals, "nube", True)
    assert 'data-copiar="https://dato.example/mcp"' in cliente.get("/").text
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "publicada.example")
    assert 'data-copiar="https://publicada.example/mcp"' in cliente.get("/").text

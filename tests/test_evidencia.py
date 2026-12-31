import pytest

from steps.evidencia import cifras_sin_respaldo, direccion_publica, es_oficial, pasajes, url_segura

PAGINA = """
# Boletín de empleo
![logo](https://x.cl/logo.png)
Inicio | Prensa | Contacto

La tasa de desocupación nacional fue de 8,7% en el trimestre móvil septiembre-noviembre de 2025.
El resultado significó un aumento de 0,2 puntos porcentuales en doce meses.
La tasa de informalidad alcanzó 26,5%. El sector construcción creció 3,1% en el período analizado por el instituto.
"""


def test_el_pasaje_es_texto_de_la_pagina():
    citas = pasajes(PAGINA, "el desempleo está en 8,7 por ciento, tasa de desocupación", n=1)
    assert citas and citas[0].startswith("La tasa de desocupación nacional fue de 8,7%")
    for trozo in citas[0].split(" […] "):
        assert trozo in " ".join(PAGINA.split())


def test_sin_relacion_no_hay_pasaje():
    assert pasajes(PAGINA, "votación del Senado por el litio", n=2) == []
    assert pasajes("", "desempleo") == []


@pytest.mark.parametrize(
    "texto, fuente, sobran",
    [
        ("Fue de 8,7 % en 2024", "2024: 8,718", []),
        ("Fue de 8.7 % en 2024", "2024: 8,7 %", []),
        ("Son 20 millones", "20", []),
        ("Hay 19.764.771 personas", "19764771 personas", []),
        ("Subió 1.234 casos", "1234 casos", []),
        ("Fue de 9,1 %", "2024: 8,7 %", ["9,1"]),
        ("Fue de 8,71 %", "2024: 8,7 %", ["8,71"]),  # more precise than the source is invented
        ("Según la fuente [2], fue de 8,7 %", "8,7 %", []),
        ("El artículo 12.3.4", "artículo 12.3.4", []),
    ],
)
def test_cifras_sin_respaldo(texto, fuente, sobran):
    assert cifras_sin_respaldo(texto, [fuente]) == sobran


def test_dominios_oficiales():
    d = ["bcn.cl", "www.who.int"]
    assert es_oficial("https://www.bcn.cl/leychile/navegar?idNorma=1", d)
    assert es_oficial("https://obtienearchivo.bcn.cl/x", d)
    assert es_oficial("https://who.int/es", d)
    assert not es_oficial("https://falsobcn.cl/", d)
    assert not es_oficial("https://bcn.cl.estafa.com/", d)


def test_urls_que_no_se_muestran():
    assert url_segura("javascript:alert(1)") == ""
    assert url_segura("https://ine.gob.cl/a") == "https://ine.gob.cl/a"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "169.254.169.254", "[::1]", "2130706433", "0x7f.1", "servidor", "db.internal"])
def test_direcciones_internas(host):
    assert not direccion_publica(host)
    assert direccion_publica("www.youtube.com")

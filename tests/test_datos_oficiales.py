"""The World Bank answer below is a real one, trimmed (read on 2026-10-15)."""
import steps.datos_oficiales as d

FILAS = {"2025": 4.21294031801535, "2024": 4.29764313218819, "2023": 7.58167483870087, "2022": 11.6438668448741, "2021": None}
RESPUESTA = [
    {"page": 1, "pages": 1, "per_page": 50, "total": 5, "sourceid": "2", "lastupdated": "2026-10-08"},
    [
        {
            "indicator": {"id": "FP.CPI.TOTL.ZG", "value": "Inflation, consumer prices (annual %)"},
            "country": {"id": "CL", "value": "Chile"},
            "countryiso3code": "CHL",
            "date": a,
            "value": v,
        }
        for a, v in FILAS.items()
    ],
]


def test_evidencia_con_comparacion(monkeypatch):
    monkeypatch.setattr(d, "request_json", lambda url, **k: RESPUESTA)
    e = d.serie_oficial("inflacion", "CHL", 2022, 30)
    assert "2022: 11,6\u00a0%" in e["excerpt"] and "no es la variación de diciembre a diciembre" in e["excerpt"]
    assert e["data_point"] == "La afirmación dice 30,0 y la serie marca 11,6 en 2022: diferencia de 18,4."
    assert e["url"] == "https://data.worldbank.org/indicator/FP.CPI.TOTL.ZG?locations=CL"


def test_anio_sin_dato_lo_dice(monkeypatch):
    monkeypatch.setattr(d, "request_json", lambda url, **k: RESPUESTA)
    e = d.serie_oficial("inflacion", "CHL", 2026, 4)
    assert "Aún no hay dato para 2026; el último es de 2025" in e["excerpt"] and e["data_point"] == ""


def test_cuando_no_aplica_o_falla(monkeypatch):
    assert d.serie_oficial("ninguno") is None
    assert d.serie_oficial("inflacion", "../x") is None
    monkeypatch.setattr(d, "request_json", lambda url, **k: [{"message": [{"id": "120"}]}])
    assert d.serie_oficial("inflacion") is None

    def caida(url, **k):
        raise OSError

    monkeypatch.setattr(d, "request_json", caida)
    assert d.serie_oficial("inflacion") is None


def test_formato():
    assert d.formato_cl(19764771, 0) == "19.764.771"
    assert d.formato_cl(1234.56, 1) == "1.234,6"

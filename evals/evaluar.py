"""How many verdicts are right, measured with your own keys (free quota).

Each template in afirmaciones.json becomes two claims: one with the real figure
of the World Bank series and one with a figure 60 % higher. The right answer
comes from the series, so no model grades another model. The series itself is
hidden from half of the runs, to measure the web search too.

    python evals/evaluar.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from dotenv import load_dotenv  # noqa: E402

from steps import datos_oficiales as d  # noqa: E402
from steps.claves import Claves  # noqa: E402
from steps.contraste import contrastar  # noqa: E402
from steps.rutas import load_sources  # noqa: E402

CORRECTOS = {"cierta": {"Exacto"}, "falsa": {"Inexacto", "Ridiculo"}}


def casos() -> list[tuple[str, dict]]:
    salida = []
    for p in json.loads((Path(__file__).parent / "afirmaciones.json").read_text(encoding="utf-8")):
        ind = d.INDICADORES[p["indicador"]]
        _, _, serie = d.leer_serie(d.request_json(d._API.format(pais="CHL", codigo=ind.codigo), timeout=20))
        if p["anio"] not in serie:
            print(f"sin dato: {p['indicador']} {p['anio']}")
            continue
        real = serie[p["anio"]]
        for clase, valor in (("cierta", real), ("falsa", real * 1.6)):
            texto = p["plantilla"].format(v=d.formato_cl(valor, 1))
            for con_serie in (True, False):
                salida.append(
                    (
                        clase,
                        {
                            "id": f"e{len(salida) + 1}",
                            "claim": texto,
                            "busquedas": [f"{ind.nombre} Chile {p['anio']}"],
                            "indicador": p["indicador"] if con_serie else None,
                            "pais": "CHL",
                            "anio": p["anio"],
                            "cifra": round(valor, 1),
                            "claim_type": "estadistica",
                        },
                    )
                )
    return salida


def main() -> int:
    load_dotenv(RAIZ / ".env")
    claves = Claves.desde_entorno()
    if not claves.gemini:
        print("Falta GEMINI_API_KEY en .env")
        return 1
    dominios = [s["domain"] for s in load_sources()]
    cuenta: Counter = Counter()
    for clase, claim in casos():
        r = contrastar(claves, claim, dominios, date.today().isoformat())
        if r["research"].get("_error"):
            print(f"se detuvo: {r['research']['search_summary']}")
            return 1
        veredicto = r["verdict"]["verdict"] if r["verdict"] else "Sin verificar"
        nota = "sin veredicto" if not r["verdict"] else "acierto" if veredicto in CORRECTOS[clase] else "ERROR"
        modo = "serie" if claim["indicador"] else "web"
        cuenta[modo, nota] += 1
        print(f"{nota:14} {modo:6} {clase:7} {veredicto:20} {claim['claim']}")
    for modo in ("serie", "web"):
        con = cuenta[modo, "acierto"] + cuenta[modo, "ERROR"]
        print(f"{modo}: {cuenta[modo, 'acierto']} de {con} veredictos correctos, {cuenta[modo, 'sin veredicto']} sin veredicto")
    return 0


if __name__ == "__main__":
    sys.exit(main())

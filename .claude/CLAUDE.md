# DatoContraRelato
Compara lo que se dice en un video con fuentes oficiales. Tiene dos caminos que emiten los mismos eventos:
- **Gratis (por defecto):** Gemini ve el video por su link, Tavily busca en `sources.json`, el Banco Mundial da las series y la Decisions API de Gemini reparte las probabilidades del veredicto.
- **Original (hackathon):** Whisper local + Claude o MiniMax. Requiere `requirements-local.txt`.

## Archivos
```
gemini_pipeline.py        camino gratis (4 pasos)
pipeline.py               elige camino en stream_pipeline(); contiene el original (7 pasos)
live_pipeline.py          vivo: fragmentos de 45 s con Gemini, o Whisper + Claude
steps/entender.py         video o audio -> afirmaciones (una llamada)
steps/contraste.py        afirmación -> evidencia -> veredicto -> texto
steps/evidencia.py        sin IA: pasajes literales, cifras sin respaldo, dominios
steps/datos_oficiales.py  INDICADORES y API del Banco Mundial
steps/buscador.py         Tavily y Fact Check Tools
steps/gemini_client.py    generateContent, Decisions y Files; reintentos y errores en español
steps/claves.py           claves por análisis: viajan como argumento, nunca por os.environ
steps/vista.py            datos listos para mostrar; los usan páginas, vivo e informe
steps/paginas.py          abre páginas, solo de sources.json (también en redirecciones)
steps/informe_claude.py   informe que arma Claude: revisar(), empacar() y desempacar() el enlace
web/conector.py           servidor MCP en /mcp, sin sesión y sin guardar nada
web/jobs.py               corre el pipeline y deja cada evento listo para el navegador
web/templates/partials/   afirmacion.html y saltada.html: única definición de la tarjeta
web/static/app.js         sin librerías; lee NDJSON y retoma si se corta la conexión
app.py                    entrada para Vercel
```

## Contexto importante
- **Eventos:** los pipelines emiten dicts `{type, ...}`. `web/jobs.py` y `web/live_jobs.py` los traducen: el navegador recibe `html` ya escapado, nunca arma marcado a partir de texto.
- **Transmisión:** `POST /api/analyze` responde NDJSON. `GET /api/jobs/{id}/events?desde=N` sigue desde el evento N. No hay WebSocket.
- **Modo nube** (`VERCEL` o `MODO_NUBE`): no guarda nada en el servidor, no monta `/live` y pide las claves en el navegador.
- **Conector para Claude:** usa la cuenta de Claude de cada persona. `revisar()` corre al crear el informe y otra vez al abrir su enlace, porque cualquiera puede armar un enlace a mano.
- **Sin veredicto es un resultado:** bajo `UMBRAL` la afirmación queda sin verificar. Un error de API se muestra como error, nunca como falta de evidencia.
- **Plan gratis de Gemini 3 o superior:** no incluye búsqueda de Google por API. Por eso está Tavily.
- `verdicts.details` guarda `{dato, probabilidades}`. Las columnas nuevas se agregan en `_apply_lightweight_migrations`.

## Reglas
- **No modificar `sources.json` sin confirmar**: define qué es "oficial" para todos los análisis futuros.
- **No modificar tablas de `web/db.py`** sin agregar la columna en `_apply_lightweight_migrations`.
- **El texto de la afirmación es literal**: ni parafrasear ni corregir el campo `claim`.
- **Nada de lo que dice un modelo se muestra sin pasar por `evidencia.py`**: citas copiadas de la página, cifras presentes en las fuentes, links http(s).
- **Las pruebas no usan internet** (`tests/conftest.py` corta la red). Si cambia el pedido a Gemini, tiene que calzar con `tests/fixtures/gemini_schema.json`.
- En el camino original, la investigación siempre usa Claude (`web_search_20250305`).
- `outputs/` no se versiona.

## Comandos
```bash
uvicorn web.app:app --port 8000 --reload
python main.py "URL"                              # Gemini si hay clave
python main.py "URL" --llm-provider claude        # camino original
pytest
python evals/evaluar.py                           # aciertos, con claves reales
```
En Windows usa `.\.venv\Scripts\python.exe` en vez de `python`.

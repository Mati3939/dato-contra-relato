# DatoContraRelato

Compara lo que se dice en un video con lo que dicen las fuentes oficiales. Pegas el link de un discurso, una entrevista o un debate, y cada afirmación con datos aparece frente a frente con su fuente: el **relato** a un lado y el **dato** al otro.

Funciona gratis, sin GPU y sin descargar nada, con una clave de Gemini y una de Tavily.

## Sobre este proyecto

Este proyecto fue construido en **hack@latam**, un hackathon de 48 horas, por un equipo de 4 personas: Joaquín Barrales, Javiera Navarrete, Esteban Medina y Matías Pino, compitiendo en el track **def/acc**.

Es un prototipo armado rápido bajo presión de tiempo, con asistencia de Claude Code. No es un producto pulido de producción: hay decisiones tomadas por velocidad y bordes sin terminar.

## Cómo funciona

```
link  →  Gemini ve el video y anota las afirmaciones
                         ↓
        serie del Banco Mundial · búsqueda en fuentes oficiales · verificaciones ya publicadas
                         ↓
        veredicto con probabilidades  →  explicación con citas  →  informe
```

1. **Ver el video.** Gemini abre el link de YouTube directo: escucha quién habla y lee las cifras que salen en pantalla. TikTok, Instagram y otras plataformas se descargan con `yt-dlp` y se suben a Gemini.
2. **Buscar evidencia.** Para cada afirmación, en paralelo: la serie oficial si es un indicador conocido (inflación, desempleo, PIB…), una búsqueda limitada a los dominios de `sources.json` y, si no alcanza, una segunda en la web abierta, marcada como tal.
3. **Decidir.** La Decisions API de Gemini reparte una probabilidad entre *Exacto*, *Parcialmente exacto*, *Inexacto*, *Ridículo* y *Falta evidencia*. Si ninguno llega a la mitad, queda **sin verificar**.
4. **Explicar.** Un modelo corto redacta el dato y la explicación. Antes de mostrarla, el código revisa que cada cifra esté en las fuentes; si no está, la hace escribir de nuevo o deja la cita sola.

### Lo que no depende de la IA

- **Las citas** las elige el código entre las frases de la página, así que no se pueden inventar.
- **Las comparaciones de cifras** con el Banco Mundial se calculan, no se redactan.
- **Los dominios oficiales** se comprueban uno por uno: `bcn.cl.otracosa.com` no pasa.
- **Una falla se muestra como falla.** Quedarse sin cuota nunca aparece como "no hay evidencia".

## Correrlo

Necesitas Python 3.13.

```bash
git clone https://github.com/Mati3939/dato-contra-relato.git
cd dato-contra-relato
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env             # y pon tus claves
uvicorn web.app:app --port 8000
```

Abre `http://localhost:8000`. Para verlo desde el teléfono en la misma red, agrega `--host 0.0.0.0`.

| Clave | Para qué | Dónde se saca |
|---|---|---|
| `GEMINI_API_KEY` | Ver el video, decidir y redactar | [Google AI Studio](https://aistudio.google.com/apikey), gratis |
| `TAVILY_API_KEY` | Buscar en las fuentes oficiales | [Tavily](https://app.tavily.com), 1.000 búsquedas gratis al mes, sin tarjeta |
| `FACTCHECK_API_KEY` | Opcional: verificaciones ya publicadas por medios | Google Cloud, activando *Fact Check Tools API*, gratis |

Sin Tavily funciona, pero solo contrasta las cifras que están en el Banco Mundial.

### Desde la terminal

```bash
python main.py "https://www.youtube.com/watch?v=..."
python main.py "URL" --desde 12:00 --hasta 25:00   # solo un tramo
python main.py "URL" --no-fallback-search           # solo fuentes de sources.json
```

### En vivo

`/live` revisa una transmisión mientras ocurre, en fragmentos de 45 segundos. Necesita `ffmpeg` y corre en tu computador, no en Vercel.

### Con Claude, sin API key

La app también es un conector para Claude. Lo usa cada persona con su propia cuenta, también la gratis, y no pide claves.

1. En Claude, abre **Conectores**, toca **Agregar conector personalizado** y pega la dirección de la app terminada en `/mcp`.
2. Pega el texto de un discurso o una noticia y pídele que lo revise con Dato contra relato.

Claude busca y redacta. La app comprueba antes de mostrar: que cada cita esté en su página oficial, que cada cifra esté en las fuentes y que la serie del Banco Mundial diga eso. Lo que no calza vuelve a Claude o queda sin verificar.

El informe se ve en la conversación y se abre completo en la app. No se guarda en ningún servidor: viaja entero en su enlace, y al abrirlo se comprueba de nuevo. Claude no ve videos, así que ese paso sigue siendo de Gemini. Las citas de páginas en PDF o fuera de `sources.json` se muestran sin la marca de comprobadas.

La app tiene que estar publicada y sin inicio de sesión delante, porque Claude se conecta desde internet.

### En Vercel

El repositorio trae `vercel.json` y se despliega sin configurar nada. En la nube cada persona pone sus propias claves, que quedan en su navegador y viajan solo con su análisis. Los informes también se guardan en el dispositivo. No pongas tu `GEMINI_API_KEY` en un despliegue público: cualquiera gastaría tu cuota.

Desde la nube solo funcionan bien los links de YouTube, porque las otras plataformas suelen bloquear a los servidores.

## Camino original: Whisper y Claude

La versión del hackathon sigue disponible. Transcribe con Whisper en tu computador y analiza con Claude, que es de pago (cerca de 0,50 dólares por video).

```bash
pip install -r requirements-local.txt     # necesita ffmpeg
python main.py "URL" --llm-provider claude
```

Con `--llm-provider auto`, que es el valor por defecto, usa Gemini si hay `GEMINI_API_KEY` y Claude si solo hay `ANTHROPIC_API_KEY`. Las opciones `--model`, `--device`, `--language`, `--initial-prompt`, `--no-transcript-edit` y `--llm-provider minimax` son de este camino. Para GPU NVIDIA: `pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"`.

## Pruebas

```bash
pip install -r requirements-dev.txt
pytest                      # sin claves y sin internet
python evals/evaluar.py     # con tus claves: cuántos veredictos acierta
```

`evals/` tiene afirmaciones inventadas sobre cifras de Chile. La respuesta correcta sale de la serie del Banco Mundial al momento de correrla, no de una IA.

## Fuentes oficiales

`sources.json` define los dominios que cuentan como oficiales: 40 chilenos y 7 internacionales. Se edita sin tocar código.

## Archivos

```
gemini_pipeline.py        camino gratis, paso a paso
pipeline.py               elige el camino; contiene el original
live_pipeline.py          transmisiones en vivo
steps/entender.py         del video a las afirmaciones
steps/contraste.py        de la afirmación al veredicto
steps/evidencia.py        citas textuales, cifras y dominios, sin IA
steps/datos_oficiales.py  series del Banco Mundial
steps/buscador.py         Tavily y Fact Check Tools
steps/gemini_client.py    llamadas a Gemini, cuotas y errores
steps/vista.py            lo que se muestra de cada afirmación
steps/paginas.py          lectura de páginas oficiales
steps/informe_claude.py   comprueba los informes que arma Claude
web/conector.py           conector para Claude (MCP)
web/                      app FastAPI, plantillas y estilos
```

Cada análisis local queda en `outputs/`, que no se sube al repositorio: `claims/`, `research/`, `verdicts/`, `reports/` y la base `politicheck.db`.

## Qué se evaluó y no quedó

Revisado en diciembre de 2026.

| Opción | Por qué no |
|---|---|
| Búsqueda de Google dentro de Gemini | En los modelos actuales no está en el plan gratis de la API, y no permite limitar los dominios |
| Custom Search JSON API de Google | Deja de funcionar el 1 de enero de 2027 |
| Gemini Live para buscar | Trae búsqueda gratis, pero responde con audio y tampoco limita dominios |
| Detector de video hecho con IA (SynthID) | Su API se entrega solo con aprobación de Google |
| Guardar los informes de Claude en una base de datos | Obligaba a tener cuentas y a cuidar datos de otros. El informe cabe en su enlace |
| mindicador.cl | No es oficial y estaba caído al probarlo |

## Límites

- Se puede equivocar. Sirve para llegar rápido a la fuente, no para reemplazar la lectura.
- El plan gratis de Gemini permite hasta 8 horas de video de YouTube al día, y solo videos públicos. Los muy largos conviene analizarlos por tramos.
- En el plan gratis, Google puede usar lo que se envía para mejorar sus productos. No lo uses con videos privados.
- Gemini puede negarse a analizar algunos contenidos. En ese caso lo dice.

## Licencia

MIT

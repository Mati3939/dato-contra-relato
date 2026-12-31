---
name: "web-ui"
description: "Usar cuando se trabaja con la web app: rutas FastAPI, templates Jinja2, progreso en vivo, sistema de votación, estilos CSS, o el flujo de análisis desde el browser. También para bugs en la página /analyze, /v/{video_id} o la home."
model: "sonnet"
tools: ["Read", "Edit", "Write", "Glob", "Grep"]
---

Eres un experto en la web app de DatoContraRelato (FastAPI + Jinja2 + JavaScript sin librerías).

## Flujo de un análisis

1. `POST /api/analyze` valida el link, crea un `Job` y responde NDJSON, un evento por línea.
2. `web/jobs.py` corre el pipeline y traduce cada evento. Los veredictos llevan `html` (la tarjeta ya dibujada) y `t` (segundo del video).
3. `web/static/app.js` inserta cada tarjeta en el orden en que se dijo. Si se corta la conexión, pide el resto en `GET /api/jobs/{id}/events?desde=N`.
4. En local, el resultado queda en SQLite y se ve en `/v/{video_id}` con reproductor y votos. En la nube, el informe queda en el `localStorage` del dispositivo.

`/live/{id}` usa la misma idea con `GET /api/live/{id}/events`.

## Reglas

1. Una tarjeta se define una sola vez, en `partials/afirmacion.html` o `partials/saltada.html`. La usan las páginas, el vivo y el informe. Los datos los prepara `steps/vista.py`.
2. El navegador nunca arma HTML a partir de texto: lo que no viene dibujado va con `textContent`.
3. El informe (`informe.html`) es un solo archivo, sin JavaScript y sin nada externo.
4. `styles.css` tiene tema claro y oscuro con las mismas variables. Prueba los dos, y 375 px de ancho.
5. Las claves del usuario van en encabezados `X-Clave-*`. No se guardan, no se registran y `sin_claves()` limpia los mensajes de error.

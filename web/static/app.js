// Dato contra relato. No build step, no libraries.
// The server sends each claim already drawn as HTML, so nothing here builds markup from text.

const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ this device's storage
const guarda = {
  leer(clave, defecto) {
    try { return JSON.parse(localStorage.getItem(clave)) ?? defecto; } catch { return defecto; }
  },
  poner(clave, valor) {
    try { localStorage.setItem(clave, JSON.stringify(valor)); return true; } catch { return false; }
  },
};
const MAX_GUARDADOS = 20;

async function copiar(boton, texto) {
  const antes = boton.textContent;
  try { await navigator.clipboard.writeText(texto); boton.textContent = 'Copiado'; } catch { boton.textContent = 'No se pudo copiar'; }
  setTimeout(() => { boton.textContent = antes; }, 2000);
}

// ------------------------------------------------------------------ minutes and votes
document.addEventListener('click', (e) => {
  const dir = e.target.closest('[data-copiar]');
  if (dir) return copiar(dir, dir.dataset.copiar);
  const ir = e.target.closest('[data-ir]');
  if (ir) return irAlMinuto(Number(ir.dataset.ir));
  const voto = e.target.closest('[data-voto]');
  if (voto) votar(voto.closest('.voto'), new URLSearchParams({ vote_type: voto.dataset.voto }));
});
document.addEventListener('submit', (e) => {
  const caja = e.target.closest('.voto');
  if (!caja) return;
  e.preventDefault();
  votar(caja, new URLSearchParams(new FormData(e.target)));
});

async function votar(caja, datos) {
  const r = await fetch(caja.dataset.votar, { method: 'POST', body: datos });
  if (r.ok) caja.outerHTML = await r.text();
}

function irAlMinuto(s) {
  if (window.ytPlayer?.seekTo) {
    window.ytPlayer.seekTo(s, true);
    window.ytPlayer.playVideo();
  } else {
    const marco = $('yt-player');
    if (!marco) return;
    marco.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(marco.dataset.videoId)}?start=${s}&autoplay=1&rel=0`;
  }
  document.querySelector('.reproductor')?.scrollIntoView({ block: 'start' });
}

// ------------------------------------------------------------------ analysis
const CAMPOS_CLAVE = { 'clave-gemini': 'X-Clave-Gemini', 'clave-tavily': 'X-Clave-Tavily' };

function prepararClaves(form) {
  if (!$('claves')) return;
  const claves = guarda.leer('claves', {});
  for (const id of Object.keys(CAMPOS_CLAVE)) {
    $(id).value = claves[id] || '';
    $(id).addEventListener('input', () => {
      const todas = guarda.leer('claves', {});
      todas[id] = $(id).value.trim();
      guarda.poner('claves', todas);
      mostrar();
    });
  }
  const mostrar = () => {
    const g = $('clave-gemini').value.trim(), t = $('clave-tavily').value.trim();
    $('claves-estado').textContent = g && t ? '(listas)' : g ? '(falta Tavily)' : '(faltan)';
  };
  mostrar();
  if (!$('clave-gemini').value) $('claves').open = true;
}

function encabezados() {
  const h = {};
  if ($('claves')) {
    for (const [id, nombre] of Object.entries(CAMPOS_CLAVE)) {
      const v = $(id).value.trim();
      if (v) h[nombre] = v;
    }
  }
  return h;
}

function estado(texto, error = false) {
  $('analisis-estado').textContent = texto;
  $('analisis-estado').classList.toggle('error', error);
}

// Reads one JSON object per line. Returns how many lines arrived, to resume from there.
async function leerLineas(respuesta, alRecibir) {
  const lector = respuesta.body.getReader(), deco = new TextDecoder();
  let resto = '', n = 0;
  for (;;) {
    const { done, value } = await lector.read();
    resto += deco.decode(value || new Uint8Array(), { stream: !done });
    const lineas = resto.split('\n');
    resto = lineas.pop();
    for (const l of lineas) if (l.trim()) { const ev = JSON.parse(l); if (ev.type !== 'ping') n++; alRecibir(ev); }
    if (done) return n;
  }
}

async function analizar(form) {
  const boton = form.querySelector('button[type=submit]');
  boton.disabled = true;
  const a = { trabajo: null, vistos: 0, fin: false, total: 0, listas: 0, titulo: '', informe: null, videoId: null };
  $('analisis').hidden = false;
  $('analisis-acciones').hidden = $('ver-informe').hidden = true;
  for (const id of ['analisis-titulo', 'analisis-resumen', 'analisis-lista', 'analisis-saltadas']) $(id).replaceChildren();
  estado('Abriendo el video…');
  const alRecibir = (ev) => recibir(ev, a);
  try {
    let r = await fetch('/api/analyze', { method: 'POST', headers: encabezados(), body: new FormData(form) });
    if (!r.ok) {
      const cuerpo = await r.json().catch(() => ({}));
      throw new Error(typeof cuerpo.detail === 'string' ? cuerpo.detail : 'No se pudo empezar el análisis.');
    }
    for (let intento = 0; ; intento++) {
      try {
        a.vistos += await leerLineas(r, alRecibir);
        if (a.fin) break;
      } catch (e) {
        if (e instanceof SyntaxError) throw e;
      }
      // The phone may have cut the connection when the screen locked: ask for the rest.
      if (a.fin) break;
      if (!a.trabajo || intento >= 5) throw new Error('Se cortó la conexión. Vuelve a intentarlo.');
      await new Promise((ok) => setTimeout(ok, 1000 * (intento + 1)));
      r = await fetch(`/api/jobs/${a.trabajo}/events?desde=${a.vistos}`).catch(() => null);
      if (!r?.ok) { if (r?.status === 404) throw new Error('Se cortó la conexión. Vuelve a intentarlo.'); r = new Response(''); }
    }
  } catch (e) {
    estado(e.message || 'No se pudo analizar el video.', true);
  }
  boton.disabled = false;
}

function insertar(contenedor, ev) {
  // Claims arrive in the order they are solved; the reader sees them in the order they are said.
  const molde = document.createElement('template');
  molde.innerHTML = ev.html;
  const nodo = molde.content.firstElementChild;
  const t = ev.t ?? Infinity;
  nodo.dataset.t = t;
  const siguiente = [...contenedor.querySelectorAll('.afirmacion')].find((n) => Number(n.dataset.t) > t);
  contenedor.insertBefore(nodo, siguiente || null);
}

function recibir(ev, a) {
  switch (ev.type) {
    case 'job': a.trabajo = ev.job_id; break;
    case 'metadata_ready':
      a.titulo = ev.title;
      $('analisis-titulo').textContent = ev.title;
      break;
    case 'step_started':
      if (ev.name === 'transcribe') estado('Escuchando el video…');
      if (ev.name === 'extract_claims') estado('Mirando el video y anotando lo que se puede comprobar. Puede tardar un par de minutos…');
      if (ev.name === 'research_and_judge') {
        a.total = ev.n_claims;
        if (a.total) estado(`Buscando fuentes para ${a.total} ${a.total === 1 ? 'afirmación' : 'afirmaciones'}…`);
      }
      break;
    case 'claim_verdict_ready':
    case 'claim_skipped':
      if (ev.type === 'claim_skipped' && !$('analisis-saltadas').firstElementChild) {
        const h = document.createElement('h2');
        h.textContent = 'Sin verificar';
        $('analisis-saltadas').append(h);
      }
      insertar(ev.type === 'claim_skipped' ? $('analisis-saltadas') : $('analisis-lista'), ev);
      a.listas++;
      estado(`${a.listas} de ${a.total} listas…`);
      break;
    case 'completed':
      a.informe = ev.report_html;
      a.videoId = ev.video_id;
      $('analisis-resumen').innerHTML = ev.resumen_html;
      $('analisis-acciones').hidden = false;
      if (ev.ver) { $('ver-informe').href = ev.ver; $('ver-informe').hidden = false; }
      $('compartir').onclick = () => compartir(a.titulo, a.informe);
      if ($('guardados')) recordar(a);
      ofrecerClaude(a);
      break;
    case 'error': estado(ev.error, true); break;
    case 'stream_end':
      a.fin = true;
      if (ev.status === 'completed') estado('Listo.');
      break;
  }
}

// What Gemini could not settle can go on in Claude, with the connector.
function ofrecerClaude(a) {
  const boton = $('seguir-claude');
  if (!boton) return;
  const frases = [...document.querySelectorAll('#analisis-saltadas blockquote')].map((q) => `- ${q.textContent}`);
  boton.hidden = !frases.length;
  boton.onclick = () => copiar(boton, `Revisa estas afirmaciones con Dato contra relato y crea el informe.\nVienen de: ${a.titulo} ${$('url').value}\n\n${frases.join('\n')}`);
}

async function compartir(titulo, html) {
  const nombre = (titulo || 'informe').replace(/[^\p{L}\p{N} ]/gu, '').trim().slice(0, 60) || 'informe';
  const archivo = new File([html], `${nombre}.html`, { type: 'text/html' });
  if (navigator.canShare?.({ files: [archivo] })) {
    try { await navigator.share({ files: [archivo], title: titulo }); return; } catch (e) { if (e.name === 'AbortError') return; }
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(archivo);
  a.download = archivo.name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

// ------------------------------------------------------------------ reports kept on this device (cloud mode)
function recordar(a) {
  let lista = guarda.leer('informes', []).filter((x) => x.id !== a.videoId);
  lista.unshift({ id: a.videoId, titulo: a.titulo, cuando: new Date().toISOString(), html: a.informe });
  lista = lista.slice(0, MAX_GUARDADOS);
  while (lista.length && !guarda.poner('informes', lista)) lista.pop();
  if ($('guardados')) pintarGuardados();
}

function pintarGuardados() {
  const lista = guarda.leer('informes', []);
  $('guardados').hidden = !lista.length;
  $('guardados-lista').replaceChildren(...lista.map((x) => {
    const li = document.createElement('li'), abrir = document.createElement('button'), meta = document.createElement('p');
    abrir.type = 'button';
    abrir.textContent = x.titulo;
    abrir.onclick = () => { const d = $('lector'); d.querySelector('iframe').srcdoc = x.html; d.showModal(); };
    meta.className = 'video-meta';
    meta.textContent = new Date(x.cuando).toLocaleDateString('es-CL', { day: 'numeric', month: 'long', year: 'numeric' });
    li.append(abrir, meta);
    return li;
  }));
}

if ($('form-analizar')) {
  prepararClaves($('form-analizar'));
  $('form-analizar').addEventListener('submit', (e) => { e.preventDefault(); analizar(e.target); });
  if ($('guardados')) {
    pintarGuardados();
    $('cerrar-lector').onclick = () => $('lector').close();
  }
}

// ------------------------------------------------------------------ a report made with Claude, carried by its link
async function abrirInforme() {
  const aviso = (t) => { $('informe-estado').textContent = t; $('informe-estado').classList.add('error'); };
  const datos = location.hash.slice(1);
  if (!datos) return aviso('A este enlace le falta el informe. Pide que te lo manden otra vez.');
  const r = await fetch('/api/informe', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ datos }),
  }).catch(() => null);
  const c = await r?.json().catch(() => null);
  if (!r?.ok) return aviso(typeof c?.detail === 'string' ? c.detail : 'No se pudo abrir el informe. Vuelve a intentarlo.');
  document.title = `${c.titulo}: dato contra relato`;
  $('informe-estado').hidden = true;
  $('informe-claude').innerHTML = c.cuerpo;
  $('informe-acciones').hidden = false;
  $('compartir').onclick = () => compartir(c.titulo, c.informe);
  if ($('informe-claude').dataset.guardar) recordar({ videoId: `claude-${datos.slice(-32)}`, titulo: c.titulo, informe: c.informe });
}
if ($('informe-claude')) { abrirInforme(); window.addEventListener('hashchange', () => location.reload()); }

// ------------------------------------------------------------------ live
window.onYouTubeIframeAPIReady = () => {
  if ($('yt-player')) window.ytPlayer = new YT.Player('yt-player');
};

if ($('form-vivo')) {
  $('form-vivo').addEventListener('submit', async (e) => {
    e.preventDefault();
    const boton = e.target.querySelector('button');
    boton.disabled = true;
    const r = await fetch('/api/live/start', { method: 'POST', body: new FormData(e.target) }).catch(() => null);
    const cuerpo = await r?.json().catch(() => null);
    if (cuerpo?.live_id) { location.href = `/live/${cuerpo.live_id}`; return; }
    boton.disabled = false;
    $('vivo-estado').textContent = cuerpo?.detail || 'No se pudo empezar.';
    $('vivo-estado').classList.add('error');
  });
}

function recibirVivo(ev) {
  const quitarPendiente = () => document.querySelector(`#vivo-pendientes [data-id="${CSS.escape(ev.id)}"]`)?.remove();
  const primero = (lista) => { // newest first: it is what is being said now
    const molde = document.createElement('template');
    molde.innerHTML = ev.html;
    lista.prepend(molde.content.firstElementChild);
  };
  switch (ev.type) {
    case 'metadata_ready':
      $('vivo-titulo').textContent = ev.title || 'Transmisión';
      $('vivo-estado').textContent = ev.is_live ? 'En vivo' : 'Grabación';
      $('vivo-saltar').hidden = ev.is_live || !$('yt-player');
      break;
    case 'claim_pending': {
      const tarjeta = document.createElement('article'), titulo = document.createElement('h3'), cita = document.createElement('blockquote');
      tarjeta.className = 'afirmacion pendiente';
      tarjeta.dataset.id = ev.id;
      titulo.className = 'veredicto';
      titulo.textContent = 'Revisando';
      cita.textContent = `«${ev.claim}»`;
      tarjeta.append(titulo, cita);
      $('vivo-pendientes').prepend(tarjeta);
      break;
    }
    case 'claim_verdict_ready': quitarPendiente(); primero($('vivo-lista')); break;
    case 'claim_skipped': quitarPendiente(); $('vivo-saltadas-titulo').hidden = false; primero($('vivo-saltadas')); break;
    case 'live_status':
      for (const k of ['verified', 'skipped', 'pending']) $(`n-${k}`).textContent = ev[k];
      break;
    case 'stream_end':
      $('vivo-pendientes').replaceChildren();
      $('n-pending').textContent = 0;
      $('vivo-detener').hidden = $('vivo-saltar').hidden = true;
      $('vivo-estado').textContent = ev.error || 'Terminada';
      return true;
  }
}

async function seguirVivo(id) {
  for (let vistos = 0, fallas = 0; fallas < 20; fallas++) {
    const r = await fetch(`/api/live/${id}/events?desde=${vistos}`).catch(() => null);
    if (r?.status === 404) break;
    if (r?.ok) {
      let fin = false;
      try {
        await leerLineas(r, (ev) => {
          if (ev.type !== 'ping') vistos++;
          fallas = 0;
          fin = recibirVivo(ev) || fin;
        });
      } catch { /* the connection dropped: go around again */ }
      if (fin) return;
    }
    await new Promise((ok) => setTimeout(ok, 2000));
  }
  $('vivo-estado').textContent = 'Se perdió la conexión con el servidor.';
}

if ($('vivo')?.dataset.enCurso === 'si') {
  const id = $('vivo').dataset.id;
  seguirVivo(id);
  $('vivo-detener').onclick = (e) => { e.target.disabled = true; fetch(`/api/live/stop/${id}`, { method: 'POST' }); };
  $('vivo-saltar').onclick = async (e) => {
    const s = window.ytPlayer?.getCurrentTime?.();
    if (s == null) return;
    e.target.disabled = true;
    const r = await fetch(`/api/live/sync/${id}`, { method: 'POST', body: new URLSearchParams({ seconds: Math.floor(s) }) });
    if (r.ok) location.href = `/live/${(await r.json()).live_id}`;
  };
}

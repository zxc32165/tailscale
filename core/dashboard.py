"""
Dashboard web — FastAPI + HTML simples + WebSocket pra updates ao vivo.

Endpoints:
  GET  /                       HTML do dashboard (cards + feed)
  GET  /setup                  HTML pra escolher plataformas (checkboxes)
  GET  /status                 JSON: estado de todas as plataformas
  GET  /history/{platform}     JSON: ultimos N rounds (?n=50)
  WS   /feed                   stream de events round_end
  GET  /api/available          JSON: todas plataformas + flag started
  POST /api/start              body {names:[...]} -> sobe ChromeCaptures
  POST /api/stop               body {names:[...]} -> para ChromeCaptures
  POST /api/stop_all           para tudo

O HTML e embedded como string (sem dependencia de pasta static).
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from core import config, launcher
from core.hub import HUB


# ── HTML embedded ────────────────────────────────────────────────────────

INDEX_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>JoseObesoDados — Dashboard</title>
<style>
  :root {
    --bg: #0e1116;
    --panel: #161b22;
    --border: #30363d;
    --fg: #e6edf3;
    --muted: #8b949e;
    --green: #3fb950;
    --red: #f85149;
    --yellow: #d29922;
    --blue: #58a6ff;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                 Roboto, sans-serif;
    font-size: 14px;
  }
  header {
    padding: 16px 24px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 16px;
  }
  header h1 {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
  }
  header .ws-status {
    font-size: 12px;
    padding: 2px 8px;
    border-radius: 12px;
    background: var(--panel);
    border: 1px solid var(--border);
  }
  header .ws-status.on { color: var(--green); border-color: var(--green); }
  header .ws-status.off { color: var(--red); border-color: var(--red); }
  main {
    display: grid;
    grid-template-columns: 1fr 360px;
    gap: 16px;
    padding: 16px 24px;
  }
  @media (max-width: 900px) {
    main { grid-template-columns: 1fr; }
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
    gap: 12px;
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
  }
  .card .name {
    font-weight: 600;
    font-size: 15px;
    margin-bottom: 8px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .card .crash {
    font-size: 28px;
    font-weight: 700;
    margin: 6px 0;
  }
  .card .crash.flash { animation: flash 0.6s ease-out; }
  @keyframes flash {
    0% { background: var(--blue); color: var(--bg); }
    100% { background: transparent; color: var(--fg); }
  }
  .card .meta {
    color: var(--muted);
    font-size: 12px;
    line-height: 1.5;
  }
  .pill {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 10px;
    border: 1px solid var(--border);
  }
  .pill.listening { color: var(--green); border-color: var(--green); }
  .pill.init { color: var(--blue); border-color: var(--blue); }
  .pill.needs_setup { color: var(--yellow); border-color: var(--yellow); }
  .pill.dead { color: var(--red); border-color: var(--red); }
  aside {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    height: fit-content;
    max-height: calc(100vh - 100px);
    display: flex;
    flex-direction: column;
  }
  aside h2 {
    margin: 0 0 10px;
    font-size: 14px;
    font-weight: 600;
    color: var(--muted);
  }
  .feed {
    overflow-y: auto;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 12px;
    line-height: 1.6;
  }
  .feed div {
    border-bottom: 1px solid var(--border);
    padding: 4px 0;
  }
  .feed div:last-child { border-bottom: none; }
  .feed .ts { color: var(--muted); }
  .feed .pl { color: var(--blue); }
  .feed .cr { color: var(--green); font-weight: 600; }
</style>
</head>
<body>
<header>
  <h1>JoseObesoDados</h1>
  <span id="ws-status" class="ws-status off">desconectado</span>
  <span class="ws-status" id="counts">0 plataformas / 0 rounds</span>
  <a href="/setup" style="margin-left:auto; color:#58a6ff;
     text-decoration:none; font-size:13px;">⚙ Configurar</a>
</header>
<main>
  <div class="cards" id="cards"></div>
  <aside>
    <h2>Feed ao vivo</h2>
    <div class="feed" id="feed"></div>
  </aside>
</main>
<script>
  const cardsEl = document.getElementById('cards');
  const feedEl = document.getElementById('feed');
  const statusEl = document.getElementById('ws-status');
  const countsEl = document.getElementById('counts');
  const cards = new Map();
  const FEED_MAX = 100;

  function fmtCrash(c) {
    return c == null ? '—' : c.toFixed(2) + 'x';
  }

  function fmtAge(ts) {
    if (!ts) return 'nunca';
    const s = Math.floor((Date.now() / 1000) - ts);
    if (s < 60) return s + 's atras';
    if (s < 3600) return Math.floor(s / 60) + 'min atras';
    return Math.floor(s / 3600) + 'h atras';
  }

  function renderCard(p) {
    let card = cards.get(p.platform);
    if (!card) {
      card = document.createElement('div');
      card.className = 'card';
      card.innerHTML = `
        <div class="name">
          <span></span>
          <span class="pill"></span>
        </div>
        <div class="crash">—</div>
        <div class="meta"></div>
      `;
      cardsEl.appendChild(card);
      cards.set(p.platform, card);
    }
    card.querySelector('.name span:first-child').textContent = p.platform;
    const pill = card.querySelector('.pill');
    pill.textContent = p.status;
    pill.className = 'pill ' + p.status;
    card.querySelector('.crash').textContent = fmtCrash(p.last_crash);
    card.querySelector('.meta').innerHTML = `
      rounds: <b>${p.total_rounds}</b><br>
      frames: ${p.frames_intercepted}<br>
      ultimo: ${fmtAge(p.last_crash_at)}<br>
      healthy: ${p.is_healthy ? 'sim' : 'nao'}
    `;
  }

  function flashCard(platform, crash) {
    const card = cards.get(platform);
    if (!card) return;
    const el = card.querySelector('.crash');
    el.textContent = crash.toFixed(2) + 'x';
    el.classList.remove('flash');
    void el.offsetWidth;
    el.classList.add('flash');
  }

  function appendFeed(ev) {
    const div = document.createElement('div');
    const t = new Date(ev.ts * 1000);
    const hms = t.toTimeString().slice(0, 8);
    div.innerHTML =
      `<span class="ts">${hms}</span> ` +
      `<span class="pl">${ev.platform.padEnd(14)}</span> ` +
      `<span class="cr">${ev.crash.toFixed(2)}x</span>`;
    feedEl.insertBefore(div, feedEl.firstChild);
    while (feedEl.children.length > FEED_MAX) feedEl.lastChild.remove();
  }

  async function refreshStatus() {
    try {
      const r = await fetch('/status');
      const data = await r.json();
      data.forEach(renderCard);
      const totalRounds = data.reduce((a, b) => a + b.total_rounds, 0);
      countsEl.textContent =
        data.length + ' plataformas / ' + totalRounds + ' rounds';
    } catch (e) {
      console.warn('status falhou', e);
    }
  }

  function connect() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(proto + '//' + location.host + '/feed');
    ws.onopen = () => {
      statusEl.textContent = 'conectado';
      statusEl.className = 'ws-status on';
    };
    ws.onclose = () => {
      statusEl.textContent = 'desconectado';
      statusEl.className = 'ws-status off';
      setTimeout(connect, 2000);
    };
    ws.onmessage = (e) => {
      const ev = JSON.parse(e.data);
      if (ev.type === 'round_end') {
        appendFeed(ev);
        flashCard(ev.platform, ev.crash);
      }
    };
  }

  refreshStatus();
  setInterval(refreshStatus, 5000);
  connect();
</script>
</body>
</html>
"""


# ── App ──────────────────────────────────────────────────────────────────

# ── HTML do setup (selecao de plataformas) ──────────────────────────────

SETUP_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>JoseObesoDados — Setup</title>
<style>
  :root {
    --bg: #0e1116;
    --panel: #161b22;
    --border: #30363d;
    --fg: #e6edf3;
    --muted: #8b949e;
    --green: #3fb950;
    --red: #f85149;
    --blue: #58a6ff;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                 Roboto, sans-serif;
    font-size: 14px;
  }
  header {
    padding: 16px 24px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 16px;
  }
  header h1 { margin: 0; font-size: 18px; font-weight: 600; }
  header a {
    color: var(--blue);
    text-decoration: none;
    font-size: 13px;
  }
  header a:hover { text-decoration: underline; }
  main {
    max-width: 900px;
    margin: 0 auto;
    padding: 24px;
  }
  .toolbar {
    display: flex;
    gap: 8px;
    margin-bottom: 16px;
    flex-wrap: wrap;
  }
  button {
    background: var(--panel);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 12px;
    cursor: pointer;
    font-size: 13px;
  }
  button:hover { border-color: var(--blue); color: var(--blue); }
  button.primary {
    background: var(--blue);
    color: var(--bg);
    border-color: var(--blue);
    font-weight: 600;
  }
  button.primary:hover { opacity: 0.9; color: var(--bg); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 8px;
  }
  .item {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px 12px;
    display: flex;
    align-items: center;
    gap: 10px;
    cursor: pointer;
    user-select: none;
  }
  .item:hover { border-color: var(--blue); }
  .item input { cursor: pointer; transform: scale(1.2); }
  .item .name { font-weight: 600; flex: 1; }
  .item .badge {
    font-size: 10px;
    padding: 2px 6px;
    border-radius: 8px;
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .item .badge.enabled { color: var(--green); border-color: var(--green); }
  .item .badge.running { color: var(--blue); border-color: var(--blue); }
  .status {
    margin-top: 12px;
    padding: 12px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--muted);
    font-size: 13px;
    min-height: 18px;
  }
  .count {
    color: var(--muted);
    font-size: 12px;
    margin-left: auto;
  }
</style>
</head>
<body>
<header>
  <h1>Setup — Escolha as plataformas</h1>
  <a href="/">← Dashboard</a>
  <span class="count" id="count">0 selecionadas</span>
</header>
<main>
  <div class="toolbar">
    <button onclick="selectAll()">Marcar todas</button>
    <button onclick="selectNone()">Limpar</button>
    <button onclick="selectEnabled()">So habilitadas (*)</button>
    <button onclick="selectLast()">Ultima selecao</button>
    <button class="primary" id="start-btn" onclick="startCapture()">
      Iniciar capturas
    </button>
    <button onclick="stopAll()" id="stop-btn">Parar tudo</button>
  </div>
  <div class="grid" id="grid"></div>
  <div class="status" id="status">Carregando plataformas...</div>
</main>
<script>
  const gridEl = document.getElementById('grid');
  const statusEl = document.getElementById('status');
  const countEl = document.getElementById('count');
  let lastSelection = [];
  let allItems = [];

  function updateCount() {
    const n = document.querySelectorAll('input[type=checkbox]:checked').length;
    countEl.textContent = n + ' selecionadas';
  }

  function renderItem(item) {
    const div = document.createElement('label');
    div.className = 'item';
    const isLast = lastSelection.includes(item.name);
    const checked =
      item.started || isLast || item.enabled_in_parent
        ? 'checked' : '';
    div.innerHTML = `
      <input type="checkbox" name="platform"
             value="${item.name}" ${checked}
             ${item.started ? 'disabled' : ''}>
      <span class="name">${item.name}</span>
      ${item.enabled_in_parent
        ? '<span class="badge enabled">*</span>' : ''}
      ${item.started
        ? '<span class="badge running">rodando</span>' : ''}
    `;
    div.querySelector('input').addEventListener('change', updateCount);
    return div;
  }

  async function loadAvailable() {
    const r = await fetch('/api/available');
    allItems = await r.json();
    const last = await fetch('/api/last_selection');
    lastSelection = await last.json();
    gridEl.innerHTML = '';
    allItems.forEach(it => gridEl.appendChild(renderItem(it)));
    updateCount();
    statusEl.textContent =
      allItems.length + ' plataformas disponiveis. ' +
      'Marque as que quer capturar e clique "Iniciar capturas".';
  }

  function selectAll() {
    document.querySelectorAll('input[name=platform]:not(:disabled)')
      .forEach(c => c.checked = true);
    updateCount();
  }
  function selectNone() {
    document.querySelectorAll('input[name=platform]:not(:disabled)')
      .forEach(c => c.checked = false);
    updateCount();
  }
  function selectEnabled() {
    selectNone();
    document.querySelectorAll('input[name=platform]')
      .forEach(c => {
        const item = allItems.find(i => i.name === c.value);
        if (item && item.enabled_in_parent && !c.disabled) {
          c.checked = true;
        }
      });
    updateCount();
  }
  function selectLast() {
    selectNone();
    document.querySelectorAll('input[name=platform]')
      .forEach(c => {
        if (lastSelection.includes(c.value) && !c.disabled) {
          c.checked = true;
        }
      });
    updateCount();
  }

  async function startCapture() {
    const checked = Array.from(
      document.querySelectorAll('input[name=platform]:checked')
    ).map(c => c.value);
    const novel = checked.filter(n => {
      const item = allItems.find(i => i.name === n);
      return item && !item.started;
    });
    if (novel.length === 0) {
      statusEl.textContent = 'Nada novo pra iniciar.';
      return;
    }
    document.getElementById('start-btn').disabled = true;
    statusEl.textContent =
      'Iniciando ' + novel.length + ' Chromes ' +
      '(stagger ~3s cada). Aguarde...';
    try {
      const r = await fetch('/api/start', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({names: novel}),
      });
      const data = await r.json();
      statusEl.textContent =
        'Iniciadas ' + data.started.length + '/' + novel.length +
        '. Redirecionando pro dashboard em 3s...';
      setTimeout(() => { window.location.href = '/'; }, 3000);
    } catch (e) {
      statusEl.textContent = 'Erro: ' + e.message;
      document.getElementById('start-btn').disabled = false;
    }
  }

  async function stopAll() {
    if (!confirm('Parar TODOS os Chromes que estao rodando?')) return;
    statusEl.textContent = 'Parando...';
    await fetch('/api/stop_all', {method: 'POST'});
    statusEl.textContent = 'Parado.';
    loadAvailable();
  }

  loadAvailable();
</script>
</body>
</html>
"""


# ── Pydantic models ──────────────────────────────────────────────────────

class StartRequest(BaseModel):
    names: list[str]


class StopRequest(BaseModel):
    names: list[str]


# ── Lifespan ────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    HUB.attach_loop(asyncio.get_running_loop())
    yield
    # Shutdown: para todos os Chromes que foram subidos via API
    launcher.stop_all()


app = FastAPI(lifespan=lifespan, title="JoseObesoDados Dashboard")


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse(content=INDEX_HTML)


@app.get("/setup", response_class=HTMLResponse)
async def setup_page() -> HTMLResponse:
    return HTMLResponse(content=SETUP_HTML)


@app.get("/api/available")
async def api_available() -> JSONResponse:
    """Lista TODAS plataformas (filtradas por LOCAL_EXCLUDED)."""
    started = set(launcher.get_started())
    items = []
    for name, url, enabled in config.list_all_available():
        items.append({
            "name": name,
            "game_url": url,
            "enabled_in_parent": enabled,
            "started": name in started,
        })
    return JSONResponse(items)


@app.get("/api/last_selection")
async def api_last_selection() -> JSONResponse:
    return JSONResponse(launcher.load_last_selection())


@app.post("/api/start")
async def api_start(req: StartRequest) -> JSONResponse:
    """Sobe Chromes pras plataformas escolhidas, com stagger de 3s."""
    started: list[str] = []
    skipped: list[str] = []
    for name in req.names:
        if launcher.is_started(name):
            skipped.append(name)
            continue
        ok = launcher.start_capture(name)
        if ok:
            started.append(name)
            # Stagger pra nao subir N Chromes simultaneos
            await asyncio.sleep(3.0)
        else:
            skipped.append(name)
    if started:
        # Persiste a selecao acumulada (rodando agora)
        launcher.save_last_selection(launcher.get_started())
    return JSONResponse({
        "started": started,
        "skipped": skipped,
        "running": launcher.get_started(),
    })


@app.post("/api/stop")
async def api_stop(req: StopRequest) -> JSONResponse:
    stopped: list[str] = []
    for name in req.names:
        if launcher.stop_capture(name):
            stopped.append(name)
    return JSONResponse({
        "stopped": stopped,
        "running": launcher.get_started(),
    })


@app.post("/api/stop_all")
async def api_stop_all() -> JSONResponse:
    launcher.stop_all()
    return JSONResponse({"running": []})


@app.get("/status")
async def status() -> JSONResponse:
    return JSONResponse(HUB.status_snapshot())


@app.get("/history/{platform}")
async def history(platform: str, n: int = 50) -> JSONResponse:
    n = max(1, min(n, 500))
    return JSONResponse(HUB.history(platform, n))


@app.websocket("/feed")
async def feed(ws: WebSocket) -> None:
    await ws.accept()
    q = HUB.subscribe()
    try:
        while True:
            event = await q.get()
            await ws.send_text(json.dumps(event))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        HUB.unsubscribe(q)

"""Окошко расширения «109 Bot → Google Chat»: чей это чат, автоотправка, отправки.

Чат брокера проще всего выбрать здесь: открыли чат, нажали значок расширения, нажали
брокера — и кнопка «💬 В G-chat» под его грузами пишет в этот чат.
"""

from __future__ import annotations

from .brand import APP_NAME

POPUP_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>__APP__ → Google Chat</title>
<style>
  :root { --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --line: #d1d9e0; --off: #c9d1d9;
          --on: #1f883d; --bad: #cf222e; --card: #f6f8fa; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #1f2328; --fg: #e6edf3; --muted: #9da7b3; --line: #3d444d; --off: #484f58;
            --on: #2ea043; --bad: #f85149; --card: #262c36; }
  }
  * { box-sizing: border-box; }
  body { font: 13px system-ui, -apple-system, "Segoe UI", sans-serif; width: 330px; margin: 0;
         padding: 14px 16px 16px; color: var(--fg); background: var(--bg); }
  header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
  h1 { font-size: 14px; font-weight: 600; margin: 0; }
  .dot { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
  .dot::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: var(--off); }
  .dot.ok::before { background: var(--on); }
  .dot.bad::before { background: var(--bad); }
  h2 { font-size: 11px; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
       color: var(--muted); margin: 14px 0 6px; }
  .row { display: flex; align-items: center; justify-content: space-between; gap: 12px;
         padding: 8px 0; border-bottom: 1px solid var(--line); }
  .row:last-child { border-bottom: 0; }
  .name { font-weight: 500; }
  .hint { color: var(--muted); font-size: 12px; line-height: 1.4; margin-top: 4px; }
  .chat { margin-top: 10px; font-size: 12px; line-height: 1.4; overflow-wrap: anywhere; color: var(--muted); }
  .switch { position: relative; width: 40px; height: 22px; flex: none; }
  .switch input { opacity: 0; width: 0; height: 0; position: absolute; }
  .slider { position: absolute; inset: 0; background: var(--off); border-radius: 22px;
            transition: background .15s; cursor: pointer; }
  .slider::before { content: ""; position: absolute; width: 16px; height: 16px; left: 3px; top: 3px;
                    background: #fff; border-radius: 50%; transition: transform .15s; }
  input:checked + .slider { background: var(--on); }
  input:checked + .slider::before { transform: translateX(18px); }
  input:focus-visible + .slider { outline: 2px solid var(--on); outline-offset: 2px; }
  input:disabled + .slider { opacity: .5; cursor: not-allowed; }
  ul { list-style: none; padding: 0; margin: 0; background: var(--card); border-radius: 6px; }
  li { padding: 6px 10px; font-size: 12px; display: flex; gap: 8px; border-bottom: 1px solid var(--line); }
  li:last-child { border-bottom: 0; }
  li .time { color: var(--muted); font-variant-numeric: tabular-nums; flex: none; }
  li .what { overflow-wrap: anywhere; }
  li .why { color: var(--bad); }
  .empty { color: var(--muted); padding: 8px 10px; }
  .here { background: var(--card); border-radius: 8px; padding: 10px 12px 12px; }
  .here .title { font-weight: 600; overflow-wrap: anywhere; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .chip { font: inherit; font-weight: 500; color: var(--fg); background: var(--bg); cursor: pointer;
          border: 1px solid var(--line); border-radius: 999px; padding: 5px 12px;
          transition: background .12s, color .12s, border-color .12s, transform .1s; }
  .chip:active { transform: scale(.96); }
  .chip[aria-pressed="true"] { background: var(--on); border-color: var(--on); color: #fff; }
  .chip[aria-pressed="true"]::before { content: "✓ "; }
  .chip:focus-visible { outline: 2px solid var(--on); outline-offset: 2px; }
  .chip:disabled { opacity: .5; cursor: not-allowed; }
  [hidden] { display: none !important; }
  @media (prefers-reduced-motion: reduce) { .chip, .slider, .slider::before { transition: none; } }
</style>
</head>
<body>
  <header>
    <h1>__APP__ → Google Chat</h1>
    <span class="dot" id="link">связываюсь…</span>
  </header>

  <h2>Этот чат</h2>
  <div class="here">
    <div class="title" id="here-title">—</div>
    <div class="hint" id="here-hint"></div>
    <div class="chips" id="brokers"></div>
  </div>

  <h2>Автоотправка в чат</h2>
  <div id="channels"></div>
  <div class="hint" id="explain">Новый груз выбранного вида бот сам пишет в чат как «номер - d».
    По умолчанию всё выключено.</div>
  <div class="chat" id="chat"></div>

  <h2>Последние отправки</h2>
  <ul id="recent"><li class="empty">Пока ничего не отправлялось.</li></ul>
  <script src="chat.js"></script>
  <script src="popup.js"></script>
</body>
</html>
""".replace("__APP__", APP_NAME)

POPUP_JS = r"""// Окошко расширения: чей это чат, автоотправка и последние отправки. Создаётся ботом.
const link = document.getElementById('link');
const channels = document.getElementById('channels');
const explain = document.getElementById('explain');
const chat = document.getElementById('chat');
const recent = document.getElementById('recent');
const hereTitle = document.getElementById('here-title');
const hereHint = document.getElementById('here-hint');
const brokers = document.getElementById('brokers');
// Чат во вкладке, из которой открыли окошко: {key, url, title} или null.
let here = null;
const DEFAULT_CHANNELS = [
  {id: 'ch_contact', name: 'CH — Contact CHR', on: false},
  {id: 'ch_online', name: 'CH — Online only', on: false},
  {id: 'echo', name: 'Echo', on: false},
];

function drawChannels(list, enabled) {
  channels.textContent = '';
  for (const channel of list) {
    const row = document.createElement('div');
    row.className = 'row';
    const name = document.createElement('label');
    name.className = 'name';
    name.htmlFor = 'channel-' + channel.id;
    name.textContent = channel.name;
    const box = document.createElement('label');
    box.className = 'switch';
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.id = 'channel-' + channel.id;
    input.dataset.channel = channel.id;
    input.setAttribute('role', 'switch');
    input.checked = Boolean(channel.on);
    input.disabled = !enabled;
    input.addEventListener('change', () => change(channel.id, input.checked));
    const slider = document.createElement('span');
    slider.className = 'slider';
    box.append(input, slider);
    row.append(name, box);
    channels.append(row);
  }
}

// «Этот чат»: брокер нажат — его грузы по кнопке «В G-chat» идут сюда.
function drawHere(list) {
  brokers.textContent = '';
  if (!here) {
    hereTitle.textContent = 'Чат не открыт';
    hereHint.textContent = 'Откройте в этой вкладке чат с брокером и нажмите на значок ' +
      'расширения — здесь можно будет выбрать, чьи грузы в него слать.';
    return;
  }
  hereTitle.textContent = here.title || 'Чат Google Chat';
  hereHint.textContent = list && list.length ? 'Чьи грузы слать сюда по кнопке «В G-chat»:'
    : 'Бот не на связи — выбрать брокера пока нельзя.';
  for (const broker of list || []) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'chip';
    chip.dataset.broker = broker.slug;
    chip.textContent = broker.name;
    const on = broker.own && broker.key === here.key;
    chip.setAttribute('aria-pressed', String(on));
    chip.addEventListener('click', () => assign(broker.slug, !on));
    brokers.append(chip);
  }
  const common = (list || []).filter((broker) => !broker.own && broker.button && broker.key === here.key);
  if (common.length) {
    const note = document.createElement('div');
    note.className = 'hint';
    note.textContent = 'Это общий чат — сюда идут и: ' + common.map((broker) => broker.name).join(', ') + '.';
    brokers.append(note);
  }
}

function assign(slug, on) {
  for (const chip of brokers.querySelectorAll('button')) chip.disabled = true;
  chrome.runtime.sendMessage({type: 'assign', slug, on, url: here.url}, show);
}

function drawRecent(items) {
  recent.textContent = '';
  if (!items || !items.length) {
    const empty = document.createElement('li');
    empty.className = 'empty';
    empty.textContent = 'Пока ничего не отправлялось.';
    recent.append(empty);
    return;
  }
  for (const item of items) {
    const row = document.createElement('li');
    const time = document.createElement('span');
    time.className = 'time';
    time.textContent = item.at;
    const what = document.createElement('span');
    what.className = 'what';
    what.textContent = `${item.ok ? '✅' : '❌'} ${item.text}${item.auto ? ' · авто' : ''}`;
    if (!item.ok && item.reason) {
      const why = document.createElement('span');
      why.className = 'why';
      why.textContent = ' — ' + item.reason;
      what.append(why);
    }
    row.append(time, what);
    recent.append(row);
  }
}

function show(state) {
  if (!state || state.offline) {
    link.textContent = 'бот не на связи';
    link.className = 'dot bad';
    drawChannels(DEFAULT_CHANNELS, false);
    drawHere([]);
    chat.textContent = 'Запустите __APP__ на этом компьютере.';
    return;
  }
  link.textContent = 'бот на связи';
  link.className = 'dot ok';
  drawHere(state.brokers);
  drawChannels(state.channels || DEFAULT_CHANNELS, true);
  explain.textContent = `Новый груз выбранного вида бот сам пишет в чат как ` +
    `«${state.text || 'номер - d'}». По умолчанию всё выключено.`;
  chat.textContent = state.error ? 'Не получилось: ' + state.error
    : (state.chat ? 'Общий чат: ' + state.chat : 'Общего чата нет — грузы идут в чат своего брокера.');
  drawRecent(state.recent);
}

function change(channel, on) {
  for (const input of channels.querySelectorAll('input')) input.disabled = true;
  chrome.runtime.sendMessage({type: 'autosend', channel, on}, show);
}

async function start() {
  drawChannels(DEFAULT_CHANNELS, false);
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  const key = tab ? chatKey(tab.url) : '';
  here = key ? {key, url: chatLink(tab.url), title: chatTitle(tab.title)} : null;
  drawHere([]);
  chrome.runtime.sendMessage({type: 'state'}, show);
}

start();
""".replace("__APP__", APP_NAME)

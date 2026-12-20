"""Верхняя панель окна: разделы, вкладки браузера, адресная строка, состояние бота.

Это страница в своём WebView2: говорит с окном сообщениями, а данных с бирж в ней нет.
Заголовки вкладок приходят с чужих сайтов, поэтому всё выводится через textContent.
"""

from ..brand import APP_NAME

OFFLINE = """<!doctype html><meta charset="utf-8"><title>""" + APP_NAME + """</title>
<style>
html,body{height:100%;margin:0;background:#050507;color:rgba(235,235,245,.62);
font:15px -apple-system,"Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;display:flex;
align-items:center;justify-content:center}
body::before{content:"";position:fixed;inset:-10%;opacity:.55;filter:blur(40px);
background:radial-gradient(38% 42% at 12% 8%,#5e5ce6,transparent 70%),
radial-gradient(34% 38% at 92% 14%,#0a84ff,transparent 70%),
radial-gradient(40% 44% at 78% 92%,#30d0c8,transparent 72%)}
div{position:relative;text-align:center}
b{display:block;color:#f5f5f7;font-size:20px;font-weight:700;margin-bottom:6px}
</style><div><b>🤖 Бот просыпается…</b>Меню появится через несколько секунд.</div>"""

PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>""" + APP_NAME + r"""</title>
<style>
:root{--bg:#050507;--bar:#0e0e12;--fill:rgba(120,120,128,.2);--fill2:rgba(120,120,128,.32);
--line:rgba(84,84,88,.45);--text:#f5f5f7;--dim:rgba(235,235,245,.6);--accent:#0a84ff;
--ok:#30d158;--warn:#ff9f0a;--bad:#ff453a}
*{box-sizing:border-box}
html,body{margin:0;height:100%;color:var(--text);overflow:hidden;user-select:none;
font:13px -apple-system,"Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;
background:linear-gradient(180deg,#121218,#0b0b0f)}
.row{display:flex;align-items:center;gap:8px;padding:0 12px}
#top{height:46px}
#tabs{height:36px;gap:4px;overflow:hidden;padding:0 8px 4px;border-top:1px solid var(--line)}
body.panel #tabs,body.panel #nav{display:none}
.brand{display:flex;align-items:center;gap:8px;font-weight:700;font-size:14px;letter-spacing:-.01em;
margin-right:4px;white-space:nowrap}
.brand i{width:24px;height:24px;border-radius:7px;display:grid;place-items:center;font-style:normal;
color:#fff;background:linear-gradient(135deg,var(--accent),#bf5af2);
box-shadow:0 2px 8px rgba(10,132,255,.35),inset 0 1px 0 rgba(255,255,255,.35)}
svg{fill:none;stroke:currentColor;stroke-linecap:round;stroke-linejoin:round}
.brand svg{width:16px;height:16px;stroke-width:1.9}
.modes{display:flex;background:var(--fill);border-radius:9px;padding:2px;flex:none}
.modes button{border:0;background:none;color:var(--text);padding:5px 16px;border-radius:7px;
font:inherit;font-weight:500;cursor:pointer;transition:background .2s ease}
.modes button.on{background:rgba(99,99,102,.75);font-weight:650;
box-shadow:0 2px 6px rgba(0,0,0,.3),inset 0 1px 0 rgba(255,255,255,.12)}
#nav{flex:1;display:flex;align-items:center;gap:4px;min-width:0}
.icon{width:30px;height:30px;border:0;border-radius:50%;background:none;color:var(--accent);
font-size:16px;cursor:pointer;flex:none;display:grid;place-items:center;
transition:background .15s ease,transform .12s ease}
.icon svg{width:18px;height:18px;stroke-width:2.2}
.icon:active:not(:disabled){transform:scale(.92)}
.icon:hover:not(:disabled){background:var(--fill)}
.icon:disabled{color:rgba(235,235,245,.25);cursor:default}
#address{flex:1;min-width:0;height:30px;border:0;border-radius:999px;background:var(--fill);
color:var(--text);padding:0 14px;font:inherit;user-select:text;text-align:center}
#address:focus{outline:2px solid var(--accent);outline-offset:0;text-align:left;background:var(--fill2)}
.spacer{flex:1}
body:not(.panel) .spacer{display:none}
#status{display:flex;align-items:center;gap:7px;color:var(--dim);max-width:360px;flex:none;
white-space:nowrap;overflow:hidden;text-overflow:ellipsis;background:var(--fill);border-radius:999px;
padding:5px 12px 5px 10px}
#dot{width:8px;height:8px;border-radius:50%;background:var(--warn);flex:none}
#dot.ok{background:var(--ok);box-shadow:0 0 0 3px rgba(48,209,88,.2)}
#dot.warn{background:var(--warn)}#dot.bad{background:var(--bad)}
#status.act{cursor:pointer;color:var(--text);background:rgba(255,69,58,.22);font-weight:600}
#status.act:hover{background:rgba(255,69,58,.32)}
.tab{display:flex;align-items:center;gap:6px;height:28px;min-width:60px;max-width:220px;flex:0 1 220px;
padding:0 6px 0 11px;border-radius:999px;color:var(--dim);cursor:pointer;
transition:background .15s ease,color .15s ease}
.tab:hover{background:var(--fill)}
.tab.on{background:var(--fill2);color:var(--text);font-weight:600;
box-shadow:inset 0 1px 0 rgba(255,255,255,.08)}
.tab .name{flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tab.sleep:not(.on) .name{opacity:.5}
.tab.sleep:not(.on) .pin{opacity:.45}
.tab .pin{color:var(--accent);font-size:9px;flex:none}
.tab .x{border:0;background:none;color:var(--dim);width:18px;height:18px;border-radius:50%;
cursor:pointer;line-height:1;flex:none}
.tab .x:hover{background:var(--fill2);color:var(--text)}
#plus{width:28px;height:28px;font-size:18px}
body{background:#101a29;--accent:#66ddc4;--fill:#1d2b3e;--fill2:#283c52}
.brand i{background:#197964;box-shadow:none}
.modes button.on,.tab.on{background:#224b4c;color:#adffec;box-shadow:none}
#status,#address,.tab{border-radius:8px}
#status{max-width:24vw}#status-text{overflow:hidden;text-overflow:ellipsis}
#strip{display:flex;align-items:center;height:36px;border-top:1px solid var(--line);padding:0 7px;gap:4px}
body.panel #strip,[hidden]{display:none!important}
#tabs{overflow-x:auto;scrollbar-width:none;border:0;flex:1;min-width:0;padding:0;height:34px}
.tab{min-width:136px;max-width:190px}
#find{width:clamp(105px,15vw,190px);background:var(--fill);color:white;border:0;border-radius:7px;
padding:6px 10px;user-select:text;font:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
@media(max-width:850px){.brand{display:none}.modes button{padding:5px 8px}.row{gap:3px;padding:0 4px}}
</style></head>
<body class="panel">
<div id="top" class="row">
  <div class="brand"><i><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="8" width="16" height="11" rx="4"/><path d="M12 8V5"/><circle cx="12" cy="3.8" r="1.3"/><circle cx="9" cy="13.5" r="1.5" fill="currentColor" stroke="none"/><circle cx="15" cy="13.5" r="1.5" fill="currentColor" stroke="none"/><path d="M9.5 16.6h5"/></svg></i>""" + APP_NAME + r"""</div>
  <div class="modes"><button id="m-panel" class="on">Панель</button><button id="m-browser">Браузер</button></div>
  <div id="nav">
    <button class="icon" id="back" title="Назад" aria-label="Назад"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg></button>
    <button class="icon" id="forward" title="Вперёд" aria-label="Вперёд"><svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg></button>
    <button class="icon" id="reload" title="Обновить" aria-label="Обновить"><svg viewBox="0 0 24 24"><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4.6h-4.6"/></svg></button>
    <input id="address" placeholder="Адрес или поиск" spellcheck="false">
  </div>
  <div class="spacer"></div>
  <div id="status" title=""><span id="dot"></span><span id="status-text">Запуск…</span></div>
</div>
<div id="strip">
<input id="find" type="search" placeholder="Найти вкладку" aria-label="Найти вкладку">
<button id="prev" class="icon" title="Вкладки левее">‹</button>
<div id="tabs" class="row"></div>
<button id="next" class="icon" title="Вкладки правее">›</button>
<button id="plus" class="icon" title="Новая вкладка">+</button></div>
<script>
const $ = (id) => document.getElementById(id);
const post = (type, data) => chrome.webview.postMessage({type, ...(data || {})});
let editing = false, currentUrl = '';

function tabNode(tab) {
  const node = document.createElement('div');
  node.className = 'tab' + (tab.active ? ' on' : '') + (tab.asleep ? ' sleep' : '');
  node.title = tab.asleep ? tab.url + '\n\nСпит, чтобы не занимать память, — загрузится при нажатии'
                          : tab.url;
  if (tab.pinned) {
    const pin = document.createElement('span');
    pin.className = 'pin';
    pin.textContent = tab.lane ? '○' : '●';
    pin.title = tab.lane ? 'Вкладка направления: выдача по этому маршруту'
                         : 'Вкладка биржи: через неё бот берёт вход';
    node.append(pin);
  }
  const name = document.createElement('span');
  name.className = 'name';
  name.textContent = tab.title || 'Новая вкладка';
  node.append(name);
  if (!tab.pinned) {
    const close = document.createElement('button');
    close.className = 'x';
    close.textContent = '×';
    close.title = 'Закрыть вкладку';
    close.onclick = (event) => { event.stopPropagation(); post('tab.close', {id: tab.id}); };
    node.append(close);
  }
  node.tabIndex = 0;
  node.setAttribute('role','tab');
  node.setAttribute('aria-selected',String(tab.active));
  node.onclick = () => {
    $('find').value = '';
    filterTabs();
    post('tab.select', {id: tab.id});
  };
  node.onkeydown = e => {
    if (e.target === node && ['Enter',' '].includes(e.key)) { e.preventDefault(); node.click(); }
  };
  return node;
}

let lastTabs = '', activeId = null;
function filterTabs() {
  const query = $('find').value.trim().toLowerCase();
  let count = 0;
  for (const tab of $('tabs').children) {
    tab.hidden = !tab.querySelector('.name').textContent.toLowerCase().includes(query);
    if (!tab.hidden) count++;
  }
  $('find').title = 'Вкладок: ' + count;
}
$('find').oninput = filterTabs;
$('find').onkeydown = e => {
  if (e.key === 'Enter') $('tabs').querySelector('.tab:not([hidden])')?.click();
  if (e.key === 'Escape') { $('find').value = ''; filterTabs(); }
};
$('prev').onclick = () => $('tabs').scrollBy(-300,0);
$('next').onclick = () => $('tabs').scrollBy(300,0);
$('plus').onclick = () => post('tab.new');
$('tabs').onwheel = e => { if (e.deltaY) { e.preventDefault(); $('tabs').scrollLeft += e.deltaY; } };
function render(state) {
  document.body.className = state.mode === 'panel' ? 'panel' : 'browser';
  $('m-panel').classList.toggle('on', state.mode === 'panel');
  $('m-browser').classList.toggle('on', state.mode !== 'panel');
  const strip = $('tabs');
  const signature = JSON.stringify(state.tabs);
  if (signature !== lastTabs) {
    lastTabs = signature;
    strip.replaceChildren(...state.tabs.map(tabNode));
    filterTabs();
  }
  const selected = state.mode === 'panel' ? null : state.tabs.find(tab => tab.active)?.id;
  if (selected !== activeId) {
    activeId = selected;
    $('find').value = '';
    filterTabs();
    strip.querySelector('.on')?.scrollIntoView({inline:'nearest',block:'nearest'});
  }
  $('back').disabled = !state.canBack;
  $('forward').disabled = !state.canForward;
  currentUrl = state.url === 'about:blank' ? '' : (state.url || '');
  if (!editing) $('address').value = currentUrl;
  $('dot').className = state.bot.level;
  $('status-text').textContent = state.bot.text;
  const slug = state.bot.slug || '';
  $('status').classList.toggle('act', !!slug);
  $('status').title = state.bot.text + (slug ? '\n\nНажмите — откроется вкладка входа' : '');
  $('status').onclick = slug ? () => post('attention', {slug}) : null;
}

chrome.webview.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'state') render(event.data);
  if (event.data && event.data.type === 'focus-address') { $('address').focus(); $('address').select(); }
});
$('m-panel').onclick = () => post('mode', {mode: 'panel'});
$('m-browser').onclick = () => post('mode', {mode: 'browser'});
$('back').onclick = () => post('back');
$('forward').onclick = () => post('forward');
$('reload').onclick = () => post('reload');
$('address').onfocus = (event) => { editing = true; event.target.select(); };
$('address').onblur = () => { editing = false; };
$('address').onkeydown = (event) => {
  if (event.key === 'Enter') {
    post('nav', {url: event.target.value});
    event.target.blur();
  } else if (event.key === 'Escape') {
    event.target.value = currentUrl;
    event.target.blur();
  }
};
post('ready');
</script></body></html>
"""

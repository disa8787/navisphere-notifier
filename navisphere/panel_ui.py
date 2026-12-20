"""Страница настроек внутри окна программы: грузы, биржи, маршруты, правила, браузер, журнал.

Отдаёт её движок (`webserver`), данные — через тот же `webapi`, что и у меню в Telegram.
Команды браузеру (открыть вкладку, история, очистка) идут сообщениями окну.

Заголовки, города и адреса приходят с чужих сайтов: на страницу они попадают только
через textContent, и открываются лишь адреса http и https.
"""

from .brand import APP_NAME

PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>""" + APP_NAME + r"""</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#12141a;--card:#191c24;--line:#2a2e39;--text:#e8eaf0;--dim:#9aa3b2;--faint:#6b7280;
--accent:#4f8cff;--hover:#262a35;--ok:#3ecf8e;--warn:#f2b84b;--bad:#ff6b6b;--hot:#ff8a4c}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--text);
font:14px/1.45 "Segoe UI",system-ui,sans-serif}
#app{display:flex;height:100%}
nav{width:176px;flex:none;padding:12px 8px;border-right:1px solid var(--line);display:flex;
flex-direction:column;gap:2px}
nav button{display:flex;align-items:center;justify-content:space-between;width:100%;border:0;
background:none;color:var(--dim);padding:9px 12px;border-radius:8px;font:inherit;text-align:left;
cursor:pointer}
nav button:hover{background:var(--hover);color:var(--text)}
nav button.on{background:var(--hover);color:var(--text);font-weight:600}
.badge{background:var(--bad);color:#14161c;border-radius:9px;padding:0 6px;font-size:11px;font-weight:700}
.badge.warn{background:var(--warn)}
main{flex:1;overflow:auto;padding:20px 24px 40px;min-width:0}
h1{font-size:20px;margin:0 0 4px;font-weight:600}
.sub{color:var(--dim);margin:0 0 16px}
h2{font-size:13px;font-weight:600;color:var(--dim);margin:22px 0 8px;text-transform:uppercase;letter-spacing:.4px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:8px}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.grow{flex:1;min-width:0}
.title{font-weight:600}
.meta{color:var(--dim);font-size:13px}
.faint{color:var(--faint)}
button.b{border:1px solid var(--line);background:var(--hover);color:var(--text);border-radius:7px;
padding:6px 12px;font:inherit;font-size:13px;cursor:pointer}
button.b:hover{border-color:#454b5a}
button.b.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button.b.danger{color:var(--bad)}
button.b.armed{background:var(--bad);border-color:var(--bad);color:#14161c}
button.b:disabled{opacity:.5;cursor:default}
input,select{background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:7px;
padding:6px 9px;font:inherit;font-size:13px}
input:focus,select:focus{outline:2px solid var(--accent);outline-offset:-1px}
input.num{width:80px}
.chip{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:14px;
padding:3px 11px;font-size:12px;cursor:pointer;background:none;color:var(--dim);font-family:inherit}
.chip.on{background:rgba(79,140,255,.16);border-color:var(--accent);color:var(--text)}
.chip.wait{border-style:dashed;cursor:default}
.pill{font-size:12px;padding:2px 9px;border-radius:10px;background:var(--hover);color:var(--dim);white-space:nowrap}
.pill.ok{background:rgba(62,207,142,.14);color:var(--ok)}
.pill.warn{background:rgba(242,184,75,.14);color:var(--warn)}
.pill.bad{background:rgba(255,107,107,.14);color:var(--bad)}
.rate{font-weight:600;white-space:nowrap}
.hot{color:var(--hot)}
.switch{position:relative;display:inline-block;width:38px;height:22px;flex:none}
.switch input{opacity:0;width:0;height:0}
.switch i{position:absolute;inset:0;background:#3a3f4d;border-radius:11px;cursor:pointer;transition:.15s}
.switch i:before{content:"";position:absolute;width:18px;height:18px;left:2px;top:2px;background:#fff;
border-radius:50%;transition:.15s}
.switch input:checked+i{background:var(--accent)}
.switch input:checked+i:before{transform:translateX(16px)}
.field{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 0;
border-top:1px solid var(--line)}
.field:first-child{border-top:0}
pre{white-space:pre-wrap;word-break:break-word;font:12px/1.5 Consolas,monospace;color:var(--dim);margin:0}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#2b303c;
border:1px solid var(--line);border-radius:9px;padding:9px 16px;opacity:0;transition:opacity .2s;
pointer-events:none;max-width:70%;z-index:5}
#toast.show{opacity:1}
#toast.err{border-color:var(--bad);color:var(--bad)}
.empty{color:var(--dim);padding:26px;text-align:center}
a.link{color:var(--accent);cursor:pointer;text-decoration:none}
a.link:hover{text-decoration:underline}
</style></head><body>
<div id="app">
  <nav id="nav"></nav>
  <main id="main"></main>
</div>
<div id="toast"></div>
<script>
const KEY = new URLSearchParams(location.search).get('key') || '';
const HOST = window.chrome && window.chrome.webview ? window.chrome.webview : null;
const SECTIONS = [['loads','Грузы'],['boards','Биржи'],['routes','Маршруты'],['rules','Правила'],
                  ['browser','Браузер'],['log','Журнал']];
let section = 'boards';
let lastDrawn = '';
let filter = {board:'', text:''};
let hostListener = null;

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (name === 'class') node.className = value;
    else if (name.startsWith('on')) node[name] = value;
    else if (name === 'value' || name === 'checked' || name === 'disabled') node[name] = value;
    else if (value !== null && value !== undefined) node.setAttribute(name, value);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {method:'POST',
    headers:{'content-type':'application/json'}, body:JSON.stringify(body)};
  const response = await fetch(path + '?key=' + encodeURIComponent(KEY), options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || ('Ошибка ' + response.status));
  return data;
}

let toastTimer = null;
function toast(text, bad) {
  const node = document.getElementById('toast');
  node.textContent = text;
  node.className = 'show' + (bad ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.className = ''; }, bad ? 6000 : 2500);
}

async function act(path, body, done) {
  try {
    const data = await api(path, body);
    if (done) toast(done);
    lastDrawn = '';
    await refresh();
    return data;
  } catch (error) { toast(error.message, true); return null; }
}

function openUrl(url) {
  if (!/^https?:\/\//i.test(url)) return;
  if (HOST) HOST.postMessage({type:'open', url});
  else window.open(url, '_blank', 'noopener');
}

function ago(seconds) {
  const value = Math.max(0, Math.floor(seconds));
  if (value < 60) return value + ' с назад';
  if (value < 3600) return Math.floor(value / 60) + ' мин назад';
  if (value < 86400) return Math.floor(value / 3600) + ' ч назад';
  return Math.floor(value / 86400) + ' дн назад';
}

let navDrawn = '';
function drawNav(state) {
  const failed = (state && state.status && state.status.failed || []).length;
  // Перерисовка посреди нажатия съедала бы клик: только когда что-то поменялось.
  if (navDrawn === section + '|' + failed) return;
  navDrawn = section + '|' + failed;
  document.getElementById('nav').replaceChildren(...SECTIONS.map(([id, name]) =>
    h('button', {class: id === section ? 'on' : '', onclick: () => go(id)}, name,
      id === 'boards' && failed ? h('span', {class:'badge warn'}, failed) : null)));
}

function go(id) { section = id; lastDrawn = ''; navDrawn = ''; refresh(); }

function draw(key, ...nodes) {
  if (key === lastDrawn) return;
  const active = document.activeElement;
  if (active && ['INPUT','SELECT'].includes(active.tagName) && key.split('|')[0] === lastDrawn.split('|')[0]
      && !active.dataset.free) return;       // человек печатает — не сбиваем
  lastDrawn = key;
  const main = document.getElementById('main');
  const top = main.scrollTop;
  main.replaceChildren(...nodes.flat(Infinity).filter(Boolean));
  main.scrollTop = top;
}

// ---------------------------------------------------------------- грузы

function loadCard(item) {
  const facts = [item.pickup, item.miles && (item.miles + ' mi'), item.weight && (item.weight + ' lb'),
                 item.equipment, item.booking].filter(Boolean).join(' · ');
  const mark = item.why === 'again' ? '♻️ снова на борде' : item.why === 'changed' ? 'сменил статус' : '';
  return h('div', {class:'card'}, h('div', {class:'row'},
    h('div', {class:'grow'},
      h('div', {class:'title' + (item.hot ? ' hot' : '')}, (item.hot ? '🔥 ' : ''),
        (item.origin || '?') + ' → ' + (item.destination || '?')),
      h('div', {class:'meta'}, facts),
      h('div', {class:'meta faint'}, item.board, item.load_id ? ' · #' + item.load_id : '',
        ' · ', ago(Date.now() / 1000 - item.at), mark ? ' · ' + mark : '')),
    h('div', {class:'rate'}, item.rate || 'ставка не указана',
      item.rpm ? h('div', {class:'meta'}, '$' + Number(item.rpm).toFixed(2) + '/mi') : null),
    item.url ? h('button', {class:'b primary', onclick: () => openUrl(item.url)}, 'Открыть') : null));
}

async function drawLoads() {
  const {loads} = await api('/api/loads');
  const boards = [...new Set(loads.map((item) => item.board).filter(Boolean))].sort();
  const text = filter.text.toLowerCase();
  const shown = loads.filter((item) => (!filter.board || item.board === filter.board) && (!text ||
    (item.origin + ' ' + item.destination + ' ' + item.load_id + ' ' + item.lane).toLowerCase().includes(text)));
  draw('loads|' + JSON.stringify([shown.slice(0, 200), boards, Math.floor(Date.now() / 30000)]),
    h('h1', null, 'Грузы'),
    h('p', {class:'sub'}, 'Что бот прислал в Telegram, свежие сверху. «Открыть» — во встроенном браузере.'),
    h('div', {class:'row', style:'margin-bottom:12px'},
      h('select', {onchange: (event) => { filter.board = event.target.value; lastDrawn = ''; refresh(); }},
        h('option', {value:''}, 'Все биржи'),
        boards.map((name) => {
          const option = h('option', {value:name}, name);
          option.selected = name === filter.board;
          return option;
        })),
      h('input', {placeholder:'Город, номер груза…', value:filter.text, 'data-free':'1',
        oninput: (event) => { filter.text = event.target.value; lastDrawn = ''; refresh(); }})),
    shown.length ? shown.slice(0, 200).map(loadCard)
                 : h('div', {class:'empty'}, loads.length ? 'По этому отбору грузов нет.'
                                                          : 'Пока пусто — новые грузы появятся здесь.'));
}

// ---------------------------------------------------------------- биржи

function boardPill(source, status) {
  if (!source.enabled) return h('span', {class:'pill'}, 'выключена');
  const reason = (status.reasons || {})[source.name];
  if ((status.failed || []).includes(source.name)) return h('span', {class:'pill warn', title:reason || ''}, 'не читается');
  if (source.last_loads === undefined || source.last_loads === null) return h('span', {class:'pill'}, 'ждёт чтения');
  return h('span', {class:'pill ok'}, 'читается · ' + source.last_loads + ' грузов');
}

function switcher(checked, change) {
  return h('label', {class:'switch'},
    h('input', {type:'checkbox', checked, onchange: (event) => change(event.target.checked)}), h('i'));
}

function boardCard(source, status) {
  const reason = (status.failed || []).includes(source.name) ? (status.reasons || {})[source.name] : '';
  return h('div', {class:'card'},
    h('div', {class:'row'},
      h('div', {class:'grow'},
        h('div', {class:'row'}, h('span', {class:'title'}, source.name), boardPill(source, status)),
        reason ? h('div', {class:'meta', style:'margin-top:4px;color:var(--warn)'}, reason) : null),
      HOST ? h('button', {class:'b', onclick: () => HOST.postMessage({type:'open-board', slug:source.slug})},
               reason ? 'Открыть и войти' : 'Открыть') : null,
      switcher(source.enabled, (on) => act('/api/board', {slug:source.slug, enabled:on},
                                           on ? 'Биржа включена' : 'Биржа выключена'))),
    h('div', {class:'row meta', style:'margin-top:10px;gap:18px'},
      h('label', {class:'row', style:'gap:6px'}, 'Читать не чаще, с:',
        h('input', {class:'num', type:'number', min:0, max:3600, value:source.min_interval_seconds || 0,
          onchange: (event) => act('/api/board', {slug:source.slug, min_interval_seconds:event.target.value},
                                   'Интервал сохранён')})),
      h('label', {class:'row', style:'gap:6px', title:'Если вход кончился, бот нажимает «Войти», когда браузер сам подставил сохранённый пароль. Не больше одной попытки в час. Код и капча — всегда за вами.'},
        switcher(source.autologin, (on) => act('/api/board', {slug:source.slug, autologin:on},
                                               on ? 'Автовход включён' : 'Автовход выключен')),
        'Автовход'),
      h('span', {class:'faint'}, source.lanes.length + ' направл.')));
}

async function drawBoards() {
  const state = await api('/api/state');
  drawNav(state);
  const status = state.status || {};
  const line = status.at ? `Последний цикл ${ago(state.now - status.at)}: всего ${status.total}, новых ${status.new}, отправлено ${status.sent}.`
                         : 'Первый поиск ещё не закончился.';
  draw('boards|' + JSON.stringify([state.sources, status.failed, status.reasons, state.pause]),
    h('h1', null, 'Биржи'),
    h('p', {class:'sub'}, line),
    state.pause && state.pause.paused ? h('div', {class:'card row'},
      h('span', {class:'grow'}, '⏸ ', state.pause.note),
      h('button', {class:'b', onclick: () => act('/api/resume', {}, 'Снова присылаю грузы')}, 'Снять паузу')) : null,
    state.sources.map((source) => boardCard(source, status)));
}

// ---------------------------------------------------------------- маршруты

function routeCard(route, boards) {
  const chips = boards.map((board) => {
    const on = route.boards.includes(board.slug);
    if (route.queued.includes(board.slug) || route.queued.includes('все биржи'))
      return h('span', {class:'chip wait'}, '⏳ ', board.short);
    return h('button', {class:'chip' + (on ? ' on' : ''),
      title: on ? 'Убрать маршрут с этой биржи' : 'Поставить маршрут и на эту биржу',
      onclick: () => act('/api/route/board', {name:route.name, slug:board.slug, on:!on},
                         on ? 'Убрал с ' + board.short : 'Ставлю на ' + board.short + ' — появится через минуту')},
      on ? '✓ ' : '+ ', board.short);
  });
  const radius = (end, label, value) => h('label', {class:'row', style:'gap:6px'}, label,
    h('input', {class:'num', type:'number', min:10, max:500, step:25, value: value || '',
      onchange: (event) => act('/api/settings/radius', {route:route.name, [end]:event.target.value},
                               'Радиус сохранён')}), 'mi');
  const remove = h('button', {class:'b danger'}, 'Удалить');
  remove.onclick = () => {
    if (!remove.classList.contains('armed')) {
      remove.classList.add('armed');
      remove.textContent = 'Точно удалить?';
      setTimeout(() => { remove.classList.remove('armed'); remove.textContent = 'Удалить'; }, 4000);
      return;
    }
    act('/api/route/delete', {name:route.name}, 'Маршрут удалён');
  };
  return h('div', {class:'card'},
    h('div', {class:'row'},
      h('div', {class:'grow title'}, route.name),
      route.paused ? h('span', {class:'pill warn'}, 'на паузе') : null,
      h('button', {class:'b', onclick: () => act('/api/route/pause', {name:route.name, paused:!route.paused},
        route.paused ? 'Снова ищу — пришлю лучшее из выдачи' : 'На паузе')}, route.paused ? 'Искать снова' : 'Пауза'),
      route.reversible ? h('button', {class:'b', onclick: async () => {
        const data = await act('/api/route/reverse', {name:route.name});
        if (data) toast(data.existed ? 'Обратный уже есть' : 'Ставлю обратный: ' + data.name);
      }}, 'Обратный') : null,
      remove),
    h('div', {class:'row', style:'margin-top:10px'}, chips),
    h('div', {class:'row meta', style:'margin-top:10px;gap:16px'},
      radius('origin', 'Откуда', route.origin), radius('destination', 'Куда', route.destination)));
}

async function drawRoutes() {
  const data = await api('/api/routes');
  const origin = h('input', {placeholder:'Откуда: Joliet, IL', style:'flex:1;min-width:150px'});
  const destination = h('input', {placeholder:'Куда: Laredo, TX', style:'flex:1;min-width:150px'});
  const add = async () => {
    if (!origin.value.trim() || !destination.value.trim()) { toast('Нужны оба города', true); return; }
    const done = await act('/api/route', {origin:origin.value, destination:destination.value},
                           'Ставлю на все биржи — появится через минуту');
    if (done) { origin.value = ''; destination.value = ''; }
  };
  destination.onkeydown = (event) => { if (event.key === 'Enter') add(); };
  draw('routes|' + JSON.stringify(data),
    h('h1', null, 'Маршруты'),
    h('p', {class:'sub'}, 'Один маршрут — на всех отмеченных биржах. Те же настройки есть в Telegram: /lanes.'),
    h('div', {class:'card row'}, origin, destination,
      h('button', {class:'b primary', onclick:add}, 'Добавить маршрут')),
    data.waiting.length ? h('p', {class:'meta'}, '⏳ Ставлю: ' + data.waiting.join('; ')) : null,
    data.routes.map((route) => routeCard(route, data.boards)));
}

// ---------------------------------------------------------------- правила

function fieldRow(label, hint, control) {
  return h('div', {class:'field'},
    h('div', null, h('div', null, label), hint ? h('div', {class:'meta faint'}, hint) : null), control);
}

async function drawRules() {
  const [data, state] = await Promise.all([api('/api/settings'), api('/api/state')]);
  const {rules, quiet, history} = data;
  const number = (key, step) => h('input', {class:'num', type:'number', min:0, step, value:rules[key] ?? 0,
    onchange: (event) => act('/api/settings/rules', {[key]:event.target.value}, 'Сохранено')});
  const quietSave = (changes) => act('/api/settings/quiet', {...quiet, ...changes}, 'Сохранено');
  const mode = h('select', {onchange: (event) => quietSave({mode:event.target.value})},
    h('option', {value:'hot_only'}, 'только 🔥'), h('option', {value:'silent'}, 'ничего'));
  mode.value = quiet.mode;
  draw('rules|' + JSON.stringify([rules, quiet, history, state.pause]),
    h('h1', null, 'Правила'),
    h('p', {class:'sub'}, 'Действуют на все биржи и маршруты со следующего поиска.'),
    h('div', {class:'card'},
      fieldRow('Вес до, lb', '0 — без ограничения', number('max_weight', 1000)),
      fieldRow('Ставка от, $/mi', '0 — любая', number('min_rate_per_mile', 0.1)),
      fieldRow('🔥 выгодный от, $/mi', '0 — не помечать', number('hot_rate_per_mile', 0.1))),
    h('h2', null, 'Тихие часы'),
    h('div', {class:'card'},
      fieldRow('Включены', 'Отложенное придёт утренней сводкой', switcher(quiet.enabled, (on) => quietSave({enabled:on}))),
      fieldRow('С', null, h('input', {type:'time', value:quiet.start, onchange: (event) => quietSave({start:event.target.value})})),
      fieldRow('До', null, h('input', {type:'time', value:quiet.end, onchange: (event) => quietSave({end:event.target.value})})),
      fieldRow('Что присылать ночью', null, mode)),
    h('h2', null, 'Пауза уведомлений'),
    h('div', {class:'card row'},
      h('span', {class:'grow'}, state.pause.paused ? '⏸ ' + state.pause.note : 'Грузы приходят в Telegram.'),
      state.pause.paused ? h('button', {class:'b', onclick: () => act('/api/resume', {}, 'Снова присылаю')}, 'Снять паузу')
        : [h('button', {class:'b', onclick: () => act('/api/pause', {hours:1}, 'Пауза на час')}, '1 час'),
           h('button', {class:'b', onclick: () => act('/api/pause', {hours:4}, 'Пауза на 4 часа')}, '4 часа'),
           h('button', {class:'b', onclick: () => act('/api/pause', {}, 'Пауза до включения')}, 'До включения')]),
    h('h2', null, 'История правок'),
    history.length ? history.slice(0, 10).map((entry) => h('div', {class:'card row'},
      h('div', {class:'grow'}, h('div', null, entry.reason), h('div', {class:'meta faint'}, entry.at)),
      h('button', {class:'b', onclick: () => act('/api/history/restore', {id:entry.id}, 'Настройки возвращены')}, 'Вернуть')))
      : h('div', {class:'empty'}, 'Правок ещё не было.'));
}

// ---------------------------------------------------------------- браузер

function drawBrowser() {
  if (!HOST) {
    draw('browser|none', h('h1', null, 'Браузер'),
         h('div', {class:'empty'}, 'Этот раздел работает только в окне программы.'));
    return;
  }
  if (lastDrawn.startsWith('browser|')) return;
  const list = h('div', null);
  const search = h('input', {placeholder:'Поиск по истории…', 'data-free':'1', style:'flex:1',
    oninput: (event) => HOST.postMessage({type:'history', query:event.target.value})});
  const arm = (text, done) => {
    const button = h('button', {class:'b danger'}, text);
    button.onclick = () => {
      if (!button.classList.contains('armed')) {
        button.classList.add('armed');
        button.textContent = 'Точно?';
        setTimeout(() => { button.classList.remove('armed'); button.textContent = text; }, 4000);
        return;
      }
      button.classList.remove('armed');
      button.textContent = text;
      done();
    };
    return button;
  };
  if (hostListener) HOST.removeEventListener('message', hostListener);
  hostListener = (event) => {
    const data = event.data || {};
    if (data.type === 'done') toast(data.text);
    if (data.type === 'history') {
      list.replaceChildren(...(data.items.length ? data.items.map((item) => h('div', {class:'card row'},
        h('div', {class:'grow', style:'overflow:hidden'},
          h('a', {class:'link', onclick: () => openUrl(item.url)}, item.title || item.url),
          h('div', {class:'meta faint', style:'overflow:hidden;white-space:nowrap;text-overflow:ellipsis'},
            ago(Date.now() / 1000 - item.at), ' · ', item.url))))
        : [h('div', {class:'empty'}, 'История пуста.')]));
    }
  };
  HOST.addEventListener('message', hostListener);
  draw('browser|main',
    h('h1', null, 'Браузер'),
    h('p', {class:'sub'}, 'Куки, кэш и входы хранятся в своей папке программы и переживают перезапуски.'),
    h('div', {class:'card row'},
      h('span', {class:'grow'}, 'Обслуживание'),
      arm('Очистить кэш', () => HOST.postMessage({type:'browser.clear', what:'cache'})),
      arm('Очистить куки и входы', () => HOST.postMessage({type:'browser.clear', what:'cookies'})),
      h('button', {class:'b', onclick: () => HOST.postMessage({type:'browser.restart'})}, 'Перезапустить браузер')),
    h('h2', null, 'История'),
    h('div', {class:'row', style:'margin-bottom:10px'}, search,
      arm('Очистить историю', () => HOST.postMessage({type:'history.clear'}))),
    list);
  HOST.postMessage({type:'history', query:''});
}

// ---------------------------------------------------------------- журнал

async function drawLog() {
  const data = await api('/api/log');
  draw('log|' + JSON.stringify(data.problems),
    h('h1', null, 'Журнал'),
    h('p', {class:'sub'}, 'Последние ошибки и хвост журнала. Весь журнал — в папке logs рядом с программой.'),
    h('h2', null, 'Предупреждения и ошибки'),
    h('div', {class:'card'}, data.problems.length ? h('pre', null, data.problems.join('\n'))
                                                  : h('span', {class:'meta'}, 'С запуска ошибок нет.')),
    h('h2', null, 'Журнал'),
    h('div', {class:'card'}, h('pre', null, data.tail || 'Журнал пуст.')));
}

// ---------------------------------------------------------------- такт

const DRAWERS = {loads:drawLoads, boards:drawBoards, routes:drawRoutes, rules:drawRules,
                 browser:drawBrowser, log:drawLog};

async function refresh() {
  try {
    if (section !== 'boards') drawNav(await api('/api/state'));
    await DRAWERS[section]();
  } catch (error) {
    draw('error|' + error.message, h('div', {class:'empty'}, 'Движок не отвечает: ' + error.message));
  }
}

drawNav(null);
refresh();
setInterval(refresh, 3000);
</script></body></html>
"""

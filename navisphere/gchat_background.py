"""Фон расширения «109 Bot → Google Chat»: держит чаты наготове и печатает в них.

Номер уходит из своей фоновой вкладки, а не из той, что у человека на экране: там он сам пишет
брокеру или листает чаты, и чужой текст, курсор и адрес трогать нельзя.

Чего здесь намеренно нет:
* пауз «на всякий случай» — ждём не время, а событие: текст появился в поле, кнопка
  отправки ожила, поле опустело;
* таймеров внутри страницы — в фоновой вкладке браузер их притормаживает (раз в секунду,
  а через пять минут — раз в минуту). Опрашивает сам фон расширения, а на время отправки
  вкладка считается видимой (`Emulation.setFocusEmulationEnabled`).
"""

from __future__ import annotations

# Общее для фона и окошка: номер чата, ссылка на него и его имя.
CHAT_JS = r"""// Общее для фона и окошка расширения. Файл создаёт бот.

// Номер чата из адреса: «…/room/AAA», «…/dm/AAA», «…/app/chat/AAA», «#chat/space/AAA».
function chatKey(url) {
  const address = String(url || '');
  if (!/^https:\/\/(chat|mail)\.google\.com\//.test(address)) return '';
  const found = /\/(?:room|dm|space|chat)\/([A-Za-z0-9_-]{6,})/.exec(address);
  return found ? found[1] : '';
}

// Ссылка, по которой этот чат откроется сам: адрес из Gmail переводим в Google Chat.
function chatLink(url) {
  const key = chatKey(url);
  if (!key) return '';
  const address = new URL(url);
  const account = /\/u\/([1-9][0-9]*)\//.exec(address.pathname);
  if (address.hostname === 'chat.google.com') {
    const path = address.pathname;
    return address.origin + path.slice(0, path.indexOf(key) + key.length);
  }
  if (account) return `https://chat.google.com/u/${account[1]}/app/chat/${key}`;
  return `https://chat.google.com/${/\/dm\//.test(url) ? 'dm' : 'room'}/${key}`;
}

// «(3) Mike Smith - Chat» → «Mike Smith»; безымянное («Google Chat») → пусто. Пока страница
// грузится, браузер пишет в заголовок её адрес — это тоже не имя.
function chatTitle(title) {
  const name = String(title || '')
    .replace(/^\s*\(\d+\+?\)\s*/, '')
    .replace(/\s+[-–—|]\s+(google\s+)?(chat|gmail|чат|workspace)\s*$/i, '')
    .trim();
  if (/^(https?:\/\/)?(chat|mail)\.google\.com(\/|$)/i.test(name)) return '';
  return /^(google\s+)?(chat|чат|gmail|home|главная|inbox|входящие)?$/i.test(name) ? '' : name;
}
"""

BACKGROUND_JS = r"""// 109 Bot → Google Chat. Файл создаёт бот — правки затрутся при запуске.
importScripts('config.js', 'chat.js');

const BRIDGE = `ws://127.0.0.1:${self.NAVISPHERE.port}/`;
const CHAT_TABS = ['https://chat.google.com/*', 'https://mail.google.com/*'];
const MAX_CHATS = 8;          // столько чатов держим открытыми: каждый — вкладка в памяти
const MAX_MADE = 16;          // больше своих вкладок не откроем, что бы ни делала страница
const OPEN_MS = 25000;        // столько ждём, что чат откроется
const DECIDE_MS = 5000;       // раньше не судим, что вместо чата — страница входа
const LOST_MS = 30000;        // столько чат может открываться без поля ввода
const FROZEN_MS = 1500;       // фоновая вкладка молчит дольше — «замёрзла», будим
const SHY_MS = 3000;          // столько ждём поле ввода в фоне; дальше показываем вкладку странице
const SETTLE_MS = 1000;       // адрес сменился только что — на странице может быть ещё прежний чат
const YOURS_MS = 5000;        // вы в нашей вкладке дольше — она ваша, для номеров откроем другую
const SEEN_MS = 600;          // столько ждём, что Google Chat увидел наш текст
const TYPE_TRIES = 3;         // поле осталось пустым — печатаем ещё раз, но не бесконечно
const NO_BUTTON_MS = 120;     // кнопку отправки не нашли — столько и ждём
const SENT_MS = 6000;         // столько ждём, что сообщение ушло
const ENTER_AGAIN_MS = 900;   // текст всё ещё в поле — Enter ещё раз
const HOLD_MS = 1500;         // после отправки вкладка ещё «на виду»: Google Chat дошлёт

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const why = (error) => String((error && error.message) || error);

// ------------------------------------------------------------------ связь с ботом

let socket = null;
let welcomed = false;
let retryMs = 1000;
let retryTimer = null;
const waiting = new Map();
let nextQuestion = 1;

function connect() {
  if (socket && socket.readyState <= WebSocket.OPEN) return;
  let mine;
  try { mine = new WebSocket(BRIDGE); } catch (error) { socket = null; return; }
  socket = mine;
  mine.onopen = () => {
    retryMs = 1000;
    mine.send(JSON.stringify({type: 'hello', key: self.NAVISPHERE.key,
                              version: chrome.runtime.getManifest().version}));
  };
  mine.onmessage = (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch (error) { return; }
    hear(message);
  };
  mine.onclose = () => {
    if (socket === mine) { socket = null; welcomed = false; lastReport = ''; }
    // Бот перезапускается — вернёмся, как только поднимется; дальше следит будильник.
    clearTimeout(retryTimer);
    retryTimer = setTimeout(connect, retryMs);
    retryMs = Math.min(retryMs * 2, 15000);
  };
  mine.onerror = () => {};
}

const online = () => Boolean(socket && socket.readyState === WebSocket.OPEN && welcomed);

function tell(message) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

function hear(message) {
  if (message.type === 'ping') {
    tell({type: 'pong'});
  } else if (message.type === 'post') {
    inLine(chatKey(message.url), () => handle(message));
  } else if (message.type === 'chats') {
    keep(message.urls);
  } else if (message.type === 'state') {
    const answer = waiting.get(message.id);
    if (answer) { waiting.delete(message.id); answer(message); }
  } else if (message.type === 'welcome') {
    welcomed = true;
    // Бот обновился и положил новые файлы — перезагружаемся с диска.
    if (message.version && message.version !== chrome.runtime.getManifest().version) {
      chrome.runtime.reload();
      return;
    }
    lastReport = '';
    reportSoon(0);
  }
}

// Окошко расширения спрашивает бота и меняет настройки.
async function askBot(question) {
  connect();
  for (let i = 0; i < 30 && !online(); i++) await sleep(100);
  if (!online()) return {offline: true};
  const id = 'q' + (nextQuestion++);
  return new Promise((resolve) => {
    const timer = setTimeout(() => { waiting.delete(id); resolve({offline: true}); }, 5000);
    waiting.set(id, (answer) => { clearTimeout(timer); resolve(answer); });
    tell(Object.assign({}, question, {id}));
  });
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message && ['state', 'autosend', 'assign'].includes(message.type)) {
    askBot(message).then(sendResponse);
    return true;
  }
  return false;
});

// ------------------------------------------------------------------ отправка

// У каждого чата своя очередь: чат одного брокера не ждёт чата другого.
const lines = new Map();

function inLine(key, work) {
  const last = (lines.get(key) || Promise.resolve()).then(work, work);
  lines.set(key, last);
  last.finally(() => { if (lines.get(key) === last) lines.delete(key); });
}

async function handle(job) {
  let result;
  try {
    result = await deliver(job);
  } catch (error) {
    result = {ok: false, reason: why(error)};
  }
  tell({type: 'done', id: job.id, ok: Boolean(result.ok), reason: result.reason || ''});
}

async function deliver(job) {
  const key = chatKey(job.url);
  if (!key) return {ok: false, reason: 'в ссылке на чат нет номера чата'};
  const deadline = Date.now() + OPEN_MS;
  let typed = 0;                  // сколько раз печатали, а текст в поле не появился
  let reason = 'во вкладке Google Chat нет поля ввода — войдите в Google и откройте чат';
  while (Date.now() < deadline && typed < TYPE_TRIES) {
    let draft = null;
    let again = false;
    for await (const place of places(key)) {
      const result = await write(place, job.text);
      if (result.again) {         // ничего не ушло, а страница ещё рисуется
        again = true;
        reason = result.reason;
        typed += result.typed ? 1 : 0;
      } else if (result.draft) {
        draft = result;           // здесь пишете вы — нужна другая вкладка
      } else {
        return result;
      }
    }
    if (again) { await sleep(100); continue; }
    const state = await needLogin() ? 'login' : await openChat({key, url: job.url});
    const mine = opened.get(key);
    const coming = state === 'loading' || (state === 'open' && mine && !mine.worked);
    if (draft && !coming) return draft;
    if (state === 'login') {
      return {ok: false, reason: 'Google просит войти — войдите в Google в этом браузере и откройте чат'};
    }
    if (state === 'lost') {
      return {ok: false, reason: 'вместо чата Google открыл другую страницу — проверьте ссылку на чат и учётную запись'};
    }
    if (!state && made.size >= MAX_MADE) {
      return {ok: false, reason: 'накопилось слишком много вкладок Google Chat — закройте лишние'};
    }
    await sleep(150);
  }
  return {ok: false, reason};
}

// Вкладки этого чата, где уже можно писать. Сначала фоновые: на экране работаете вы.
async function* places(key) {
  const tabs = await tabsOf(key);
  for (const tab of tabs.sort((one, two) => one.active - two.active)) {
    if (tab.discarded) { await stay(tab); continue; }
    const now = where.get(tab.id);
    if (now && Date.now() - now.since < SETTLE_MS) continue;
    const frame = await composeFrame(tab.id);
    if (frame !== null) { works(key, tab.id); yield {tabId: tab.id, frame}; }
  }
}

// Печатает в один чат. `again` — ничего не отправлено, можно пробовать ещё раз.
async function write(place, text) {
  const target = {tabId: place.tabId, frameIds: [place.frame]};
  const ready = await inFrame(target, prepareBox, [text]).catch(() => null);
  if (!ready) return {ok: false, again: true, reason: 'вкладка Google Chat не ответила'};
  if (!ready.ok) return ready;
  const refused = (error) => ({ok: false, reason: 'браузер не дал напечатать (' + why(error) +
                                                  ') — закройте DevTools на вкладке Google Chat'});
  try { await hold(place.tabId); } catch (error) { return refused(error); }
  let result;
  try {
    result = await type(target, place.tabId, text);
  } catch (error) {
    result = refused(error);
  }
  if (!result.ok && !result.typed) await inFrame(target, removeOurText, [text]).catch(() => {});
  letGo(place.tabId);
  return result;
}

async function type(target, tabId, text) {
  await command(tabId, 'Input.insertText', {text});
  const box = await landed(target, text);
  if (box === 'no') {
    return {ok: false, again: true, typed: true,
            reason: 'Google Chat не принял текст — поле ввода осталось пустым'};
  }
  await pressEnter(tabId);
  return gone(target, tabId, text, box === 'ours');
}

// Попал ли текст в поле: 'ours' — он там, и кнопка отправки ожила; 'other' — поле не пустое, но
// Google Chat записал текст по-своему; 'no' — пусто: Enter жать нечего, и «ушло» говорить нельзя.
// Кнопку не нашли — ждём чуть-чуть и жмём Enter: не примет — нажмём ещё раз.
async function landed(target, text) {
  const started = Date.now();
  let found = 'no';
  while (Date.now() - started < SEEN_MS) {
    const box = await inFrame(target, boxState, [text]).catch(() => null);
    found = !box || box.empty ? 'no' : box.text ? 'ours' : 'other';
    if (found === 'ours' && box.button === 'on') break;
    if (found === 'ours' && box.button === 'none' && Date.now() - started >= NO_BUTTON_MS) break;
    await sleep(10);
  }
  return found;
}

// Поле опустело — сообщение ушло. Не опустело — Enter ещё раз, потом сдаёмся. Само поле пропало —
// ждём, пока страница его вернёт: без него не узнать, ушло ли.
async function gone(target, tabId, text, ours) {
  const started = Date.now();
  let again = false;
  let here = false;
  while (Date.now() - started < SENT_MS) {
    const box = await inFrame(target, boxState, [text]).catch(() => null);
    here = Boolean(box && box.box);
    if (here && (ours ? !box.text : box.empty)) return {ok: true};
    if (here && !again && Date.now() - started > ENTER_AGAIN_MS) {
      again = true;
      await pressEnter(tabId).catch(() => {});
    }
    await sleep(20);
  }
  return {ok: false, reason: here
    ? 'Google Chat не принял сообщение — убрал его из поля ввода'
    : 'страница чата пропала сразу после отправки — проверьте чат: сообщение могло уйти, а могло и нет'};
}

async function inFrame(target, func, args) {
  const [run] = await chrome.scripting.executeScript({target, func, args});
  return run ? run.result : null;
}

const command = (tabId, method, params) => chrome.debugger.sendCommand({tabId}, method, params);

// Enter — настоящим событием браузера, как с клавиатуры.
async function pressEnter(tabId) {
  const enter = {key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13};
  await command(tabId, 'Input.dispatchKeyEvent', Object.assign({type: 'rawKeyDown'}, enter));
  await command(tabId, 'Input.dispatchKeyEvent',
    Object.assign({type: 'char', text: '\r', unmodifiedText: '\r'}, enter));
  await command(tabId, 'Input.dispatchKeyEvent', Object.assign({type: 'keyUp'}, enter));
}

// Пока держим вкладку, она работает как видимая: в фоне её таймеры еле тикают. Держать могут
// двое сразу (отправка и проверка «готов ли чат») — отпускаем, когда закончили оба.
const held = new Map();         // вкладка → {users, timer, attached}

async function attach(tabId) {
  await chrome.debugger.attach({tabId}, '1.3');
  await command(tabId, 'Emulation.setFocusEmulationEnabled', {enabled: true}).catch(() => {});
}

async function hold(tabId) {
  let now = held.get(tabId);
  if (!now) {
    now = {users: 0, timer: null, attached: attach(tabId)};
    held.set(tabId, now);
  }
  clearTimeout(now.timer);
  now.users++;
  try {
    await now.attached;
  } catch (error) {
    if (held.get(tabId) === now) held.delete(tabId);
    throw error;
  }
}

function letGo(tabId) {
  const now = held.get(tabId);
  if (!now || --now.users > 0) return;
  clearTimeout(now.timer);
  now.timer = setTimeout(() => {
    if (held.get(tabId) === now) held.delete(tabId);
    chrome.debugger.detach({tabId}).catch(() => {});
  }, HOLD_MS);
}

chrome.debugger.onDetach.addListener((source) => {
  const now = held.get(source.tabId);
  if (now) clearTimeout(now.timer);
  held.delete(source.tabId);
});

// ------------------------------------------------------------------ чаты наготове

let kept = [];                  // [{key, url}] — чаты брокеров из настроек бота
const opened = new Map();       // номер чата → {tabId, at, worked}: вкладки, что открыли мы
const made = new Set();         // все наши вкладки, которые ещё не закрыли
const opening = new Map();
let tending = Promise.resolve();

const chatTabs = async () =>
  (await chrome.tabs.query({url: CHAT_TABS})).filter((tab) => chatKey(tab.url));
const tabsOf = async (key) => (await chatTabs()).filter((tab) => chatKey(tab.url) === key);

function keep(urls) {
  const chats = new Map();
  for (const url of Array.isArray(urls) ? urls : []) {
    const key = chatKey(url);
    if (key && !chats.has(key)) chats.set(key, {key, url});
  }
  kept = [...chats.values()].slice(0, MAX_CHATS);
  tend();
}

function tend(chats) {
  const work = () => openMissing(chats || kept);
  tending = tending.then(work, work).catch(() => {});
  return tending;
}

function tendOnly(key) {
  const chats = kept.filter((chat) => chat.key === key);
  if (chats.length) tend(chats);
}

// Каждому чату — фоновая вкладка. Открываем по одному: если Google просит войти, вторая такая
// же вкладка не нужна.
async function openMissing(chats) {
  for (const chat of chats) {
    const tabs = await tabsOf(chat.key);
    for (const tab of tabs) await stay(tab);
    if (tabs.some((tab) => !tab.active)) continue;
    if (await needLogin()) break;
    await openChat(chat);
    for (let i = 0; i < 40 && await ourState(chat.key) === 'loading'; i++) await sleep(200);
  }
  reportSoon(0);
}

// Вкладка чата не должна засыпать: Chrome выгружает давно не открытые.
async function stay(tab) {
  if (tab.autoDiscardable !== false) {
    await chrome.tabs.update(tab.id, {autoDiscardable: false}).catch(() => {});
  }
  if (tab.discarded) await chrome.tabs.reload(tab.id).catch(() => {});
}

// Открывает чат в фоновой вкладке — один раз: пока наша вкладка жива и не на экране, второй
// не будет.
async function openChat(chat) {
  if (!opening.has(chat.key)) {
    opening.set(chat.key, newTab(chat).finally(() => opening.delete(chat.key)));
  }
  await opening.get(chat.key);
  return ourState(chat.key);
}

async function newTab(chat) {
  if (!['', 'yours'].includes(await ourState(chat.key)) || made.size >= MAX_MADE) return;
  let tab;
  try {
    tab = await chrome.tabs.create({url: chat.url, active: false});
  } catch (error) {                       // у браузера нет ни одного окна
    const made = await chrome.windows.create({url: chat.url, focused: false, state: 'minimized'});
    tab = made.tabs[0];
  }
  opened.set(chat.key, {tabId: tab.id, at: Date.now(), worked: false});
  made.add(tab.id);
  await chrome.tabs.update(tab.id, {autoDiscardable: false}).catch(() => {});
}

// Наша вкладка этого чата: '' — нет, 'loading', 'open', 'yours' — она у вас на экране,
// 'login' — Google просит войти, 'lost' — вместо чата другая страница.
async function ourState(key) {
  const ours = opened.get(key);
  if (!ours) return '';
  const tab = await chrome.tabs.get(ours.tabId).catch(() => null);
  if (tab && chatKey(tab.url) === key) return tab.active ? 'yours' : 'open';
  // Закрыли; или чат здесь уже работал, а теперь другая страница — из него ушёл человек.
  // Не работал — это Google сам увёл страницу (вход, не та учётная запись): вторая такая
  // же вкладка не поможет.
  if (!tab || ours.worked) { opened.delete(key); return ''; }
  if (tab.status !== 'complete' || Date.now() - ours.at < DECIDE_MS) return 'loading';
  return tab.url ? 'lost' : 'login';      // страницу входа нам видеть не положено
}

// В нашей вкладке появилось поле ввода: чат открылся.
function works(key, tabId) {
  const ours = opened.get(key);
  if (ours && ours.tabId === tabId) ours.worked = true;
}

async function needLogin() {
  for (const key of [...opened.keys()]) if (await ourState(key) === 'login') return true;
  return false;
}

// ------------------------------------------------------------------ какие чаты открыты

let lastReport = '';
let reportTimer = null;
let hadLogin = false;
let shown = new Set();
const where = new Map();        // вкладка → {key, since}: какой в ней чат и давно ли
const boxless = new Map();      // вкладка → с какого момента в ней нет поля ввода

function reportSoon(ms = 300) {
  clearTimeout(reportTimer);
  reportTimer = setTimeout(() => report().catch(() => {}), ms);
}

async function report() {
  const tabs = await chatTabs();
  const items = await Promise.all(tabs.map(async (tab) => (
    {key: chatKey(tab.url), url: chatLink(tab.url), title: await nameOf(tab), state: await stateOf(tab)})));
  shown = new Set(tabs.map((tab) => tab.id));
  for (const tab of tabs) if (!where.has(tab.id)) where.set(tab.id, {key: chatKey(tab.url), since: 0});
  for (const chat of kept) {
    if (items.some((item) => item.key === chat.key)) continue;
    const state = await ourState(chat.key);
    if (state) items.push({key: chat.key, url: chatLink(chat.url), title: '', state: state === 'open' ? 'loading' : state});
  }
  const message = JSON.stringify({type: 'tabs', items});
  if (online() && message !== lastReport) { lastReport = message; socket.send(message); }
  const login = items.some((item) => item.state === 'login');
  if (hadLogin && !login) tend();         // вошли — открываем остальные чаты
  hadLogin = login;
  // Открывается — скоро спросим снова. Спит — не спрашиваем: проснётся, браузер сам скажет.
  if (items.some((item) => item.state === 'loading')) reportSoon(700);
}

async function stateOf(tab) {
  if (tab.discarded) return 'asleep';
  const key = chatKey(tab.url);
  const lost = () => Date.now() - (boxless.get(tab.id) || Date.now()) >= LOST_MS;
  const rouse = !lost() && kept.some((chat) => chat.key === key);
  if (await composeFrame(tab.id, rouse) !== null) { works(key, tab.id); return 'ready'; }
  return lost() ? 'lost' : 'loading';
}

async function nameOf(tab) {
  const name = chatTitle(tab.title);
  if (name || tab.discarded) return name;
  const runs = await within(FROZEN_MS, chrome.scripting.executeScript(
    {target: {tabId: tab.id}, func: chatHeading}).catch(() => []));
  return runs && runs[0] ? String(runs[0].result || '') : '';
}

const ours = (tabId) => [...opened.values()].some((item) => item.tabId === tabId);

chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  const key = chatKey(tab.url);
  if (key || shown.has(tabId) || ours(tabId)) reportSoon();
  if (change.status === 'loading') boxless.delete(tabId);      // страница другая — и счёт с начала
  const before = where.get(tabId);
  if (!tab.url || (before && before.key === key)) return;
  where.set(tabId, {key, since: before ? Date.now() : 0});
  // Вы перешли здесь к другому чату, а был чат брокера: открываем ему вкладку сейчас — ждать
  // груза поздно, Google Chat открывается секунды.
  if (before && before.key) tendOnly(before.key);
});
// Побыли в нашей вкладке — она ваша: рядом нужна ещё одна. Открыли, чтобы закрыть, — не нужна.
chrome.tabs.onActivated.addListener(({tabId}) => {
  setTimeout(async () => {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (tab && tab.active) tendOnly(chatKey(tab.url));
  }, YOURS_MS);
});
chrome.tabs.onRemoved.addListener((tabId) => {
  where.delete(tabId);
  made.delete(tabId);
  boxless.delete(tabId);
  if (shown.has(tabId) || ours(tabId)) reportSoon();
});

// ------------------------------------------------------------------ поле ввода

// Ответ не позже чем через столько; иначе null.
const within = (ms, work) => Promise.race([work, sleep(ms).then(() => null)]);

// Фрейм, где поле ввода чата. Нет его — null.
//
// `rouse` — показать вкладку странице как видимую, если в фоне та молчит («замёрзла») или давно не
// рисует поле ввода: многие страницы рисуют себя, только пока на них смотрят. Браузер при этом
// показывает полоску отладки, поэтому ради чужих чатов этого не делаем.
async function composeFrame(tabId, rouse = true) {
  const look = () => within(FROZEN_MS, chrome.scripting.executeScript(
    {target: {tabId, allFrames: true}, func: composeArea}).catch(() => []));
  const biggest = (runs) => (runs || []).filter((run) => run.result > 0)
    .sort((one, two) => two.result - one.result)[0];
  const first = await look();
  let found = biggest(first);
  if (!found && rouse && (first === null || Date.now() - (boxless.get(tabId) || Date.now()) > SHY_MS)
      && await hold(tabId).then(() => true, () => false)) {
    found = biggest(await look());
    letGo(tabId);                 // ещё секунду с лишним на виду: спросим снова — продлим
  }
  if (found) { boxless.delete(tabId); return found.frameId; }
  if (!boxless.has(tabId)) boxless.set(tabId, Date.now());
  return null;
}

// --- Всё ниже выполняется внутри страницы Google Chat (каждая функция — сама по себе).

// Площадь самого большого видимого поля ввода в этом фрейме.
function composeArea() {
  const boxes = document.querySelectorAll(
    'div[role="textbox"][contenteditable="true"], [contenteditable="true"][aria-label]');
  let best = 0;
  for (const box of boxes) {
    const rect = box.getBoundingClientRect();
    best = Math.max(best, rect.width * Math.max(rect.height, 1));
  }
  return best;
}

// Имя чата из шапки страницы — когда в заголовке вкладки его нет.
function chatHeading() {
  for (const item of document.querySelectorAll('[role="main"] [role="heading"], [role="main"] h1, [role="main"] h2')) {
    const name = (item.innerText || '').trim().split('\n')[0];
    if (name && name.length < 80) return name;
  }
  return '';
}

// Готовит поле: пустое — ставит в него курсор; наш прошлый «номер - d» — стирает;
// чужой текст (черновик человека) — не трогает.
function prepareBox(text) {
  const area = (el) => { const r = el.getBoundingClientRect(); return r.width * Math.max(r.height, 1); };
  const box = [...document.querySelectorAll(
    'div[role="textbox"][contenteditable="true"], [contenteditable="true"][aria-label]')]
    .filter((el) => area(el) > 0).sort((a, b) => area(b) - area(a))[0];
  if (!box) return {ok: false, again: true, reason: 'нет поля ввода'};
  const clean = (value) => (value || '').replace(/[\u200b\u200c\u200d\ufeff]/g, '').trim();
  const now = clean(box.innerText);
  const hint = clean(box.getAttribute('aria-placeholder') || box.getAttribute('data-placeholder') || '');
  // «572859484 - d» → любой номер в том же виде: так выглядит только наш остаток.
  const ours = new RegExp('^' + clean(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/[0-9]+/g, '[0-9]+') + '$');
  box.focus();
  // Обрывок нашего же текста («572570412 -» — номер и начало « - d») тоже наш.
  const tail = clean(text).replace(/^[0-9]+/, '');
  const piece = /^([0-9]{5,})(.*)$/.exec(now);
  const ourPiece = Boolean(piece) && tail.startsWith(piece[2]);
  if (now && now !== hint) {
    if (!ours.test(now) && !ourPiece) {
      return {ok: false, draft: true, reason: `в поле ввода ваш текст «${now.slice(0, 40)}» — не трогаю его`};
    }
    document.execCommand('selectAll', false, null);
    document.execCommand('delete', false, null);
  }
  const range = document.createRange();
  range.selectNodeContents(box);
  range.collapse(false);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
  return {ok: true};
}

// Что сейчас в поле ввода: наш текст на месте? кнопка отправки живая ('on'), мёртвая
// ('off') или её не видно ('none')?
function boxState(text) {
  const area = (el) => { const r = el.getBoundingClientRect(); return r.width * Math.max(r.height, 1); };
  const clean = (value) => (value || '').replace(/[\u200b\u200c\u200d\ufeff]/g, '').trim();
  const box = [...document.querySelectorAll(
    'div[role="textbox"][contenteditable="true"], [contenteditable="true"][aria-label]')]
    .filter((el) => area(el) > 0).sort((a, b) => area(b) - area(a))[0];
  if (!box) return {box: false, text: false, empty: true, button: 'none'};
  const now = clean(box.innerText);
  const hint = clean(box.getAttribute('aria-placeholder') || box.getAttribute('data-placeholder') || '');
  let button = null;
  for (let up = box.parentElement, step = 0; up && step < 10 && !button; up = up.parentElement, step++) {
    button = [...up.querySelectorAll('button, [role="button"]')].find((el) => /^(send|отправ|надісл|enviar|envoyer|senden)/i
      .test(clean(el.getAttribute('aria-label') || el.getAttribute('data-tooltip') || el.title)));
  }
  const off = button && (button.disabled || button.getAttribute('aria-disabled') === 'true');
  return {box: true, text: now.includes(clean(text)), empty: !now || now === hint,
          button: button ? (off ? 'off' : 'on') : 'none'};
}

// Не отправилось — убираем свой текст, чтобы не оставлять мусор в поле.
function removeOurText(text) {
  const clean = (value) => (value || '').replace(/[\u200b\u200c\u200d\ufeff]/g, '').trim();
  for (const box of document.querySelectorAll('[contenteditable="true"]')) {
    if (clean(box.innerText) === clean(text)) {
      box.focus();
      document.execCommand('selectAll', false, null);
      document.execCommand('delete', false, null);
    }
  }
  return true;
}

// ------------------------------------------------------------------ не засыпать

async function wake() {
  connect();
  if (!online()) return;
  for (const tab of await chatTabs()) {
    if (kept.some((chat) => chat.key === chatKey(tab.url))) await stay(tab);
  }
  reportSoon(0);
}

chrome.alarms.create('navisphere-keepalive', {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(wake);
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
"""

"""Поведение страницы меню: вкладки, данные бота, оформление. Собирается в `webui.PAGE`.

Данные вставляются только текстом (`h()`), не HTML. Тема и цвет акцента хранятся в браузере
этого окна (`localStorage`), вкладка — тоже; без хранилища страница работает с тёмной темой.
"""

SCRIPT = r"""(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  // Вне Telegram его скрипт всё равно отвечает «светлая» — тогда слушаем систему.
  const inside = !!(tg && tg.platform && tg.platform !== "unknown");
  // Оформление: тема, цвет акцента, фон, стекло, размер текста… Хранится в этом окне (браузере).
  const THEMES = [
    { id: "dark", name: "Ночь", bg: "#050507", card: "rgba(48, 48, 56, .92)", dark: true },
    { id: "light", name: "День", bg: "#f2f2f7", card: "rgba(255, 255, 255, .92)", dark: false },
    { id: "graphite", name: "Графит", bg: "#0d0d0f", card: "rgba(56, 56, 60, .92)", dark: true },
    { id: "midnight", name: "Океан", bg: "#040817", card: "rgba(30, 46, 88, .92)", dark: true },
    { id: "forest", name: "Лес", bg: "#030b08", card: "rgba(26, 60, 46, .92)", dark: true },
    { id: "auto", name: inside ? "Как в Telegram" : "Как в системе" },
  ];
  // Системные цвета iOS: [тёмная тема, светлая].
  const ACCENTS = { blue: ["#0a84ff", "#007aff"], indigo: ["#5e5ce6", "#5856d6"],
                    purple: ["#bf5af2", "#af52de"], pink: ["#ff375f", "#ff2d55"],
                    red: ["#ff453a", "#ff3b30"], orange: ["#ff9f0a", "#ff9500"],
                    yellow: ["#ffd60a", "#ffcc00"], green: ["#30d158", "#34c759"],
                    mint: ["#63e6e2", "#00c7be"], teal: ["#40c8e0", "#30b0c7"],
                    cyan: ["#64d2ff", "#32ade6"] };
  const ACCENT_NAMES = { blue: "Синий", indigo: "Индиго", purple: "Фиолетовый", pink: "Розовый",
                         red: "Красный", orange: "Оранжевый", yellow: "Жёлтый", green: "Зелёный",
                         mint: "Мятный", teal: "Бирюзовый", cyan: "Голубой" };
  const WALLS = [["aurora", "Аврора", ["#5e5ce6", "#0a84ff", "#30d0c8"]],
                 ["ocean", "Океан", ["#0a84ff", "#64d2ff", "#30b0c7"]],
                 ["sunset", "Закат", ["#ff9f0a", "#ff375f", "#bf5af2"]],
                 ["meadow", "Луг", ["#30d158", "#40c8e0", "#ffd60a"]],
                 ["accent", "Цвет акцента", null], ["none", "Без фона", null]];
  const LOOK = { theme: "dark", accent: "blue", wall: "aurora", glass: true, size: "m",
                 density: "normal", motion: true, bold: false };
  let look = { ...LOOK };
  try { look = { ...look, ...JSON.parse(localStorage.getItem("navisphere-look") || "{}") }; } catch (e) {}
  look.accent = ({ violet: "purple", amber: "orange" })[look.accent] || look.accent;
  if (!ACCENTS[look.accent]) look.accent = "blue";
  if (!WALLS.some(([id]) => id === look.wall)) look.wall = "aurora";
  const systemDark = () => inside ? tg.colorScheme === "dark"
    : !!(window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
  const resolved = (id) => {
    const theme = THEMES.find((item) => item.id === id) || THEMES[0];
    return theme.id === "auto" ? THEMES.find((item) => item.id === (systemDark() ? "dark" : "light")) : theme;
  };
  const rgba = (hex, alpha) => {
    const n = parseInt(hex.slice(1), 16);
    return "rgba(" + (n >> 16) + ", " + ((n >> 8) & 255) + ", " + (n & 255) + ", " + alpha + ")";
  };
  const bright = (hex) => {
    const n = parseInt(hex.slice(1), 16);
    return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
  };
  function applyLook() {
    const theme = resolved(look.theme);
    const root = document.documentElement;
    root.dataset.theme = theme.id;
    root.dataset.wall = look.wall;
    root.dataset.size = look.size;
    if (look.glass) delete root.dataset.glass; else root.dataset.glass = "off";
    if (look.density === "compact") root.dataset.density = "compact"; else delete root.dataset.density;
    if (look.motion) delete root.dataset.motion; else root.dataset.motion = "off";
    if (look.bold) root.dataset.bold = ""; else delete root.dataset.bold;
    const accent = (ACCENTS[look.accent] || ACCENTS.blue)[theme.dark ? 0 : 1];
    root.style.setProperty("--accent", accent);
    root.style.setProperty("--accent-soft", rgba(accent, theme.dark ? 0.24 : 0.16));
    root.style.setProperty("--on-accent", bright(accent) > 0.66 ? "#1c1c1e" : "#ffffff");
    document.querySelector("meta[name=theme-color]").setAttribute("content", theme.bg);
    if (inside) { try { tg.setHeaderColor(theme.bg); tg.setBackgroundColor(theme.bg); } catch (e) {} }
  }
  if (tg) { tg.ready(); tg.expand(); tg.onEvent("themeChanged", applyLook); }
  if (!inside && window.matchMedia) {
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyLook);
  }
  applyLook();

  const haptic = (kind) => {
    try { tg && tg.HapticFeedback && (kind === "tap" ? tg.HapticFeedback.impactOccurred("light")
                                       : tg.HapticFeedback.notificationOccurred(kind)); }
    catch (e) {}
  };
  const key = new URLSearchParams(location.search).get("key") || "";
  const $ = (id) => document.getElementById(id);

  // Элемент из тега, свойств и детей. Данные — только текстом: никакого HTML из бота.
  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    Object.entries(props || {}).forEach(([name, value]) => {
      if (value === undefined || value === null || value === false) return;
      if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
      else if (name === "class") node.className = value;
      else if (name === "text") node.textContent = value;
      else if (name in node && typeof value !== "string") node[name] = value;
      else node.setAttribute(name, value === true ? "" : value);
    });
    kids.flat(Infinity).forEach((kid) => {
      if (kid === null || kid === undefined || kid === false) return;
      node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    });
    return node;
  }
  // Вкладка целиком: списки разворачиваются, пустое (null) пропускается.
  const fill = (id, ...nodes) => $(id).replaceChildren(
    ...nodes.flat(Infinity).filter((node) => node !== null && node !== undefined && node !== false));
  const svg = (path) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    node.setAttribute("viewBox", "0 0 24 24"); node.setAttribute("fill", "none");
    node.setAttribute("stroke", "currentColor"); node.setAttribute("stroke-width", "1.8");
    node.setAttribute("stroke-linecap", "round"); node.setAttribute("stroke-linejoin", "round");
    node.innerHTML = path;      // только свои значки ниже
    return node;
  };
  const toggle = (checked, change, label, disabled) => {
    const input = h("input", { type: "checkbox", checked: !!checked, disabled: !!disabled,
                               "aria-label": label || "" });
    input.addEventListener("change", () => { haptic("tap"); change(input.checked, input); });
    return h("span", { class: "sw" }, input, h("i"));
  };

  const ask = async (path, body) => {
    const url = path + (path.includes("?") ? "&" : "?") + "key=" + encodeURIComponent(key);
    // Подпись Telegram: по ней бот узнаёт владельца, даже если ключ в адресе устарел.
    const headers = {};
    if (tg && tg.initData) headers["X-Telegram-Init-Data"] = tg.initData;
    const options = body
      ? { method: "POST", headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify(body) }
      : { headers };
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || ("ошибка " + response.status));
    return data;
  };
  let toastTimer = 0;
  const toast = (text, bad) => {
    const box = $("toast");
    box.textContent = text;
    box.className = "toast on" + (bad ? " err" : "");
    haptic(bad ? "error" : "success");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.className = "toast" + (bad ? " err" : ""); }, 2800);
  };
  const agree = (text) => new Promise((resolve) => {
    if (inside && tg.showConfirm) { tg.showConfirm(text, (ok) => resolve(!!ok)); return; }
    resolve(confirm(text));
  });
  // Действие с ответом: удача — короткое «сделано» и перерисовка по ответу; ошибка — её
  // текст и свежие данные вкладки (переключатель вернётся туда, где он на самом деле).
  const act = async (path, body, done, redraw) => {
    try {
      const answer = await ask(path, body);
      if (done) toast(done);
      if (redraw) await redraw(answer);
      return answer;
    } catch (error) {
      toast(error.message, true);
      loaders[current]().catch(() => {});
      refreshState().catch(() => {});
    }
  };

  // ------------------------------------------------------------------ вкладки
  // Имя, подпись, значок и одна строка о том, зачем вкладка.
  const ABOUT = {
    loads: "Последние грузы, которые бот прислал в Telegram",
    routes: "Ваши маршруты и новый — по городам или целыми штатами",
    boards: "Какие биржи читать и как часто",
    rules: "Какие грузы присылать и когда молчать",
    gchat: "Чат каждого брокера и отправка в него по кнопке",
    settings: "Бот, чаты, уведомления и оформление",
    browser: "Куки, кэш и история встроенного браузера",
    log: "Последние ошибки и хвост журнала бота",
  };
  // Окно программы со встроенным браузером: команды браузеру идут сообщениями окну.
  const HOST = (window.chrome && window.chrome.webview) || null;
  // В окне программы ссылки (груз, история) открываются вкладкой её браузера — как в старой панели.
  if (HOST) document.addEventListener("click", (event) => {
    const link = event.target.closest && event.target.closest("a[href]");
    if (!link || !/^https?:\/\//i.test(link.href)) return;
    event.preventDefault();
    HOST.postMessage({ type: "open", url: link.href });
  });
  const TABS = [
    ["loads", "Грузы", '<path d="M3 7l9-4 9 4-9 4-9-4z"/><path d="M3 12l9 4 9-4"/><path d="M3 17l9 4 9-4"/>'],
    ["routes", "Маршруты", '<circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H15a3.5 3.5 0 0 0 0-7H9a3.5 3.5 0 0 1 0-7h6.5"/>'],
    ["boards", "Биржи", '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 20V9"/>'],
    ["rules", "Правила", '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>'],
    ["gchat", "G-chat", '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>'],
    ["settings", "Настройки", '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>'],
  ];
  TABS.push(
    ["browser", "Браузер", '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>'],
    ["log", "Журнал", '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>']);
  const loaders = {};
  let current = "loads";
  try { current = localStorage.getItem("navisphere-tab") || "loads"; } catch (e) {}
  const asked = new URLSearchParams(location.search).get("tab");
  if (asked) current = asked;
  if (!TABS.some(([name]) => name === current)) current = "loads";

  // Цветной значок у каждой вкладки — как в «Настройках» iPhone.
  const TILE = { loads: "#0a84ff", routes: "#30d158", boards: "#ff9f0a", rules: "#bf5af2",
                 gchat: "#40c8e0", settings: "#8e8e93", browser: "#5e5ce6", log: "#a2845e" };
  TABS.forEach(([name, label, icon]) => {
    $("tabs").append(h("button", { type: "button", role: "tab", "data-tab": name,
                                   onclick: () => { haptic("tap"); show(name); } },
                       h("span", { class: "tile", style: "background:" + TILE[name] }, svg(icon)),
                       h("span", { text: label })));
  });
  // Настройки подключений и журнал — только в окне на компьютере; до ответа бота их не видно.
  // «Браузер» — только в окне программы со встроенным браузером.
  const LOCAL_TABS = ["settings", "log", "browser"];
  LOCAL_TABS.forEach((name) => { document.querySelector("[data-tab=" + name + "]").hidden = true; });
  // «Настройки» есть везде, но подключения и чаты меняются только на компьютере.
  const allowed = (name) => name === "browser" ? !!HOST : name === "log" ? !!state.admin : true;
  function show(name) {
    current = name;
    document.body.dataset.tab = name;
    if (name !== "loads") wantSearch = false;
    try { localStorage.setItem("navisphere-tab", name); } catch (e) {}
    document.querySelectorAll("#tabs button").forEach((button) => {
      const on = button.dataset.tab === name;
      button.classList.toggle("on", on);
      button.setAttribute("aria-selected", on ? "true" : "false");
    });
    TABS.forEach(([tab]) => { $("tab-" + tab).hidden = tab !== name; });
    const tab = TABS.find(([tab]) => tab === name);
    $("page-title").textContent = tab ? tab[1] : "";
    $("page-sub").textContent = ABOUT[name] || "";
    window.scrollTo(0, 0);
    // Пока вкладка грузится в первый раз — заготовка, а не пустая страница.
    if (!$("tab-" + name).childElementCount) fill("tab-" + name, skeleton());
    loaders[name]().catch((error) => toast(error.message, true));
    updateBadge();
  }
  const skeleton = () => h("div", { class: "card skeleton", "aria-busy": "true", "aria-label": "загрузка" },
    [62, 44, 54].map((width) => h("div", { class: "row" },
      h("i", { class: "bone", style: "width:" + width + "%" }))));

  // ------------------------------------------------------------------ состояние
  let state = { sources: [], status: {}, now: Date.now() / 1000 };
  const ago = (seconds) => seconds < 90 ? "только что"
    : seconds < 5400 ? Math.round(seconds / 60) + " мин назад"
    : seconds < 172800 ? Math.round(seconds / 3600) + " ч назад"
    : Math.round(seconds / 86400) + " дн назад";

  function drawState() {
    const status = state.status || {};
    const dot = $("dot");
    const failed = status.failed || [];
    const silent = (state.sources || []).filter((s) => s.enabled && s.last_loads === 0);
    const down = downList(status);
    const need = needList(status);
    if (!status.at) { dot.className = "dot wait"; $("state").textContent = "жду первый цикл"; }
    else if (need.length) {
      dot.className = "dot bad";
      $("state").textContent = need.map((item) => item.title).join(", ");
    } else if (down.length) {
      dot.className = "dot bad";
      $("state").textContent = "не ищет: " + down.map((item) => item.title).join(", ");
    } else if (failed.length) {
      dot.className = "dot bad"; $("state").textContent = "не читается: " + failed.join(", ");
    } else if (silent.length) {
      dot.className = "dot bad";
      $("state").textContent = "пусто: " + silent.map((s) => s.name).join(", ");
    } else if (state.now - status.at > 300) {
      dot.className = "dot wait"; $("state").textContent = "обновлено " + ago(state.now - status.at);
    } else {
      dot.className = "dot ok";
      const onBoards = Object.values(status.by_source || {}).reduce((sum, count) => sum + (count || 0), 0);
      $("state").textContent = (onBoards || status.total || 0) + " грузов на биржах · " + ago(state.now - status.at);
    }
    $("state").title = $("state").textContent;
    const paused = !!(state.pause && state.pause.paused);
    $("notify").checked = !paused;
    $("bell-text").textContent = paused
      ? (state.pause.note || "на паузе").replace(/^⏸\s*/, "") : "Уведомления";
    const mood = dot.className.replace("dot", "").trim() || "wait";
    $("live").className = "live " + mood;
    $("avatar").classList.toggle("searching", mood === "ok" && !paused);
    LOCAL_TABS.forEach((name) => {
      document.querySelector("[data-tab=" + name + "]").hidden = !allowed(name);
    });
    hintKeys();
    if (!seenAt && (state.feed_at || []).length) rememberSeen(state.feed_at[0]);
    if (current === "loads") markSeen();
    updateBadge();
    if (!allowed(current)) show("loads");
  }
  // «Новые» у раздела «Грузы»: сколько пришло с тех пор, как его последний раз смотрели.
  const SEEN_KEY = "navisphere-seen-at";
  let seenAt = 0;
  try { seenAt = Number(localStorage.getItem(SEEN_KEY)) || 0; } catch (e) {}
  const rememberSeen = (at) => {
    seenAt = at;
    try { localStorage.setItem(SEEN_KEY, String(at)); } catch (e) {}
  };
  function markSeen() {
    if (current !== "loads" || document.hidden) return;
    const newest = [...(state.feed_at || []).slice(0, 1), ...feed.slice(0, 1).map((item) => item.at)]
      .map(Number).filter((at) => at > 0).reduce((a, b) => Math.max(a, b), 0);
    if (newest > seenAt) rememberSeen(newest);
  }
  function updateBadge() {
    const button = document.querySelector("[data-tab=loads]");
    if (!button) return;
    const unseen = current === "loads" && !document.hidden ? 0
      : (state.feed_at || []).filter((at) => at > seenAt).length;
    let badge = button.querySelector(".count");
    if (!unseen) { if (badge) badge.remove(); return; }
    if (!badge) { badge = h("span", { class: "count" }); button.append(badge); }
    badge.textContent = unseen > 99 ? "99+" : String(unseen);
    badge.title = unseen === 1 ? "1 новый груз" : unseen + " новых грузов";
  }
  document.addEventListener("visibilitychange", () => { markSeen(); updateBadge(); });
  // Подсказка с клавишами у разделов: Ctrl+1 — первый видимый, и так далее.
  function hintKeys() {
    visibleTabs().forEach(([name, label], index) => {
      const button = document.querySelector("[data-tab=" + name + "]");
      if (button) button.title = index < 9 ? label + " · Ctrl+" + (index + 1) : label;
    });
  }
  const visibleTabs = () => TABS.filter(([name]) => !document.querySelector("[data-tab=" + name + "]").hidden);
  async function refreshState() {
    state = await ask("/api/state");
    drawState();
    if (current === "boards") drawBoards();
    if (current === "loads" && $("hero")) $("hero").replaceWith(hero());
  }
  $("notify").addEventListener("change", async (event) => {
    haptic("tap");
    await act(event.target.checked ? "/api/resume" : "/api/pause", {},
              event.target.checked ? "Грузы снова приходят" : "Уведомления на паузе", refreshState);
  });

  // ------------------------------------------------------------------ грузы
  const TONES = ["#3157d5", "#0f766e", "#b45309", "#7c3aed", "#be123c", "#334155"];
  const tone = (text) => TONES[[...String(text)].reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
                               % TONES.length];
  const short = (board) => ({ "C.H. Robinson": "CH", "Uber Freight": "Uber",
                              "Arrive Logistics": "Arrive" })[board] || board;
  const WHY = { again: "снова на борде", changed: "сменил статус" };
  const extras = (item) => [item.equipment, item.weight ? item.weight + " lb" : "", item.booking]
    .filter(Boolean);
  let feed = [];
  let feedFilter = "";
  // Маршрут, чьи грузы смотрим: тогда лента — его грузы по всей истории, с сервера.
  let feedRoute = "";
  // Поиск по ленте — город, номер, оборудование, биржа — прямо на странице, без сервера.
  let feedQuery = "";
  // Статистика по биржам и направлениям (`webui_stats.py`): одна на всё время.
  let statsBox = null;
  let stats = null;
  // Части вкладки живут между перерисовками: поле поиска не теряет набранное и фокус.
  let loadsView = null;
  // Груз моложе этого — «новый»: его видно с первого взгляда.
  const FRESH_SECONDS = 180;

  // Перерисовка раз в 10 с не нужна, если ничего не изменилось: только раз в минуту —
  // чтобы «5 мин назад» не застывало. Меньше работы — окно отзывчивее.
  let loadsSign = "";
  let loadsDrawnAt = 0;
  let requestId = 0;
  let loadingCards = false;
  let statsSign = "";
  let loadedRoute = "";
  let hotOnly = false;
  let starredOnly = false;
  const starKey = "109-starred-loads";
  const stars = new Set();
  try {
    const saved = JSON.parse(localStorage.getItem(starKey) || "[]");
    if (Array.isArray(saved)) saved.slice(-500).forEach(key => stars.add(key));
  } catch (e) {}
  const loadKey = item => JSON.stringify([item.slug || item.board, item.load_id || item.at]);
  function toggleStar(item, button) {
    const id = loadKey(item);
    if (stars.has(id)) stars.delete(id);
    else stars.add(id);
    if (stars.size > 500) stars.delete(stars.values().next().value);
    try { localStorage.setItem(starKey, JSON.stringify([...stars])); }
    catch (e) { toast("Отметка доступна до закрытия окна", true); }
    button.textContent = stars.has(id) ? "★" : "☆";
    button.setAttribute("aria-pressed", String(stars.has(id)));
    if (starredOnly || current !== "loads") drawFeed();
  }
  function copyLoad(item) {
    const summary = [item.board, item.load_id && "#" + item.load_id,
      [item.origin, item.destination].filter(Boolean).join(" → "),
      [item.pickup, item.delivery].filter(Boolean).join(" → "),
      item.rate, item.miles && item.miles + " mi", ...extras(item)].filter(Boolean).join(" · ");
    return copyText(summary, "Данные рейса скопированы");
  }
  let byRpm = false;
  const PAGE_SIZE = 40;
  let visibleCount = PAGE_SIZE;
  const searchText = new WeakMap();

  async function loadCards(id) {
    const lane = feedRoute;
    if (lane !== loadedRoute && loadsView) {
      loadsSign = "";
      loadsView.title.textContent = "Загрузка грузов…";
      loadsView.list.replaceChildren(skeleton());
    }
    let data;
    try {
      data = await (lane ? ask("/api/loads", { lane }) : ask("/api/loads"));
    } catch (error) {
      if (id !== requestId) return;
      feedRoute = loadedRoute;
      if (loadsView) drawLoads();
      throw error;
    }
    if (id !== requestId) return;
    if (lane !== loadedRoute) visibleCount = PAGE_SIZE;
    loadedRoute = lane;
    const next = data.loads || [];
    const sign = JSON.stringify([lane, next]);
    if (sign !== loadsSign || Date.now() - loadsDrawnAt >= 60000 || !loadsView) {
      if (sign !== loadsSign) feed = next;
      loadsSign = sign;
      loadsDrawnAt = Date.now();
      drawLoads();
    }
  }
  // Вспомогательные запросы не задерживают показ карточек и смену маршрута.
  loaders.loads = async () => {
    const id = ++requestId;
    loadingCards = true;
    const cards = loadCards(id);
    ask("/api/stats").then((numbers) => {
      if (id !== requestId) return;
      const sign = JSON.stringify(numbers);
      if (sign === statsSign) return;
      statsSign = sign;
      stats = numbers;
      if ($("hero")) $("hero").replaceWith(hero());
      if (statsBox) statsBox.update(stats);
    }).catch(() => {});
    if (routeNames === null) ask("/api/routes").then((known) => {
      if (id !== requestId) return;
      routeNames = (known.routes || []).map((route) => route.name);
      if (loadsView && loadedRoute === feedRoute) drawControls();
    }).catch(() => {});
    try { await cards; } finally { if (id === requestId) loadingCards = false; }
  };
  function selectRoute(name) {
    feedRoute = name;
    loadsSign = "";
    loaders.loads().catch((error) => toast(error.message, true));
  }
  function resetFeed() {
    starredOnly = hotOnly = byRpm = false;
    feedFilter = feedQuery = "";
    loadsView.search.value = "";
    visibleCount = PAGE_SIZE;
    if (feedRoute || loadedRoute || loadingCards) selectRoute("");
    else drawLoads();
  }
  // Вкладка: слева (на широком экране) лента с поиском, справа карточка бота и статистика.
  function loadsSkeleton() {
    const search = h("input", { class: "in", type: "search", id: "feed-search",
      placeholder: "Поиск: город, номер груза, оборудование", "aria-label": "Поиск по грузам",
      autocomplete: "off", spellcheck: "false",
      oninput: (event) => { feedQuery = event.target.value; visibleCount = PAGE_SIZE; drawFeed(); },
      onkeydown: (event) => {
        if (event.key !== "Escape" || !event.target.value) return;
        event.stopPropagation();
        event.target.value = "";
        feedQuery = "";
        visibleCount = PAGE_SIZE;
        drawFeed();
      } });
    const view = { search, info: h("div", { class: "loads-info" }), title: h("div", { class: "title" }),
                   controls: h("div", { class: "feed-controls" }), list: h("div", { class: "card feed" }) };
    const refresh = h("button", { type: "button", class: "btn", text: "↻ Обновить",
      title: "Обновить ленту и состояние бота", onclick: async () => {
        refresh.disabled = true;
        refresh.textContent = "Обновляю…";
        try { await Promise.all([refreshState(), loaders.loads()]); toast("Лента обновлена"); }
        catch (error) { toast(error.message, true); }
        finally { refresh.disabled = false; refresh.textContent = "↻ Обновить"; }
      } });
    view.root = h("div", { class: "loads-view" }, view.info,
      h("div", { class: "loads-feed" }, h("div", { class: "feed-heading" }, view.title, refresh),
        h("div", { class: "feed-bar" },
          h("label", { class: "search-box", title: "Поиск по ленте · Ctrl+F" }, svg(ICON_SEARCH), search),
          view.controls),
        view.list));
    return view;
  }
  function drawLoads() {
    if (!loadsView || !$("tab-loads").contains(loadsView.root)) {
      loadsView = loadsSkeleton();
      fill("tab-loads", loadsView.root);
    }
    drawControls();
    if (!statsBox && window.NavisphereStats) statsBox = window.NavisphereStats({ h, ago });
    loadsView.info.replaceChildren(...[hero(), statsBox ? statsBox.node : null].filter(Boolean));
    if (statsBox) statsBox.update(stats);
    drawFeed();
    markSeen();
    updateBadge();
    if (wantSearch) focusSearch();
  }
  function drawControls() {
    const boards = [...new Set(feed.map((item) => item.board).filter(Boolean))];
    if (feedFilter && !boards.includes(feedFilter)) feedFilter = "";
    const chips = boards.length > 1 ? h("div", { class: "chips" },
      [["", "Все"], ...boards.map((board) => [board, short(board)])].map(([value, label]) =>
        h("button", { type: "button", class: "chip" + (feedFilter === value ? " on" : ""),
                      text: label, onclick: () => { feedFilter = value; visibleCount = PAGE_SIZE; drawLoads(); } }))) : null;
    const names = [...new Set([...(routeNames || []), ...feed.map((item) => item.lane).filter(Boolean),
                               feedRoute].filter(Boolean))];
    const pickRoute = names.length ? h("select", { class: "in route-pick", "aria-label": "Маршрут",
      onchange: (event) => selectRoute(event.target.value) },
      h("option", { value: "", text: "Все маршруты", selected: !feedRoute }),
      names.map((name) => h("option", { value: name, text: name, selected: name === feedRoute }))) : null;
    const toggle = (label, on, action) => h("button", { type: "button",
      class: "chip" + (on ? " on" : ""), "aria-pressed": String(on), text: label,
      onclick: () => { action(); visibleCount = PAGE_SIZE; drawControls(); drawFeed(); } });
    const tools = h("div", { class: "chips" },
      toggle("★ Избранное", starredOnly, () => { starredOnly = !starredOnly; }),
      toggle("Только высокая ставка", hotOnly, () => { hotOnly = !hotOnly; }),
      toggle("Сначала выше $/mi", byRpm, () => { byRpm = !byRpm; }),
      h("button", { type: "button", class: "chip", text: "Сбросить всё", onclick: resetFeed }));
    loadsView.controls.replaceChildren(...[pickRoute, chips, tools].filter(Boolean));
  }
  // Что искать в грузе: города, номер, маршрут, оборудование, биржа, ставка, груз.
  const haystack = (item) => [item.origin, item.destination, item.load_id, item.lane, item.equipment,
    item.board, short(item.board), item.booking, item.rate, item.commodity, item.pickup,
    item.delivery, item.weight, item.note, item.miles, item.rpm]
    .filter(Boolean).join(" ").toLowerCase();
  function drawFeed() {
    if (!loadsView || loadedRoute !== feedRoute) return;
    const query = feedQuery.trim().toLowerCase();
    const words = query.split(/\s+/).filter(Boolean);
    const shown = feed.filter((item) => {
      if (starredOnly && !stars.has(loadKey(item))) return false;
      if ((hotOnly && !item.hot) || (feedFilter && item.board !== feedFilter)) return false;
      if (!words.length) return true;
      if (!searchText.has(item)) searchText.set(item, haystack(item));
      const text = searchText.get(item);
      return words.every((word) => text.includes(word));
    });
    if (byRpm) shown.sort((a, b) => (Number(b.rpm) || 0) - (Number(a.rpm) || 0));
    const now = Date.now() / 1000;
    loadsView.title.textContent = (feedRoute ? "Грузы по маршруту" : "Последние присланные") +
      " · " + Math.min(visibleCount, shown.length) + " из " + shown.length;
    loadsView.list.replaceChildren(...(shown.length
      ? shown.slice(0, visibleCount).map((item) => loadCard(item, now, !feedRoute))
      : [h("div", { class: "empty" },
          h("div", { text: words.length ? "Ничего не нашлось по «" + feedQuery.trim() + "»"
            : starredOnly ? "Среди этих грузов нет избранных. Нажмите ☆ в карточке рейса."
            : hotOnly ? "Нет грузов с высокой ставкой"
            : feed.length ? "По этой бирже грузов нет"
            : feedRoute ? "По этому маршруту бот ещё ничего не присылал"
            : "Здесь появятся грузы, которые бот прислал в Telegram" }),
          words.length ? h("button", { type: "button", class: "btn", text: "Сбросить поиск",
            style: "margin-top:12px", onclick: () => {
              loadsView.search.value = ""; feedQuery = ""; visibleCount = PAGE_SIZE;
              drawFeed(); loadsView.search.focus(); } }) : null)]));
    if (shown.length > visibleCount) {
      loadsView.list.append(h("button", { type: "button", class: "btn", style: "width:100%",
        text: "Показать ещё " + Math.min(PAGE_SIZE, shown.length - visibleCount),
        onclick: () => { visibleCount += PAGE_SIZE; drawFeed(); } }));
    }
  }
  // Номер груза — в буфер: им бронируют по телефону и пишут в G-chat.
  async function copyText(text, done) {
    try {
      if (!navigator.clipboard || !window.isSecureContext) throw new Error("нет буфера");
      await navigator.clipboard.writeText(text);
    } catch (e) {
      const area = h("textarea", { readonly: true, style: "position:fixed;top:0;left:0;opacity:0" });
      area.value = text;
      document.body.append(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (error) {}
      area.remove();
      if (!ok) { toast("Не скопировалось: " + text, true); return; }
    }
    toast(done);
  }
  // Один груз ленты — и во вкладке «Грузы», и в карточке маршрута. Слева — откуда, куда и
  // когда, справа — деньги: ставка, за милю, мили.
  function loadCard(item, now, withRoute) {
    const age = now - item.at;
    const rpm = Number(item.rpm) || 0;
    const dates = [item.pickup, item.delivery].filter(Boolean).join(" → ");
    const facts = extras(item);
    return h("div", { class: "load" + (item.hot ? " hot" : "") + (age < FRESH_SECONDS ? " fresh" : "") },
      h("div", { class: "head" },
        h("button", { class: "star", type: "button", "aria-label": "В избранное " + (item.load_id || ""),
          title: "Отметить груз в ленте", "aria-pressed": String(stars.has(loadKey(item))),
          text: stars.has(loadKey(item)) ? "★" : "☆", onclick: e => toggleStar(item, e.currentTarget) }),
        h("span", { class: "tag", style: "background:" + tone(item.board), text: short(item.board) }),
        age < FRESH_SECONDS ? h("span", { class: "pill new", text: "новый" }) : null,
        item.hot ? h("span", { class: "pill hot", text: "🔥 высокая ставка" }) : null,
        WHY[item.why] ? h("span", { class: "pill warn", text: WHY[item.why] }) : null,
        h("span", { class: "grow" }),
        h("span", { class: "num when", text: ago(age), title: "прислан в " + clock(item.at) })),
      h("div", { class: "body" },
        h("div", { class: "what" },
          h("div", { class: "route", text: [item.origin, item.destination].filter(Boolean).join(" → ") }),
          dates ? h("div", { class: "meta", text: dates }) : null,
          facts.length ? h("div", { class: "facts" }, facts.map((fact) => h("span", { class: "fact", text: fact }))) : null,
          withRoute && item.lane ? h("div", { class: "meta lane", text: "маршрут: " + item.lane }) : null),
        h("div", { class: "price" },
          h("b", { class: "num", text: item.rate || "—" }),
          rpm ? h("span", { class: "num rpm", text: "$" + rpm.toFixed(2) + "/mi" }) : null,
          item.miles ? h("span", { class: "num", text: item.miles + " mi" }) : null)),
      h("div", { class: "acts" },
        h("button", { type: "button", class: "act", text: "Копировать рейс",
          onclick: () => copyLoad(item) }),
        item.url ? h("a", { class: "act primary", href: item.url, target: "_blank", rel: "noopener",
                            text: "Открыть груз ↗" }) : null,
        item.load_id ? h("button", { type: "button", class: "act", title: "Скопировать номер груза",
          "aria-label": "Скопировать номер " + item.load_id,
          onclick: () => copyText(String(item.load_id), "Номер " + item.load_id + " скопирован") },
          svg(ICON_COPY), h("span", { class: "num", text: "№ " + item.load_id })) : null));
  }
  // Карточка бота: видно, что он делает прямо сейчас.
  const ICON_SEARCH = '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>';
  const ICON_COPY = '<rect x="8.5" y="8.5" width="11" height="11" rx="2.5"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/>';
  const BOT = '<rect x="4" y="8" width="16" height="11" rx="4"/><path d="M12 8V5"/><circle cx="12" cy="3.8" r="1.3"/><circle cx="9" cy="13.5" r="1.5" fill="currentColor" stroke="none"/><circle cx="15" cy="13.5" r="1.5" fill="currentColor" stroke="none"/><path d="M9.5 16.6h5M2 12.5v3M22 12.5v3"/>';
  const stat = (value, label) => h("div", { class: "stat" }, h("b", { text: String(value) }),
                                   h("span", { text: label }));
  function hero() {
    const status = state.status || {};
    const boards = (state.sources || []).filter((source) => source.enabled);
    const failed = status.failed || [];
    const paused = !!(state.pause && state.pause.paused);
    const perMin = boards.reduce((sum, source) => sum + ((source.reads && source.reads.per_min) || 0), 0);
    const onBoards = Object.values(status.by_source || {}).reduce((sum, count) => sum + (count || 0), 0);
    const midnight = new Date(); midnight.setHours(0, 0, 0, 0);
    // Сервер считает по всей ленте за день; без него — по последним присланным.
    const today = stats ? stats.sent_today
      : feed.filter((item) => item.at * 1000 >= midnight.getTime()).length;
    const working = boards.filter((source) => !failed.includes(source.name)).length;
    const fresh = status.at && state.now - status.at < 300;
    const down = downList(status);
    const need = fresh ? needList(status) : [];
    const mood = !status.at ? "wait" : !fresh ? "bad" : down.length || need.length ? "bad"
      : paused || failed.length ? "wait" : "ok";
    const headline = !status.at ? "Бот запускается" : !fresh ? "Бот не отвечает"
      : need.length ? "Нужен вход на бирже"
      : paused ? "Бот на паузе" : down.length || failed.length ? "Ищу грузы, но не везде" : "Ищу грузы";
    const last = (state.feed_at || [])[0];
    const line = !status.at ? "жду первый круг по биржам"
      : !fresh ? "последние новости " + ago(state.now - status.at)
      : paused ? "биржи читаются, в Telegram пока ничего не уходит"
      : "на " + working + (working === 1 ? " бирже" : " биржах") +
        (last ? " · последний груз " + ago(Math.max(0, state.now - last)) : " · " + perMin + " чтений в минуту");
    return h("div", { class: "hero", id: "hero" },
      h("div", { class: "top" },
        h("div", { class: "avatar big" + (mood === "ok" ? " searching" : "") }, svg(BOT),
          h("i", { class: "live " + mood })),
        h("div", { class: "grow" }, h("div", { class: "headline", text: headline }),
          h("div", { class: "sub", text: line }))),
      need.length ? h("div", { class: "down need", role: "alert" },
        h("div", { class: "down-title", text: "🔐 Нужен вход" }),
        need.map((item) => h("div", { class: "down-item need-item" },
          h("div", { class: "grow" },
            h("b", { text: item.title }),
            h("span", { text: " — с " + clock(item.since) }),
            h("div", { class: "sub", text: item.hint })),
          HOST ? h("button", { type: "button", class: "btn primary", text: "Открыть вход",
                               onclick: () => HOST.postMessage({ type: "open-board", slug: item.slug }) })
            : null))) : null,
      fresh && down.length ? h("div", { class: "down", role: "alert" },
        h("div", { class: "down-title", text: "🔴 Сейчас не ищет" }),
        down.map((item) => h("div", { class: "down-item" },
          h("b", { text: item.title }),
          h("span", { text: " — с " + clock(item.since) + " (" + ago(state.now - item.since)
                            .replace(" назад", "") + ")" }),
          item.reason ? h("div", { class: "sub", text: item.reason }) : null))) : null,
      h("div", { class: "stats" }, stat(onBoards || status.total || 0, "грузов на биржах"),
        stat(perMin, "чтений в минуту"), stat(today, "прислано сегодня")));
  }
  // Биржи, которые ждут человека на входе (status.attention): код, капча, вход руками.
  const NEEDS = {
    code: ["нужен код", "введите код во вкладке входа или пришлите его ответом в Telegram"],
    captcha: ["капча на входе", "пройдите её во вкладке входа — бот капчу не решает"],
    login: ["нужно войти", "бот не смог войти сам — войдите во вкладке входа"],
  };
  function needList(status) {
    return (status.attention || []).filter((item) => item && NEEDS[item.kind]).map((item) => ({
      slug: item.slug, since: item.since, title: (item.board || item.slug) + ": " + NEEDS[item.kind][0],
      hint: NEEDS[item.kind][1] }));
  }
  // Что сейчас не ищет (status.down от сторожа поиска): биржи, потом направления.
  function downList(status) {
    const down = status.down || {};
    const items = Object.entries(down.boards || {}).map(([board, info]) =>
      ({ title: board, since: info.since, reason: info.reason || "" }));
    Object.entries(down.lanes || {}).forEach(([board, lanes]) => {
      if ((down.boards || {})[board]) return;     // лежит вся биржа — её направления не дублируем
      Object.entries(lanes).forEach(([lane, info]) =>
        items.push({ title: short(board) + " · " + lane, since: info.since, reason: info.reason || "" }));
    });
    return items;
  }
  const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString("ru-RU",
    { hour: "2-digit", minute: "2-digit" });

  // ------------------------------------------------------------------ маршруты
  // Вкладка целиком — `webui_routes.py` (список, карточка маршрута, новый маршрут на карте).
  let routesTab = null;
  let routeNames = null;
  loaders.routes = async () => {
    if (!routesTab) {
      routesTab = window.NavisphereRoutes({ h, svg, ask, act, toast, haptic, agree, fill, ago, loadCard,
                                            openLoads: (name) => { feedRoute = name; show("loads"); } });
    }
    await routesTab.load();
    routeNames = null;      // во вкладке «Грузы» список маршрутов возьмётся свежий
  };

  // ------------------------------------------------------------------ биржи
  const openLanes = new Set();
  // Сколько раз за минуту читалась биржа и когда в последний раз: видно, что поиск идёт.
  function readPace(reads) {
    if (!reads || !reads.at) return null;
    const since = Math.max(0, Math.round((state.now || Date.now() / 1000) - reads.at));
    const when = since < 90 ? since + " с назад" : ago(since);
    const often = reads.per_min ? "читается " + reads.per_min + " раз в минуту" : "за минуту не читалась";
    return { text: often + " · последний раз " + when, stale: since > 120 };
  }
  // Что значит своя пауза биржи для скорости: новый груз ждёт в среднем её половину.
  // proven_interval — как часто сайт проверенно терпит (считает бот по числу запросов).
  function waitHint(source) {
    const every = source.min_interval_seconds || 0, proven = source.proven_interval || 0;
    return [every >= 5 ? "Новый груз ждёт в среднем " + Math.round(every / 2) + " с." : "",
            !proven || every === proven ? "" : every > proven
              ? "Можно раз в " + proven + " с — такая частота проверена."
              : "Чаще, чем раз в " + proven + " с, рискованно: сайт уже отзывал вход."]
      .filter(Boolean).join(" ");
  }
  loaders.boards = async () => { await refreshState(); drawBoards(); };
  function drawBoards() {
    const reasons = (state.status && state.status.reasons) || {};
    const failed = (state.status && state.status.failed) || [];
    const cards = (state.sources || []).map((source) => {
      const count = source.last_loads;
      const trouble = failed.includes(source.name) ? (reasons[source.name] || "не читается") : "";
      const pace = readPace(source.reads);
      const lanes = h("details", { open: openLanes.has(source.slug),
                                   ontoggle: (event) => event.target.open ? openLanes.add(source.slug)
                                                                          : openLanes.delete(source.slug) },
        h("summary", { class: "row" }, h("span", { class: "grow sub",
          text: "Направления · " + source.lanes.length }), h("span", { class: "sub", text: "›" })),
        source.lanes.length ? source.lanes.map((lane) => h("div", { class: "row" },
          h("div", { class: "grow" }, h("div", { text: lane.name }),
            h("div", { class: "sub", text: lane.saved_search ? "сохранённый поиск " + lane.saved_search
                                                             : (lane.url ? "по ссылке" : "по городам") })),
          h("button", { type: "button", class: "btn danger", text: "Убрать",
            onclick: async () => {
              if (!await agree("Убрать «" + lane.name + "» с " + source.name + "?")) return;
              act("/api/lane/remove", { slug: source.slug, name: lane.name }, "Убрано", loaders.boards);
            } })))
          : h("div", { class: "row sub", text: "Направлений нет" }));
      const every = h("input", { class: "in short num", type: "number", min: 0, max: 3600,
        value: source.min_interval_seconds || 0, "aria-label": "читать не чаще, секунд",
        onchange: (event) => act("/api/board", { slug: source.slug,
          min_interval_seconds: Number(event.target.value) || 0 }, "Интервал сохранён", loaders.boards) });
      return h("div", { class: "card" },
        h("div", { class: "row" },
          h("div", { class: "grow" }, h("div", { class: "name", text: source.name }),
            h("div", { class: "sub" + (trouble ? " bad-text" : ""),
              text: !source.enabled ? "выключена" : trouble ? trouble
                : (count === null || count === undefined ? "ещё не читалась" : count + " грузов в выдаче") }),
            source.enabled && pace ? h("div", { class: "sub" + (pace.stale ? " bad-text" : ""),
                                                 text: pace.text }) : null),
          HOST ? h("button", { type: "button", class: "btn", text: "Открыть",
                               onclick: () => HOST.postMessage({ type: "open-board", slug: source.slug }) }) : null,
          toggle(source.enabled, (on) => act("/api/board", { slug: source.slug, enabled: on },
                                             on ? "Биржа включена" : "Биржа выключена", loaders.boards),
                 "биржа включена")),
        h("div", { class: "row" }, h("div", { class: "grow sub" },
          h("div", { text: "Читать не чаще, чем раз в (с)" }),
          waitHint(source) ? h("div", { "data-wait": source.slug, text: waitHint(source) }) : null), every),
        lanes);
    });
    fill("tab-boards", h("div", { class: "title", text: "Биржи" }), cards,
      h("p", { class: "hint", text: "0 — читать без пауз. Выключенная биржа не читается, её маршруты сохраняются." }));
  }

  // ------------------------------------------------------------------ правила
  const field = (label, value, unit, save) => h("label", { class: "row" },
    h("span", { class: "grow", text: label }),
    h("input", { class: "in short num", inputmode: "decimal", placeholder: "0", value: value || "",
                 onchange: (event) => save(event.target.value || 0) }),
    h("span", { class: "sub", style: "width:38px", text: unit }));
  loaders.rules = async () => drawRules(await ask("/api/settings"));
  function drawRules(data) {
    const rules = data.rules || {};
    const quiet = data.quiet || {};
    const saveRule = (name) => (value) => act("/api/settings/rules", { [name]: value }, "Сохранено", loaders.rules);
    const saveQuiet = (changes) => act("/api/settings/quiet", { ...quiet, ...changes }, "Сохранено", loaders.rules);
    const time = (value, name) => h("input", { class: "in", type: "time", value, style: "width:auto",
                                               onchange: (event) => saveQuiet({ [name]: event.target.value }) });
    const modes = [["hot_only", "Только 🔥"], ["silent", "Ничего"]].map(([mode, label]) =>
      h("button", { type: "button", class: "chip" + (quiet.mode === mode ? " on" : ""), text: label,
                    onclick: () => saveQuiet({ mode }) }));
    const history = (data.history || []).slice(0, 15).map((item) => h("div", { class: "row" },
      h("div", { class: "grow" }, h("div", { text: item.reason }), h("div", { class: "sub", text: item.at })),
      h("button", { type: "button", class: "btn", text: "Вернуть", onclick: async () => {
        if (!await agree("Вернуть настройки, какими они были до этого изменения?\n\n" + item.reason)) return;
        act("/api/history/restore", { id: item.id }, "Вернул — действует со следующего опроса", loaders.rules);
      } })));
    fill("tab-rules", 
      h("div", { class: "title", text: "Для всех бирж" }),
      h("div", { class: "card" },
        field("Вес до", rules.max_weight, "lb", saveRule("max_weight")),
        field("Ставка от", rules.min_rate_per_mile, "$/mi", saveRule("min_rate_per_mile")),
        field("🔥 от", rules.hot_rate_per_mile, "$/mi", saveRule("hot_rate_per_mile"))),
      h("p", { class: "hint", text: "0 — без ограничения. Действует со следующего опроса." }),
      h("div", { class: "title", text: "Тихие часы" }),
      h("div", { class: "card" },
        h("div", { class: "row" }, h("div", { class: "grow" }, h("div", { text: "Тихие часы" }),
          h("div", { class: "sub", text: quiet.enabled ? quiet.start + "–" + quiet.end : "выключены" })),
          toggle(quiet.enabled, (on) => saveQuiet({ enabled: on }), "тихие часы")),
        quiet.enabled ? [
          h("div", { class: "row" }, h("span", { class: "grow", text: "С" }), time(quiet.start, "start")),
          h("div", { class: "row" }, h("span", { class: "grow", text: "До" }), time(quiet.end, "end")),
          h("div", { class: "row" }, h("span", { class: "grow", text: "Присылать" }), modes)] : null),
      h("p", { class: "hint", text: "Ночью грузы читаются и запоминаются, утром придёт одна сводка с лучшими из пропущенных." }),
      h("details", { class: "card" },
        h("summary", { class: "row" }, h("span", { class: "grow name", text: "История изменений" }),
          h("span", { class: "sub", text: (data.history || []).length + " ›" })),
        history.length ? history : h("div", { class: "empty", text: "Изменений пока не было" })),
      h("p", { class: "hint", text: "Перед каждым изменением бот сохраняет копию настроек — любую можно вернуть." }));
  }

  // ------------------------------------------------------------------ G-chat
  // Вкладка — в webui_gchat.py.
  let gchatTab = null;
  loaders.gchat = async () => {
    if (!gchatTab) {
      gchatTab = window.NavisphereGchat({ h, ask, act, toast, fill, toggle, ago,
                                          visible: () => current === "gchat", isAdmin: () => !!state.admin });
    }
    await gchatTab.load();
  };

  // ------------------------------------------------------------------ настройки
  // Как «Настройки» iPhone: список разделов, каждый открывается своей страницей. Подключения
  // (.env), чаты для грузов и управление ботом — только в окне на компьютере (state.admin):
  // через Telegram и Vercel меню видно из интернета.
  let restartHint = false;
  let page = "";
  let admin = null;
  let notify = null;
  const PAGES = {};
  loaders.settings = async () => {
    const [adminData, notifyData] = await Promise.all([
      state.admin ? ask("/api/admin") : Promise.resolve(null), ask("/api/notify")]);
    admin = adminData;
    notify = notifyData;
    drawSettings();
  };
  const go = (name) => { haptic("tap"); page = name; window.scrollTo(0, 0); drawSettings(); };
  function drawSettings() {
    const open = PAGES[page];
    if (page && open && (!open.admin || state.admin)) {
      $("page-title").textContent = open.title;
      $("page-sub").textContent = open.about || "";
      fill("tab-settings", h("button", { type: "button", class: "back", onclick: () => go("") },
                             h("span", { text: "‹" }), "Настройки"), open.draw());
      return;
    }
    page = "";
    $("page-title").textContent = "Настройки";
    $("page-sub").textContent = ABOUT.settings;
    fill("tab-settings", settingsRoot());
  }
  const ICONS = {
    telegram: '<path d="M21.5 4.5L2.8 11.2c-.8.3-.7 1.4.1 1.6l4.6 1.3 1.8 5.4c.2.7 1.1.9 1.6.3l2.6-2.9 4.6 3.4c.6.4 1.4.1 1.6-.6l3.1-13.4c.2-.9-.6-1.5-1.3-1.2z"/><path d="M8 14l9-7"/>',
    chats: '<path d="M4 5h11a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H9l-4 3v-3H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/><path d="M19 9h1a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-1v3l-4-3h-3"/>',
    bell: '<path d="M6 16v-5a6 6 0 1 1 12 0v5l2 2H4l2-2z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    text: '<path d="M4 6h16M4 11h16M4 16h10"/><path d="M17 15l2 2 3-4"/>',
    paint: '<circle cx="13.5" cy="6.5" r="1.5"/><circle cx="17.5" cy="10.5" r="1.5"/><circle cx="8.5" cy="7.5" r="1.5"/><circle cx="6.5" cy="12.5" r="1.5"/><path d="M12 2a10 10 0 0 0 0 20c1.1 0 2-.9 2-2 0-.5-.2-1-.5-1.3-.3-.4-.5-.8-.5-1.3 0-1.1.9-2 2-2h2.4A5.6 5.6 0 0 0 22 9.9C22 5.5 17.5 2 12 2z"/>',
    gauge: '<path d="M12 14l4-4"/><path d="M3.5 15a9 9 0 1 1 17 0"/><path d="M6 19h12"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    gchat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    log: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  };
  const tile = (icon, color) => h("span", { class: "tile small", style: "background:" + color },
                                  svg(ICONS[icon] || icon));
  const navRow = (icon, color, label, value, onclick) => h("div", {
      class: "row link has-tile", role: "button", tabindex: "0", onclick,
      onkeydown: (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onclick(); } } },
    tile(icon, color), h("span", { class: "grow", text: label }),
    value ? h("span", { class: "value", text: value }) : null, h("span", { class: "chev", text: "›" }));
  const switchRow = (label, hint, on, change, disabled) => h("div", { class: "row" },
    h("div", { class: "grow" }, h("div", { text: label }), hint ? h("div", { class: "sub", text: hint }) : null),
    toggle(on, change, label, disabled));
  const segRow = (label, options, value, change) => h("div", { class: "row", style: "flex-wrap:wrap" },
    h("span", { class: "grow", text: label }),
    h("div", { class: "seg" }, options.map(([choice, text]) => h("button", {
      type: "button", class: choice === value ? "on" : "", text,
      onclick: () => { haptic("tap"); change(choice); } }))));
  const button = (text, onclick, kind) => h("button", { type: "button", class: "btn" + (kind ? " " + kind : ""),
                                                        text, onclick });
  const settled = () => (notify && notify.notify) || {};
  const saveNotify = (changes, done) => act("/api/notify", { changes }, done || "Сохранено",
                                            (answer) => { notify = answer; drawSettings(); });
  const saveSetting = (key, value, done) => act("/api/admin/settings", { changes: { [key]: value } },
    done || "Сохранено", (answer) => {
      if (answer.changed && answer.changed.length) restartHint = true;
      admin = answer;
      drawSettings();
    });

  function settingsRoot() {
    const now = settled();
    const lines = (notify && notify.show) || [];
    const chats = (now.chats || []).filter((chat) => chat.enabled).length;
    const kinds = [now.send_new !== false && "новые", now.send_again !== false && "вернувшиеся",
                   now.send_changed !== false && "статус"].filter(Boolean);
    const telegram = ((admin && admin.settings) || []).find((group) => group.id === "telegram");
    const ready = telegram && telegram.fields.every((item) => item.set || !item.required);
    return [
      state.admin && admin ? botCard() : null,
      h("div", { class: "card" },
        state.admin ? navRow("telegram", "#0a84ff", "Telegram", ready ? "подключён" : "не настроен",
                             () => go("telegram")) : null,
        navRow("chats", "#30d158", "Чаты для грузов", chats ? "основной + " + chats : "основной",
               () => go("chats")),
        navRow("bell", "#ff3b30", "Уведомления",
               kinds.length === 3 ? "все грузы" : (kinds.join(", ") || "выключены"), () => go("notify")),
        navRow("text", "#ff9500", "Вид сообщения",
               (lines.length - (now.hidden || []).length) + " из " + lines.length, () => go("message"))),
      h("div", { class: "card" },
        navRow("paint", "#5e5ce6", "Оформление",
               (resolved(look.theme) || {}).name + " · " + (ACCENT_NAMES[look.accent] || ""), () => go("look")),
        state.admin ? navRow("gauge", "#8e8e93", "Опрос и память", "", () => go("poll")) : null,
        state.admin ? navRow("globe", "#40c8e0", "Меню в Telegram", "", () => go("menu")) : null,
        navRow("gchat", "#34c759", "G-chat", "", () => go("gchat"))),
      state.admin ? h("div", { class: "card" },
        navRow("log", "#a2845e", "Журнал", "", () => show("log")),
        navRow("folder", "#ffb340", "Папка программы", "", () => act("/api/admin/open", { what: "folder" }))) : null,
      h("p", { class: "hint", text: state.admin
        ? "Уведомления и вид сообщения действуют сразу, подключения — после перезапуска бота."
        : "Подключения, чаты и управление ботом — в программе на компьютере." })];
  }

  function botCard() {
    const bot = admin.bot || {};
    const botAct = (action, done, question) => async () => {
      if (question && !await agree(question)) return;
      await act("/api/admin/bot/" + action, {}, done, (answer) => {
        if (action !== "stop") restartHint = false;
        admin = answer;
        drawSettings();
        refreshState().catch(() => {});
      });
    };
    const failed = (bot.failed || []).length ? " · не читается: " + bot.failed.join(", ") : "";
    const last = bot.last_cycle ? "последний круг " + ago(bot.now - bot.last_cycle) : "кругов ещё не было";
    const telegram = ((admin.settings || []).find((group) => group.id === "telegram") || { fields: [] }).fields;
    const ready = telegram.every((item) => item.set || !item.required);
    const stoppedText = ready ? "грузы сейчас не ищутся — нажмите «Запустить»"
                              : "заполните токен бота и чат в разделе Telegram, потом «Запустить»";
    const headline = bot.running ? (bot.app ? "Бот ищет грузы" : "Бот работает")
                                 : (bot.app ? "Движок не работает" : "Бот остановлен");
    const line = bot.running
      ? last + failed + (bot.app ? " · ищет, пока открыта программа" : " · работает и при закрытом окне")
      : (bot.app ? (bot.reason || stoppedText) : stoppedText);
    const actions = bot.app
      ? [button(bot.running ? "Перезапустить" : "Запустить", botAct("restart", "Бот перезапускается"), "primary")]
      : bot.running
        ? [button("Перезапустить", botAct("restart", "Бот перезапускается"), "primary"),
           button("Остановить", botAct("stop", "Бот остановлен", "Остановить бота? Грузы перестанут приходить."), "danger")]
        : [button("Запустить", botAct("start", "Бот запускается"), "primary")];
    return h("div", { class: "hero" },
      h("div", { class: "top" },
        h("div", { class: "avatar big" + (bot.running ? " searching" : "") }, svg(BOT),
          h("i", { class: "live " + (bot.running ? "ok" : "bad") })),
        h("div", { class: "grow" }, h("div", { class: "headline", text: headline }),
          h("div", { class: "sub", text: line }))),
      !bot.running && bot.reason && !bot.app
        ? h("div", { class: "why", style: "margin:12px 0 0", text: "Последнее, что бот написал:\n" + bot.reason }) : null,
      restartHint ? h("div", { class: "sub", style: "margin-top:12px",
                               text: "Подключения бот читает при запуске — перезапустите его, чтобы они заработали." }) : null,
      h("div", { class: "actions", style: "padding:14px 0 0" }, actions));
  }

  function envGroup(id) {
    const group = ((admin && admin.settings) || []).find((item) => item.id === id) || { fields: [] };
    return h("div", { class: "card" }, group.fields.map((item) => settingRow(item, saveSetting)));
  }
  PAGES.telegram = { title: "Telegram", about: "Бот, основной чат и проверка связи", admin: true,
    draw: () => {
      const check = async () => {
        const answer = await act("/api/admin/telegram/check", {});
        if (answer) toast(answer.ok ? "Связь есть: бот " + answer.bot + (answer.chat ? ", чат «" + answer.chat + "»" : "")
                                    : answer.error, !answer.ok);
      };
      return [envGroup("telegram"), h("div", { class: "actions", style: "padding:2px 4px 0" },
                                       button("Проверить связь", check, "primary")),
        h("p", { class: "hint", text: "Основной чат получает и грузы, и служебное: коды входа, предупреждения, команды. Другие чаты для грузов — в «Чаты для грузов»." })];
    } };
  PAGES.poll = { title: "Опрос и память", about: "Как часто читать и сколько помнить", admin: true,
    draw: () => [envGroup("poll"),
      h("p", { class: "hint", text: "Свой темп у каждой биржи — во вкладке Биржи. Действует после перезапуска бота." })] };
  PAGES.menu = { title: "Меню в Telegram", about: "Кнопка меню в чате бота", admin: true,
    draw: () => [envGroup("menu"),
      h("p", { class: "hint", text: "Cloudflare даёт меню постоянный адрес, Vercel — страницу, которая открывается быстро." })] };

  PAGES.chats = { title: "Чаты для грузов", about: "Куда бот присылает грузы", draw: () => {
    const now = settled();
    const editable = !!(notify && notify.chats_editable);
    const boards = (notify && notify.boards) || [];
    const mainChat = notify && notify.main_chat;
    const main = h("div", { class: "card" },
      h("div", { class: "row has-tile" }, tile("telegram", "#0a84ff"),
        h("div", { class: "grow" }, h("div", { class: "name", text: "Основной чат" }),
          h("div", { class: "sub num", text: mainChat ? mainChat + " · меняется в разделе Telegram"
                                                     : "задаётся в разделе Telegram" }))),
      switchRow("Присылать сюда грузы", "коды входа и предупреждения приходят всегда", now.main !== false,
                (on) => saveNotify({ main: on }, on ? "Грузы приходят в основной чат" : "В основной чат — только служебное")),
      switchRow("Только 🔥", "лучшие по ставке — порог во вкладке Правила", !!now.main_hot_only,
                (on) => saveNotify({ main_hot_only: on })),
      switchRow("Без звука", "сообщения придут тихо", !!now.silent, (on) => saveNotify({ silent: on })));
    const extra = (now.chats || []).map((chat) => chatCard(chat, boards, editable));
    return [h("div", { class: "title", text: "Основной" }), main,
      h("div", { class: "title", text: "Дополнительные · " + (now.chats || []).length }),
      extra.length ? extra : h("div", { class: "card" }, h("div", { class: "empty", text: "Пока грузы приходят только в основной чат" })),
      editable ? [h("div", { class: "title", text: "Добавить чат" }), addChatCard(),
        h("p", { class: "hint", text: "Добавьте бота в группу (в канал — администратором) и впишите номер чата: у группы он с минусом, например -1001234567890, его видно в адресе группы на web.telegram.org. У публичного канала можно написать @имя. Потом нажмите «Проверить» — бот пришлёт пробное сообщение." })]
        : h("p", { class: "hint", text: "Добавлять и менять чаты можно в программе на компьютере." })];
  } };
  function chatCard(chat, boards, editable) {
    const update = (fields, done) => saveNotify({ chat_update: { id: chat.id, ...fields } }, done);
    const chip = (slug, label) => {
      const on = slug ? chat.boards.includes(slug) : !chat.boards.length;
      return h("button", { type: "button", class: "chip" + (on ? " on" : ""), text: label, disabled: !editable,
        onclick: () => {
          if (!slug) { update({ boards: [] }, "Все биржи"); return; }
          update({ boards: on ? chat.boards.filter((item) => item !== slug) : chat.boards.concat([slug]) });
        } });
    };
    return h("div", { class: "card" },
      h("div", { class: "row has-tile" }, tile("chats", chat.enabled ? "#30d158" : "#8e8e93"),
        h("div", { class: "grow" }, h("div", { class: "name", text: chat.name || "Чат " + chat.id }),
          h("div", { class: "sub num", text: chat.id + (chat.enabled ? "" : " · выключен") })),
        toggle(chat.enabled, (on) => update({ enabled: on }, on ? "Чат включён" : "Чат выключен"), "чат включён", !editable)),
      h("div", { class: "row" }, h("input", { class: "in", value: chat.name || "", disabled: !editable,
        placeholder: "Название, например «Диспетчеры»", "aria-label": "название чата",
        onchange: (event) => update({ name: event.target.value.trim() }, "Название сохранено") })),
      h("div", { class: "row", style: "min-height:0;padding-bottom:6px" }, h("span", { class: "sub", text: "Биржи" })),
      h("div", { class: "chips" }, chip("", "Все"), boards.map((board) => chip(board.slug, short(board.name)))),
      switchRow("Только 🔥", "", chat.hot_only, (on) => update({ hot_only: on }), !editable),
      switchRow("Без звука", "", chat.silent, (on) => update({ silent: on }), !editable),
      switchRow("Смена статуса", "Contact CHR ↔ Online only", chat.changes, (on) => update({ changes: on }), !editable),
      editable ? h("div", { class: "actions", style: "padding-top:12px" },
        button("Проверить", () => testChat(chat.id), "primary"),
        button("Удалить", async () => {
          if (!await agree("Удалить чат «" + (chat.name || chat.id) + "»? Грузы перестанут туда приходить.")) return;
          saveNotify({ chat_remove: chat.id }, "Чат удалён");
        }, "danger")) : null);
  }
  function addChatCard() {
    const id = h("input", { class: "in", placeholder: "-1001234567890 или @канал", autocomplete: "off",
                            "aria-label": "номер чата" });
    const name = h("input", { class: "in", placeholder: "Название", autocomplete: "off", "aria-label": "название" });
    const add = button("Добавить", async () => {
      if (!id.value.trim()) { toast("Впишите номер чата", true); return; }
      add.disabled = true;
      await saveNotify({ chat_add: { id: id.value.trim(), name: name.value.trim() } },
                       "Чат добавлен — нажмите «Проверить»");
      add.disabled = false;
    }, "primary");
    return h("div", { class: "card" }, h("div", { class: "pair" }, id, name, add));
  }
  const testChat = async (id) => {
    const answer = await act("/api/admin/notify/test", { id });
    if (answer) toast(answer.ok ? "Отправил в «" + answer.chat + "» — проверьте чат" : answer.error, !answer.ok);
  };

  PAGES.notify = { title: "Уведомления", about: "Какие грузы присылать и как часто", draw: () => {
    const now = settled();
    const paused = !!(state.pause && state.pause.paused);
    const cooldown = now.status_cooldown === null || now.status_cooldown === undefined ? 15 : now.status_cooldown;
    const confirm = now.status_confirm === null || now.status_confirm === undefined ? 2 : now.status_confirm;
    const minutes = [[0, "без ограничений"], [5, "5 мин"], [15, "15 мин"], [30, "30 мин"],
                     [60, "1 час"], [120, "2 часа"], [240, "4 часа"]];
    if (!minutes.some(([value]) => value === cooldown)) minutes.push([cooldown, cooldown + " мин"]);
    return [
      h("div", { class: "card" }, switchRow("Присылать грузы",
        paused ? (state.pause.note || "на паузе").replace(/^⏸\s*/, "") : "выключите — бот всё равно читает биржи и запоминает",
        !paused, (on) => act(on ? "/api/resume" : "/api/pause", {}, on ? "Грузы снова приходят" : "Уведомления на паузе",
                             async () => { await refreshState(); drawSettings(); }))),
      h("div", { class: "title", text: "Что присылать" }),
      h("div", { class: "card" },
        switchRow("Новые грузы", "", now.send_new !== false, (on) => saveNotify({ send_new: on })),
        switchRow("Вернулись на борд", "груз пропадал и появился снова", now.send_again !== false,
                  (on) => saveNotify({ send_again: on })),
        switchRow("Смена статуса", "Contact CHR ↔ Online only", now.send_changed !== false,
                  (on) => saveNotify({ send_changed: on }))),
      h("div", { class: "title", text: "На этом компьютере" }),
      h("div", { class: "card" },
        switchRow("Уведомления Windows", "груз всплывает справа внизу; нажатие открывает его в программе",
                  now.desktop !== false, (on) => saveNotify({ desktop: on })),
        switchRow("Только 🔥", "на компьютер — только грузы с хорошей ставкой", !!now.desktop_hot_only,
                  (on) => saveNotify({ desktop_hot_only: on }), now.desktop === false)),
      h("p", { class: "hint", text: "Работает в программе на компьютере. Звук и показ — по настройкам уведомлений Windows. Грузы в Telegram включаются и выключаются в «Чатах для грузов»." }),
      h("div", { class: "title", text: "Смена статуса" }),
      h("div", { class: "card" },
        segRow("Подтверждать чтениями", [[1, "1"], [2, "2"], [3, "3"], [4, "4"]], confirm,
               (value) => saveNotify({ status_confirm: value })),
        h("div", { class: "row" }, h("span", { class: "grow", text: "Про один груз не чаще" }),
          h("select", { class: "in", "aria-label": "статус не чаще",
                        onchange: (event) => saveNotify({ status_cooldown: Number(event.target.value) }) },
            minutes.map(([value, text]) => h("option", { value, text, selected: value === cooldown }))))),
      h("p", { class: "hint", text: "Статус «скачет», если биржа отвечает по-разному: подтверждение двумя чтениями отсекает такие скачки." }),
      h("div", { class: "card", style: "margin-top:20px" },
        navRow("bell", "#bf5af2", "Тихие часы, вес и ставка", "Правила", () => show("rules")),
        navRow("chats", "#30d158", "Куда присылать", "Чаты для грузов", () => go("chats")))];
  } };

  PAGES.message = { title: "Вид сообщения", about: "Что видно в сообщении о грузе", draw: () => {
    const hidden = new Set(settled().hidden || []);
    const rows = ((notify && notify.show) || []).map(([key, label]) =>
      switchRow(label, "", !hidden.has(key), (on) => saveNotify({ show: { [key]: on } })));
    return [h("div", { class: "title", text: "Так оно выглядит" }), samplePreview(hidden),
      h("div", { class: "title", text: "Строки и кнопки" }), h("div", { class: "card" }, rows),
      h("p", { class: "hint", text: "Заголовок и маршрут видны всегда. Нет данных у биржи — нет и строки." })];
  } };
  function samplePreview(hidden) {
    const lines = [["", "🆕 C.H. Robinson · Dallas, TX → Mundelein, IL", true], ["", ""],
                   ["", "Grand Prairie, TX → Mundelein, IL", true],
                   ["deadhead", "↳ подсыл 18 mi · от точки назначения 9 mi"],
                   ["dates", "🗓 Wed Nov 25, 08:00–15:00 → Fri Nov 27, 09:30"],
                   ["money", "💵 $2,900 · $3.00/mi (с подсылом $2.94) · 967 mi"],
                   ["cargo", "📦 Paper products · 25,000 lb"], ["truck", "🚛 Van · 53 ft"],
                   ["requirements", "⚠️ Liftgate"], ["shipper", "🏭 Acme Paper Co"],
                   ["booking", "📞 Contact CHR · 855-222-2931"],
                   ["cargo_value", "💰 Стоимость груза $40,000"],
                   ["age", "⏱ выложен 14:02 · дошёл меньше чем за минуту"], ["load_id", "# 575162180"]]
      .filter(([name]) => !name || !hidden.has(name));
    const bubble = h("div", { class: "bubble" }, lines.map(([, text, bold], index) =>
      [bold ? h("b", { text }) : text, index < lines.length - 1 ? "\n" : ""]));
    const keys = [["open_button", "🔗 Открыть груз"], ["map_button", "🗺 Маршрут"]]
      .filter(([name]) => !hidden.has(name));
    return h("div", { class: "chat" }, bubble,
      keys.length ? h("div", { class: "keys" }, keys.map(([, text]) => h("span", { text }))) : null);
  }

  PAGES.look = { title: "Оформление", about: "Тема, цвет, фон и текст", draw: () => lookBody(drawSettings) };
  PAGES.gchat = { title: "G-chat", about: "Кнопка «В G-chat» и расширение", draw: () => [
    h("div", { class: "card" }, navRow("gchat", "#34c759", "Чаты брокеров и расширение", "вкладка G-chat",
                                       () => show("gchat")))] };

  // ------------------------------------------------------------------ браузер (окно программы)
  let visits = [];
  let visitQuery = "";
  if (HOST) HOST.addEventListener("message", (event) => {
    const data = event.data || {};
    if (data.type === "done") toast(data.text);
    if (data.type === "history") {
      visits = data.items || [];
      if (current === "browser") drawVisits();
    }
  });
  loaders.browser = async () => {
    if (!HOST) return;
    const search = h("input", { class: "in", placeholder: "Поиск по истории…", value: visitQuery,
      "aria-label": "поиск по истории",
      oninput: (event) => {
        visitQuery = event.target.value;
        HOST.postMessage({ type: "history", query: visitQuery });
      } });
    const careful = (text, question, message) => h("button", { type: "button", class: "btn danger", text,
      onclick: async () => { if (await agree(question)) HOST.postMessage(message); } });
    fill("tab-browser",
      h("div", { class: "title", text: "Обслуживание" }),
      h("div", { class: "card" },
        h("div", { class: "sub", style: "padding-bottom:10px",
                   text: "Куки, кэш и входы на биржи хранятся в своей папке программы и переживают перезапуски." }),
        h("div", { class: "actions" },
          h("button", { type: "button", class: "btn", text: "Перезапустить браузер",
                        onclick: () => HOST.postMessage({ type: "browser.restart" }) }),
          careful("Очистить кэш", "Очистить кэш браузера?", { type: "browser.clear", what: "cache" }),
          careful("Очистить куки и входы", "Очистить куки? На все биржи придётся войти заново.",
                  { type: "browser.clear", what: "cookies" }))),
      h("div", { class: "title", text: "История" }),
      h("div", { class: "card" },
        h("div", { class: "row" }, h("div", { class: "grow" }, search),
          careful("Очистить", "Очистить историю браузера?", { type: "history.clear" })),
        h("div", { id: "visit-list" })));
    HOST.postMessage({ type: "history", query: visitQuery });
  };
  function drawVisits() {
    if (!$("visit-list")) return;
    const now = Date.now() / 1000;
    fill("visit-list", visits.length ? visits.slice(0, 200).map((item) => h("div", { class: "row" },
      h("div", { class: "grow", style: "min-width:0" },
        h("a", { href: item.url, target: "_blank", rel: "noopener", text: item.title || item.url }),
        h("div", { class: "sub", style: "overflow:hidden;white-space:nowrap;text-overflow:ellipsis",
                   text: ago(now - item.at) + " · " + item.url }))))
      : h("div", { class: "row sub", text: "История пуста" }));
  }

  // ------------------------------------------------------------------ журнал
  loaders.log = async () => {
    const data = await ask("/api/log");
    const problems = data.problems || [];
    fill("tab-log",
      h("div", { class: "title", text: "Предупреждения и ошибки" }),
      h("div", { class: "card" }, h("div", { class: "why", style: "max-height:260px;overflow:auto",
        text: problems.length ? problems.join("\n") : "Ошибок нет." })),
      h("div", { class: "title", text: "Журнал" }),
      h("div", { class: "card" }, h("div", { class: "why", style: "max-height:520px;overflow:auto",
        text: data.tail || "Журнал пуст." })),
      h("p", { class: "hint", text: "Весь журнал — в папке logs рядом с программой." }));
  };

  function settingRow(item, save) {
    const label = h("div", { class: "grow", style: "min-width:180px" },
      h("div", { text: item.label + (item.required ? " *" : "") }),
      item.hint ? h("div", { class: "sub", text: item.hint }) : null);
    if (item.kind === "switch") {
      return h("div", { class: "row" }, label, toggle(item.value, (on) => save(item.key, on), item.label));
    }
    if (item.kind === "secret") {
      const input = h("input", { class: "in", type: "password", autocomplete: "new-password", style: "max-width:280px",
        placeholder: item.set ? item.value + " — ввести новый" : "не задан", "aria-label": item.label,
        onchange: (event) => { const value = event.target.value.trim(); if (value) save(item.key, value); } });
      return h("div", { class: "row", style: "flex-wrap:wrap" }, label, input,
        item.set && !item.required ? h("button", { type: "button", class: "btn danger", text: "Убрать",
          onclick: async () => { if (await agree("Убрать «" + item.label + "»?")) save(item.key, null, "Убрано"); } })
          : null);
    }
    const wide = item.kind === "text";
    const input = h("input", { class: "in" + (wide ? "" : " short num"), value: item.value || "",
      inputmode: wide ? "text" : "decimal", style: wide ? "max-width:280px" : "", "aria-label": item.label,
      onchange: (event) => save(item.key, event.target.value.trim()) });
    return h("div", { class: "row", style: "flex-wrap:wrap" }, label, input);
  }

  // ------------------------------------------------------------------ оформление
  const wallPreview = (id, theme) => {
    const wall = WALLS.find(([name]) => name === id);
    if (id === "accent") return "radial-gradient(80% 100% at 20% 0%, var(--accent), " + theme.bg + ")";
    if (!wall || !wall[2]) return theme.bg;
    const [a, b, c] = wall[2];
    return "radial-gradient(60% 90% at 12% 8%, " + a + ", transparent 72%), radial-gradient(60% 90% at 92% 18%, "
      + b + ", transparent 72%), radial-gradient(70% 90% at 70% 110%, " + c + ", transparent 72%), " + theme.bg;
  };
  function lookBody(redraw) {
    const saveLook = (change) => {
      haptic("tap");
      look = { ...look, ...change };
      try { localStorage.setItem("navisphere-look", JSON.stringify(look)); } catch (e) {}
      applyLook();
      redraw();
    };
    const shade = resolved(look.theme);
    return [
      h("div", { class: "label", text: "Тема" }),
      h("div", { class: "themes" }, THEMES.map((theme) => {
        const sample = resolved(theme.id);
        return h("button", { type: "button", class: "theme" + (look.theme === theme.id ? " on" : ""),
                             onclick: () => saveLook({ theme: theme.id }) },
          h("span", { class: "preview", style: "background:" + wallPreview(look.wall, sample) },
            h("i", { style: "background:" + sample.card }), h("b", { style: "background:var(--accent)" })),
          theme.name);
      })),
      h("div", { class: "label", text: "Цвет акцента" }),
      h("div", { class: "accents" }, Object.entries(ACCENTS).map(([id, pair]) =>
        h("button", { type: "button", class: "accent" + (look.accent === id ? " on" : ""),
                      title: ACCENT_NAMES[id], "aria-label": ACCENT_NAMES[id],
                      style: "background:" + pair[shade.dark ? 0 : 1], onclick: () => saveLook({ accent: id }) }))),
      h("div", { class: "label", text: "Фон" }),
      h("div", { class: "themes" }, WALLS.map(([id, name]) =>
        h("button", { type: "button", class: "theme" + (look.wall === id ? " on" : ""), onclick: () => saveLook({ wall: id }) },
          h("span", { class: "preview", style: "background:" + wallPreview(id, shade) }), name))),
      h("div", { class: "label", text: "Текст и вид" }),
      h("div", { class: "card" },
        segRow("Размер текста", [["s", "Мелкий"], ["m", "Обычный"], ["l", "Крупный"]], look.size,
               (value) => saveLook({ size: value })),
        segRow("Плотность", [["normal", "Свободно"], ["compact", "Плотно"]], look.density,
               (value) => saveLook({ density: value })),
        switchRow("Матовое стекло", "выключите — карточки станут сплошными", look.glass, (on) => saveLook({ glass: on })),
        switchRow("Жирный текст", "", look.bold, (on) => saveLook({ bold: on })),
        switchRow("Анимации", "", look.motion, (on) => saveLook({ motion: on }))),
      h("div", { class: "actions", style: "padding:6px 2px 0" },
        button("Как было по умолчанию", () => saveLook({ ...LOOK }), "danger")),
      h("p", { class: "hint", text: "Оформление хранится в этом окне: на телефоне можно выбрать своё." })];
  }
  function openLook() {
    if ($("look")) return;
    const back = h("div", { class: "sheet-back", id: "look",
                            onclick: (event) => { if (event.target === back) back.remove(); } });
    document.body.append(back);
    drawLook();
  }
  function drawLook() {
    const back = $("look");
    if (!back) { if (current === "settings") drawSettings(); return; }
    const scroll = back.firstChild ? back.firstChild.scrollTop : 0;
    back.replaceChildren(h("div", { class: "sheet", role: "dialog", "aria-label": "Оформление" },
      h("div", { class: "grabber" }),
      h("div", { class: "row", style: "padding:0 2px;min-height:44px" },
        h("div", { class: "grow name", style: "font-size:1.25rem", text: "Оформление" }),
        button("Готово", () => back.remove(), "primary")),
      lookBody(drawLook)));
    back.firstChild.scrollTop = scroll;
    if (current === "settings" && !page) drawSettings();
  }
  // Клавиши: Ctrl+1…9 — разделы, Ctrl+F или «/» — поиск по грузам. По коду клавиши, а не
  // по букве: в русской раскладке Ctrl+F — это Ctrl+А.
  document.addEventListener("keydown", (event) => {
    const target = event.target || {};
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName || "") || target.isContentEditable;
    const ctrl = (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;
    const digit = /^Digit([1-9])$/.exec(event.code || "");
    if (ctrl && digit) {
      const tab = visibleTabs()[Number(digit[1]) - 1];
      if (tab) { event.preventDefault(); haptic("tap"); show(tab[0]); }
      return;
    }
    if ((ctrl && event.code === "KeyF") || (!typing && !ctrl && event.key === "/")) {
      event.preventDefault();
      if (current !== "loads") show("loads");
      focusSearch();
    }
  });
  // Поиск по ленте: если «Грузы» ещё не нарисованы, курсор встанет, как только появятся.
  let wantSearch = false;
  function focusSearch() {
    const box = $("feed-search");
    wantSearch = !box || $("tab-loads").hidden;
    if (!wantSearch) { box.focus(); box.select(); }
  }
  $("look-button").append(svg(ICONS.paint), h("span", { text: "Оформление" }));
  $("look-button").addEventListener("click", openLook);
  $("avatar").prepend(svg(BOT));
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && $("look")) $("look").remove(); });

  // ------------------------------------------------------------------ старт
  // Сначала состояние: от него зависит, есть ли вкладка «Настройки».
  refreshState()
    .catch((error) => { $("dot").className = "dot bad"; $("state").textContent = error.message; })
    .finally(() => show(allowed(current) ? current : "loads"));
  setInterval(() => {
    if (document.hidden) return;
    refreshState().catch(() => {});
    if (current === "loads" && !loadingCards) loaders.loads().catch(() => {});
  }, 10000);
})();
"""

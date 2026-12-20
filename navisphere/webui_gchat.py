"""Вкладка «G-chat» в меню: чей чат чей, готовы ли чаты и стоит ли расширение.

Сверху — связь с расширением в браузере; не поставлено — три шага, как поставить. Ниже у
каждого брокера свой чат: его выбирают по имени из открытых сейчас в браузере (или
вставляют ссылку) — и рядом видно, готов ли чат принять номер сразу. Состояние обновляется
само раз в несколько секунд, но не перерисовывает то, что человек сейчас заполняет.

Данные — `/api/gchat` (`webapi.Api._gchat`), выводятся только текстом.
"""

GCHAT_STYLE = r"""
  /* ---- вкладка «G-chat» ---- */
  .gchat-label { width: 62px; flex: none; }
  .gchat-chat { flex-wrap: wrap; }
  .gchat-chat select.in { flex: 1; min-width: 150px; text-overflow: ellipsis; }
  .gchat-paste { flex-basis: 100%; padding-left: 74px; }
  .gchat-step { align-items: flex-start; }
  .gchat-step .step { width: 26px; height: 26px; border-radius: 50%; flex: none; display: grid;
                      place-items: center; background: var(--accent); color: var(--on-accent);
                      font-size: .84rem; font-weight: 700; margin-top: 2px; }
  .gchat-step .grow { padding-top: 3px; }
  #gchat-setup summary { list-style: none; cursor: pointer; }
  #gchat-setup summary::-webkit-details-marker { display: none; }
  #gchat-setup details[open] summary .chev { transform: rotate(90deg); }
  @media (max-width: 520px) { .gchat-paste { padding-left: 0; } .gchat-step { flex-wrap: wrap; }
                              .gchat-step .grow { flex-basis: calc(100% - 38px); }
                              .gchat-step .btn { margin-left: 38px; }
                              .gchat-label { width: 44px; } .gchat-chat select.in { min-width: 96px; } }
"""

GCHAT_SCRIPT = r"""window.NavisphereGchat = (function () {
  "use strict";
  const REFRESH_MS = 2500;
  const PASTE = "paste";
  const EXTENSIONS = "chrome://extensions";
  const TEXTS = [["{load_id} - d", "Номер - d"], ["{link}", "Ссылка на груз"],
                 ["{load_id} - d {link}", "Номер и ссылка"]];
  // Готов ли чат принять номер сразу: подпись и цвет.
  const STATES = { ready: ["готов", "good"], loading: ["открывается…", ""],
                   asleep: ["просыпается…", ""], login: ["войдите в Google", "bad"],
                   lost: ["чат не открылся", "bad"] };

  return function create(tools) {
    const { h, ask, act, toast, fill, toggle, ago, visible, isAdmin } = tools;
    let data = {};
    let drawn = "";
    // Кому сейчас вставляют ссылку: slug биржи или "common".
    let pasting = "";

    const settings = () => data.gchat || {};
    const extension = () => data.extension || { connected: false, tabs: [] };
    const tail = (key) => "Чат …" + String(key || "").slice(-5);
    const nameOf = (chat) => chat.title || tail(chat.key);
    const save = (changes, done) => act("/api/gchat", changes, done || "Сохранено", (answer) => {
      pasting = "";
      draw(answer);
    });

    async function load() { draw(await ask("/api/gchat")); }

    function draw(next) {
      if (next) data = next;
      drawn = JSON.stringify(data);
      const common = settings().url;
      fill("tab-gchat",
        link(),
        h("div", { class: "title", text: "Чаты брокеров" }),
        h("p", { class: "hint", style: "margin:0 18px 10px", text: "Выберите каждому брокеру его чат: в списке — чаты, открытые "
          + "сейчас в браузере. Или в самом Google Chat: откройте чат, нажмите на значок расширения и выберите брокера." }),
        (data.brokers || []).map(card),
        h("div", { class: "title", text: "Общий чат" }),
        h("div", { class: "card", "data-broker": "common" },
          chatRow({ slug: "common", name: "для остальных", url: common, key: keyOf(common),
                    own: !!common, button: !!common }, (url) => save({ url }, url ? "Общий чат сохранён" : "Общий чат убран")),
          h("div", { class: "row" }, label("Текст"),
            textChoice(settings().template || "{load_id} - d", false, (template) => save({ template })))),
        h("p", { class: "hint", text: "Сюда идут грузы брокеров, у которых своего чата нет. В своём тексте можно писать "
          + "{load_id}, {link}, {route}, {rate}." }));
    }

    // ---------------------------------------------------------- расширение
    function link() {
      const state = extension();
      if (state.connected) {
        const count = state.tabs.filter((chat) => chat.state === "ready").length;
        return h("div", { class: "card", id: "gchat-link" }, h("div", { class: "row" },
          h("span", { class: "dot ok" }),
          h("div", { class: "grow" }, h("div", { class: "name", text: "Расширение на связи" }),
            h("div", { class: "sub", text: "Чаты брокеров открыты в фоне — номер уходит сразу после нажатия." })),
          h("span", { class: "pill" + (count ? " good" : ""), "data-count": "",
                      text: "готово чатов: " + count })));
      }
      const known = !!state.seen_at;
      const head = state.problem ? ["bad", "Связь с расширением не работает", state.problem]
        : known ? ["wait", "Расширение сейчас не на связи",
                   "Откройте браузер, где оно стоит" + (state.running ? "" : ", и запустите бота")
                   + ". Было на связи " + ago(Math.max(0, Date.now() / 1000 - state.seen_at)) + "."]
        : ["bad", "Расширение ещё не поставлено",
           "Номер в Google Chat пишет оно — из вашего браузера, от вашего имени. Ставится один раз."];
      return h("div", { class: "card", id: "gchat-setup" },
        h("div", { class: "row" }, h("span", { class: "dot " + head[0] }),
          h("div", { class: "grow" }, h("div", { class: "name", text: head[1] }),
            h("div", { class: "sub", text: head[2] }))),
        known ? h("details", {}, h("summary", { class: "row" },
          h("span", { class: "grow", text: "Поставить заново" }), h("span", { class: "chev", text: "›" })), steps())
          : steps());
    }

    function steps() {
      if (!isAdmin()) return [h("div", { class: "row" }, h("div", { class: "grow sub",
        text: "Ставится на компьютере: откройте вкладку «G-chat» в окне программы — там шаги и кнопки." }))];
      const step = (number, text, sub, button) => h("div", { class: "row gchat-step" },
        h("span", { class: "step", text: String(number) }),
        h("div", { class: "grow" }, h("div", { text }), sub ? h("div", { class: "sub", text: sub }) : null), button);
      return [
        step(1, "Откройте " + EXTENSIONS, "В том браузере, где открыт Google Chat. В Edge — edge://extensions.",
          h("button", { type: "button", class: "btn", text: "Скопировать адрес",
                        onclick: () => copy(EXTENSIONS, "Адрес скопирован — вставьте его в адресную строку") })),
        step(2, "Включите «Режим разработчика»", "Переключатель справа вверху."),
        step(3, "Нажмите «Загрузить распакованное» и выберите папку gchat-extension",
          "Кнопка откроет папку и скопирует путь к ней — его можно вставить в окно выбора.",
          h("button", { type: "button", class: "btn primary", text: "Открыть папку", onclick: async () => {
            const answer = await act("/api/admin/open", { what: "extension" });
            if (answer) copy(answer.opened, "Папка открыта, путь скопирован");
          } })),
        h("div", { class: "row" }, h("div", { class: "grow sub", text: "Когда расширение пишет в чат, браузер сверху "
          + "ненадолго показывает полоску про отладку: так оно печатает. Нажимать в ней ничего не нужно." }))];
    }

    async function copy(text, done) {
      try { await navigator.clipboard.writeText(text); toast(done); }
      catch (error) { toast(text); }
    }

    // ---------------------------------------------------------- брокеры
    const label = (text) => h("span", { class: "sub gchat-label", text });

    function card(broker) {
      const own = (settings().chats || {})[broker.slug] || {};
      const boards = settings().boards || [];
      const channels = (data.channels || []).filter((channel) => channel.board === broker.slug);
      const setButton = (want) => save(
        { boards: boards.filter((slug) => slug !== broker.slug).concat(want ? [broker.slug] : []) },
        want ? "Кнопка под грузами " + broker.name : "Кнопки под грузами " + broker.name + " больше нет");
      return h("div", { class: "card", "data-broker": broker.slug },
        h("div", { class: "row" },
          h("div", { class: "grow" }, h("div", { class: "name", text: broker.name }),
            h("div", { class: "sub", text: broker.button ? "кнопка «💬 В G-chat» под грузами" : "без кнопки — выберите чат" })),
          toggle(broker.button, setButton, "кнопка G-chat под грузами " + broker.name)),
        chatRow(broker, (url) => save({ chats: { [broker.slug]: { url } } },
          broker.name + (url ? ": чат выбран" : ": пишет в общий чат"))),
        broker.button ? [
          h("div", { class: "row" }, label("Текст"),
            textChoice(own.template || "", true, (template) => save({ chats: { [broker.slug]: { template } } }))),
          channels.map((channel) => h("div", { class: "row" },
            h("div", { class: "grow" },
              h("div", { text: channels.length > 1 ? "Отправлять сами: " + channel.name.replace(/^CH — /, "")
                                                    : "Отправлять сами" }),
              h("div", { class: "sub", text: "без нажатия: новый груз уйдёт брокеру одновременно с уведомлением вам" })),
            toggle((settings().autosend || {})[channel.id],
                   (on) => save({ autosend: { [channel.id]: on } },
                                channel.name + (on ? ": новые грузы уходят сами" : ": только по кнопке")),
                   "автоотправка " + channel.name)))] : null);
    }

    // Строка «Чат»: открытые сейчас — по имени, своя ссылка — внизу списка.
    function chatRow(broker, choose) {
      const open = extension().tabs || [];
      const names = open.map(nameOf);
      const common = broker.slug === "common" ? "Не выбран" : settings().url ? "Общий чат" : "Не выбран";
      const options = open.map((chat, index) => h("option", { value: chat.url,
        text: names.indexOf(names[index]) === names.lastIndexOf(names[index]) ? names[index]
              : names[index] + " · " + tail(chat.key), selected: broker.own && chat.key === broker.key }));
      const listed = !broker.own || open.some((chat) => chat.key === broker.key);
      const select = h("select", { class: "in", "aria-label": "чат " + broker.name, onchange: (event) => {
        if (event.target.value === PASTE) { pasting = broker.slug; draw(); focusPaste(); return; }
        pasting = "";
        choose(event.target.value);
      } },
        h("option", { value: "", text: common, selected: !broker.own && pasting !== broker.slug }),
        listed ? null : h("option", { value: broker.url, text: tail(broker.key), selected: pasting !== broker.slug }),
        options.length ? h("optgroup", { label: "Открыты в браузере" }, options) : null,
        h("option", { value: PASTE, text: "Вставить ссылку…", selected: pasting === broker.slug }));
      return h("div", { class: "row gchat-chat" }, label("Чат"), select, pill(broker),
        pasting === broker.slug ? h("div", { class: "gchat-paste" },
          h("input", { class: "in", id: "gchat-paste", placeholder: "https://chat.google.com/…", inputmode: "url",
                       autocomplete: "off", "aria-label": "ссылка на чат " + broker.name,
                       onchange: (event) => { const url = event.target.value.trim(); if (url) choose(url); } }),
          h("div", { class: "sub", text: "Из адресной строки браузера, когда открыт нужный чат." })) : null);
    }

    function focusPaste() { const field = document.getElementById("gchat-paste"); if (field) field.focus(); }

    // Готов ли чат: без расширения об этом говорит карточка сверху.
    function pill(broker) {
      const [text, mood] = moodOf(broker.key, broker.button && !!broker.url);
      return h("span", { class: "pill " + mood, "data-key": broker.key || "", "data-on": broker.button ? "1" : "",
                         hidden: !text, text });
    }
    function moodOf(key, wanted) {
      if (!wanted || !extension().connected) return ["", ""];
      const chat = (extension().tabs || []).find((item) => item.key === key);
      return chat ? STATES[chat.state] || STATES.loading : ["откроется сам", ""];
    }

    function keyOf(url) {
      const found = /\/(?:room|dm|space|chat)\/([A-Za-z0-9_-]{6,})/.exec(url || "");
      return found ? found[1] : "";
    }

    function textChoice(value, withDefault, choose) {
      const known = TEXTS.some(([template]) => template === value);
      const custom = h("input", { class: "in", value: known || !value ? "" : value, hidden: known || !value,
        placeholder: "{load_id} - d", style: "margin-top:8px", "aria-label": "свой текст",
        onchange: (event) => choose(event.target.value.trim()) });
      const select = h("select", { class: "in", "aria-label": "что писать в чат",
        onchange: (event) => {
          if (event.target.value === "custom") { custom.hidden = false; custom.focus(); return; }
          custom.hidden = true; choose(event.target.value);
        } },
        (withDefault ? [["", "Как в общем"]] : []).concat(TEXTS, [["custom", "Свой текст…"]]).map(([template, text]) =>
          h("option", { value: template, text,
                        selected: template === "custom" ? !known && !!value : template === (value || "") })));
      return h("div", { class: "grow" }, select, custom);
    }

    // ---------------------------------------------------------- обновление
    // Человек что-то заполняет — поля не трогаем, меняем только подписи «готов».
    const busy = () => {
      const now = document.activeElement;
      return !!pasting || !!(now && now.closest && now.closest("#tab-gchat") && /^(INPUT|SELECT)$/.test(now.tagName)
                             && now.type !== "checkbox");
    };
    function drawPills() {
      document.querySelectorAll("#tab-gchat .pill[data-key]").forEach((node) => {
        const [text, mood] = moodOf(node.dataset.key, node.dataset.on === "1" && !!node.dataset.key);
        node.textContent = text;
        node.className = "pill " + mood;
        node.hidden = !text;
      });
    }
    setInterval(async () => {
      if (document.hidden || !visible()) return;
      let next;
      try { next = await ask("/api/gchat"); } catch (error) { return; }
      if (!visible() || JSON.stringify(next) === drawn) return;
      if (busy()) { data = { ...data, extension: next.extension }; drawPills(); return; }
      draw(next);
    }, REFRESH_MS);

    return { load };
  };
})();
"""

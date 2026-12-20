"""Вкладка «Маршруты» в меню: короткий список, карточка маршрута и новый маршрут.

Сверху переключатель «Мои маршруты | Новый маршрут» и карта (`webui_map.py`) — общая для
обоих режимов. В списке у маршрута одна строка: имя, биржи, дедхед или штаты и сколько
грузов он прислал; нажатие (или нажатие на дугу на карте) открывает карточку: биржи,
дедхед, трейлер и вес, пауза, обратный, удаление и грузы, пришедшие по этому маршруту.
«Новый маршрут» — форма карты (город или штаты на каждом конце), а ручной ввод свёрнут.
"""

ROUTES_STYLE = r"""
  /* ---- вкладка «Маршруты» ---- */
  .routes-modes { display: flex; margin: 6px 0 12px; }
  .routes-modes .seg { flex: 1; display: flex; }
  .routes-modes .seg button { flex: 1; padding: 8px 10px; font-size: .92rem; }
  .route-find { margin: 0 0 10px; }
  .route-row .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .route-row .pill { flex: none; }
  .route-head .name { font-size: 1.12rem; }
  .route-end .name { overflow-wrap: anywhere; }
  .manual summary { list-style: none; cursor: pointer; }
  .manual summary::-webkit-details-marker { display: none; }
  .manual[open] summary .chev { transform: rotate(90deg); }
  .manual summary .chev { transition: transform .15s ease; }
  .route-flash { animation: route-flash 1.6s ease; }
  @keyframes route-flash { 25% { box-shadow: 0 0 0 3px var(--accent); } }
  :root[data-motion=off] .route-flash { animation: none; }
"""

ROUTES_SCRIPT = r"""window.NavisphereRoutes = (function () {
  "use strict";
  const ENDS = ["origin", "destination"];
  const END = { origin: { label: "Откуда", letter: "A" }, destination: { label: "Куда", letter: "B" } };
  // Тип трейлера и вес у каждого маршрута (equipment.py): биржи ищут его своими кодами.
  const TRAILERS = [["van", "Dry Van"], ["reefer", "Reefer"], ["flatbed", "Flatbed"],
                    ["power_only", "Power Only"]];
  const LOADS_SHOWN = 60;
  const pounds = (value) => Number(value || 0).toLocaleString("ru-RU");
  const kilos = (value) => Math.round(Number(value || 0) / 2.20462).toLocaleString("ru-RU");

  return function create(tools) {
    const { h, svg, ask, act, toast, haptic, agree, fill, ago, loadCard, openLoads } = tools;
    let data = { routes: [], boards: [], waiting: [], counts: {} };
    let mode = "list";
    let opened = "";
    let flown = "";
    let query = "";
    let map = null;
    // Грузы открытого маршрута: по всей ленте, с сервера.
    let routeLoads = { name: "", items: null };

    const routeOf = (name) => (data.routes || []).find((route) => route.name === name);
    const colorOf = (route) => window.NavisphereMap ? window.NavisphereMap.colorOf(route) : "var(--accent)";
    const statesOf = (route, end) => (route.states && route.states[end]) || null;
    const placeOf = (route, end) => (route.name.split(" → ")[end === "origin" ? 0 : 1] || "").trim();
    const shortOf = (slug) => ((data.boards || []).find((board) => board.slug === slug) || {}).short || slug;

    async function load() { draw(await ask("/api/routes")); }

    function draw(next) {
      if (next) data = { ...next, counts: next.counts || data.counts || {} };
      if (!map && window.NavisphereMap) {
        map = window.NavisphereMap({ h, svg, ask, toast, haptic, reload: load, onPick: open });
      }
      if (opened && !routeOf(opened)) opened = "";
      fill("tab-routes", modes(), map ? map.node : null,
           mode === "new" ? newRoute() : opened ? detail(routeOf(opened)) : list());
      if (!map) return;
      map.setMode(mode);
      map.update(data);
      if (mode === "list" && opened !== flown) { flown = opened; map.focus(opened); }
    }

    function setMode(next) {
      if (mode === next) return;
      haptic("tap");
      mode = next;
      flown = "";
      draw();
      window.scrollTo(0, 0);
    }

    function open(name) {
      if (mode !== "list") return;
      if ((name || "") !== opened) routeLoads = { name: "", items: null };
      opened = name || "";
      draw();
    }

    function modes() {
      const count = (data.routes || []).length;
      const button = (value, label) => h("button", { type: "button", class: mode === value ? "on" : "",
        text: label, "aria-pressed": mode === value ? "true" : "false", onclick: () => setMode(value) });
      return h("div", { class: "routes-modes" },
        h("div", { class: "seg", role: "group", "aria-label": "Маршруты" },
          button("list", "Мои маршруты · " + count), button("new", "+ Новый маршрут")));
    }

    const waitingHint = () => (data.waiting || []).length
      ? h("p", { class: "hint", style: "margin:0 18px 12px",
                 text: "Ставится на биржи: " + data.waiting.join("; ") }) : null;

    // ------------------------------------------------------------ список
    // «CH · Uber · Echo · 150 / 200 mi» или «… · 120 mi / штаты».
    function summary(route) {
      const boards = (route.boards || []).map(shortOf).join(" · ") || "нет бирж";
      const ends = ENDS.map((end) => statesOf(route, end) ? "штаты"
        : route[end] ? route[end] + " mi" : "—").join(" / ");
      return boards + " · " + ends;
    }

    function countPill(route) {
      const count = (data.counts || {})[route.name];
      if (!count) return null;
      return count.today ? h("span", { class: "pill good", text: count.today + " сегодня" })
        : h("span", { class: "pill", text: count.total + " всего" });
    }

    function list() {
      const routes = data.routes || [];
      const nothing = h("div", { class: "empty", hidden: true, text: "Ничего не нашлось" });
      // Поиск прячет строки на месте — без перерисовки вкладки.
      const filter = () => {
        const words = query.trim().toLowerCase();
        let left = 0;
        rows.forEach((row) => {
          row.hidden = !!words && !row.dataset.name.toLowerCase().includes(words);
          left += row.hidden ? 0 : 1;
        });
        nothing.hidden = left > 0 || !routes.length;
      };
      const find = routes.length > 4 ? h("input", { class: "in route-find", type: "search",
        placeholder: "Найти маршрут", value: query, "aria-label": "Найти маршрут",
        oninput: (event) => { query = event.target.value; filter(); } }) : null;
      const rows = routes.map((route) => h("div", { class: "row link route-row", role: "button", tabindex: 0,
          "data-name": route.name,
          onclick: () => open(route.name),
          onkeydown: (event) => { if (event.key === "Enter") open(route.name); } },
        h("span", { class: "map-swatch", style: "background:" + colorOf(route) }),
        h("div", { class: "grow" }, h("div", { class: "name", text: route.name }),
          h("div", { class: "sub", text: summary(route) })),
        countPill(route),
        route.paused ? h("span", { class: "pill warn", text: "пауза" }) : null,
        h("span", { class: "chev", text: "›" })));
      filter();
      return [
        h("div", { class: "title", text: "Маршруты" }),
        find, waitingHint(),
        h("div", { class: "card" }, rows, nothing, routes.length ? null : h("div", { class: "empty",
          text: "Маршрутов пока нет — нажмите «+ Новый маршрут»" })),
        routes.length ? h("p", { class: "hint", text: "Нажмите на маршрут или на его дугу на карте — откроется карточка." }) : null,
      ];
    }

    // ------------------------------------------------------------ карточка
    function detail(route) {
      if (routeLoads.name !== route.name) fetchLoads(route.name);
      const count = (data.counts || {})[route.name];
      const counted = count ? "прислано " + count.today + " сегодня · " + count.total + " всего" +
                              (count.last ? " · последний " + ago(Date.now() / 1000 - count.last) : "")
        : "грузов по нему ещё не было";
      return [
        h("button", { type: "button", class: "back", onclick: () => open("") },
          h("span", { text: "‹" }), "Все маршруты"),
        h("div", { class: "card", style: "margin-top:14px" },
          h("div", { class: "row route-head" },
            h("span", { class: "map-swatch", style: "background:" + colorOf(route) }),
            h("div", { class: "grow" }, h("div", { class: "name", text: route.name }),
              h("div", { class: "sub", text: (route.paused ? "на паузе — не ищется" : "ищется") + " · " + counted })),
            route.paused ? h("span", { class: "pill warn", text: "пауза" }) : null)),
        h("div", { class: "title", text: "Биржи" }),
        h("div", { class: "card" }, h("div", { class: "chips", style: "padding-top:12px" }, boardChips(route))),
        h("div", { class: "title", text: "Откуда и куда" }),
        h("div", { class: "card" }, ENDS.map((end) => endRows(route, end)),
          ENDS.some((end) => statesOf(route, end)) ? h("p", { class: "hint", style: "margin:0 var(--pad) 12px",
            text: "Грузы из других штатов бот отсеивает сам. Изменить штаты — создайте маршрут заново." }) : null),
        h("div", { class: "title", text: "Трейлер и вес" }),
        h("div", { class: "card" }, trailerRows(route)),
        h("div", { class: "card" }, h("div", { class: "actions", style: "padding-top:14px" },
          h("button", { type: "button", class: "btn", text: route.paused ? "Продолжить" : "Пауза",
            onclick: () => act("/api/route/pause", { name: route.name, paused: !route.paused },
                               route.paused ? "Снова ищется" : "На паузе", draw) }),
          route.reversible ? h("button", { type: "button", class: "btn", text: "Обратный",
            onclick: () => act("/api/route/reverse", { name: route.name }, null, (answer) => {
              toast(answer.existed ? "Обратный уже есть: " + answer.name : "Обратный маршрут ставится на биржи");
              draw(answer);
            }) }) : null,
          h("button", { type: "button", class: "btn danger", text: "Удалить",
            onclick: async () => {
              if (!await agree("Удалить маршрут «" + route.name + "» со всех бирж?")) return;
              act("/api/route/delete", { name: route.name }, "Маршрут удалён",
                  (answer) => { opened = ""; draw(answer); });
            } }))),
        h("div", { class: "title", text: "Грузы по маршруту" }),
        h("div", { class: "card" }, loadsList(route)),
        routeLoads.items && routeLoads.items.length ? h("div", { class: "actions", style: "padding:0 4px 8px" },
          h("button", { type: "button", class: "btn", text: "Открыть во вкладке «Грузы»",
                        onclick: () => openLoads(route.name) })) : null,
      ];
    }

    function boardChips(route) {
      return (data.boards || []).map((board) => {
        const queued = (route.queued || []).includes(board.slug) || (route.queued || []).includes("все биржи");
        const on = route.boards.includes(board.slug);
        return h("button", { type: "button", class: "chip" + (on ? " on" : "") + (queued ? " wait" : ""),
          text: board.short + (queued ? " …" : ""), disabled: queued,
          title: queued ? "ставится на биржу" : (on ? "убрать с биржи" : "поставить на биржу"),
          onclick: () => act("/api/route/board", { name: route.name, slug: board.slug, on: !on },
                             on ? "Убрал с " + board.short : "Ставлю на " + board.short, draw) });
      });
    }

    function endRows(route, end) {
      const states = statesOf(route, end);
      const head = h("div", { class: "row map-end route-end" },
        h("span", { class: "map-dot " + end, text: END[end].letter }),
        h("div", { class: "grow" },
          h("div", { class: "sub", text: END[end].label + (states ? " — штаты" : "") }),
          h("div", { class: "name", text: states ? states.join(", ") : placeOf(route, end) })));
      return states ? head : [head, radiusRow(route, end)];
    }

    // Ползунок дедхеда: круг на карте меняется сразу, сохраняется — когда отпустили.
    function radiusRow(route, end) {
      const value = route[end] || 150;
      const shown = h("span", { class: "map-mi", text: route[end] ? route[end] + " mi" : "—" });
      const paint = (input) => input.style.setProperty("--p", ((Number(input.value) - 25) / 475 * 100) + "%");
      const input = h("input", { type: "range", class: "map-range", min: 25, max: 500, step: 5, value,
        "aria-label": "Дедхед, " + END[end].label.toLowerCase() + ", мили",
        oninput: (event) => {
          paint(event.target);
          shown.textContent = event.target.value + " mi";
          if (map) map.preview({ [end]: Number(event.target.value) });
        },
        onchange: (event) => act("/api/settings/radius", { route: route.name, [end]: Number(event.target.value) },
                                 "Дедхед сохранён на всех биржах маршрута", load) });
      paint(input);
      return h("div", { class: "row map-radius" }, h("span", { class: "sub", text: "Дедхед" }), input, shown);
    }

    function trailerRows(route) {
      const chosen = new Set(route.trailers || ["van"]);
      const own = route.own_weight ? route.max_weight : 0;
      const save = (trailers, weight) => act("/api/route/filters",
        { name: route.name, trailers, max_weight: weight }, "Сохранено на всех биржах маршрута", draw);
      const weight = h("input", { class: "in short", inputmode: "numeric", "aria-label": "Вес до, lb",
        value: own ? String(own) : "", placeholder: pounds(route.max_weight),
        onchange: (event) => save([...chosen], event.target.value.trim() || 0) });
      return [
        h("div", { class: "chips", style: "padding-top:12px", "aria-label": "Тип трейлера" },
          TRAILERS.map(([kind, label]) => {
            const on = chosen.has(kind);
            return h("button", { type: "button", class: "chip" + (on ? " on" : ""), text: label,
              "aria-pressed": on ? "true" : "false",
              onclick: () => {
                const next = new Set(chosen);
                if (on) next.delete(kind); else next.add(kind);
                if (!next.size) { toast("Нужен хотя бы один тип трейлера", true); return; }
                save(TRAILERS.map(([id]) => id).filter((id) => next.has(id)), own);
              } });
          })),
        h("div", { class: "row" },
          h("div", { class: "grow" }, h("div", { class: "sub", text: "Вес до, lb" }),
            h("div", { class: "sub", text: own ? "≈ " + kilos(own) + " кг · свой у маршрута"
                                               : "пусто — общий из правил (" + pounds(route.max_weight) + " lb)" })),
          weight),
      ];
    }

    function fetchLoads(name) {
      routeLoads = { name, items: null };
      ask("/api/loads", { lane: name }).then((answer) => {
        if (routeLoads.name !== name) return;
        routeLoads = { name, items: answer.loads || [] };
        if (mode === "list" && opened === name) draw();
      }).catch((error) => {
        if (routeLoads.name === name) routeLoads = { name, items: [] };
        toast(error.message, true);
      });
    }

    function loadsList() {
      if (routeLoads.items === null) return h("div", { class: "empty", text: "Загружаю…" });
      if (!routeLoads.items.length) {
        return h("div", { class: "empty", text: "По этому маршруту бот ещё ничего не присылал" });
      }
      const now = Date.now() / 1000;
      return routeLoads.items.slice(0, LOADS_SHOWN).map((item) => loadCard(item, now));
    }

    // ------------------------------------------------------------ новый
    function newRoute() {
      const from = h("input", { class: "in", placeholder: "Откуда", autocomplete: "off" });
      const to = h("input", { class: "in", placeholder: "Куда", autocomplete: "off" });
      const add = h("button", { type: "button", class: "btn primary", text: "Искать везде",
        onclick: async () => {
          if (!from.value.trim() || !to.value.trim()) { toast("Укажите оба конца", true); return; }
          add.disabled = true;
          await act("/api/route", { origin: from.value.trim(), destination: to.value.trim() },
                    "Принял — маршрут появится на всех биржах", load);
          add.disabled = false;
        } });
      return [
        map ? map.panel : h("p", { class: "hint", style: "margin:0 18px 12px",
                                   text: "Карты нет — впишите маршрут вручную ниже." }),
        waitingHint(),
        h("details", { class: "card manual", open: !map },
          h("summary", { class: "row link" }, h("span", { class: "grow name", text: "Вписать вручную" }),
            h("span", { class: "chev", text: "›" })),
          h("div", { class: "pair" }, from, to, add),
          h("p", { class: "hint", style: "margin:0 18px 14px",
                   text: "Город и штат: Mundelein, IL → Dallas, TX. Или штаты целиком: FL → IN, OH, IL, WI." })),
      ];
    }

    return { load, draw };
  };
})();
"""

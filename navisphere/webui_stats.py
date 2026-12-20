"""Статистика в «Грузах»: по каждой бирже и по каждому направлению поиска.

Под карточкой бота — карточка «Статистика» с переключателем «Биржи / Направления»:
* биржи — сколько грузов на борде сейчас, как часто читается (или почему не читается),
  сколько прислано сегодня и когда последний; нажатие раскрывает её направления —
  грузы на каждом и лучшая ставка за милю;
* направления — сколько грузов на всех биржах вместе и на каждой, прислано сегодня,
  лучшая ставка, последний присланный; на паузе — с пометкой и в конце списка.

Данные — `/api/stats` (`board_stats.py`), выводятся только текстом.
"""

STATS_STYLE = r"""
  /* ---- статистика в «Грузах» ---- */
  .statcard .stat-head { min-height: 50px; }
  .statcard .stat-head .grow { font-weight: 700; font-size: 1.04rem; letter-spacing: -.01em; }
  .stat-row .name { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
                    font-weight: var(--strong); }
  .stat-row[role=button] { cursor: pointer; }
  .stat-num { display: flex; flex-direction: column; align-items: flex-end; min-width: 66px; flex: none; }
  .stat-num b { font-size: 1.4rem; font-weight: 750; letter-spacing: -.02em; line-height: 1.1;
                font-variant-numeric: tabular-nums; }
  .stat-num span { color: var(--muted); font-size: .72rem; white-space: nowrap; }
  .meter { height: 4px; border-radius: 4px; background: var(--fill); margin-top: 8px; overflow: hidden; }
  .meter i { display: block; height: 100%; border-radius: inherit; background: var(--accent);
             transition: width .45s ease; }
  .stat-boards { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
  .stat-chip { background: var(--fill); border-radius: 999px; padding: 2px 9px; font-size: .74rem;
               font-weight: 600; color: var(--muted); font-variant-numeric: tabular-nums; }
  .stat-chip.has { color: var(--text); }
  .stat-chip.bad { color: var(--bad); background: rgba(255, 69, 58, .14); }
  .statcard .bad-text { color: var(--bad); }
  .pill.bad { background: rgba(255, 69, 58, .16); color: var(--bad); }
  .stat-row .chev { transition: transform .2s ease; }
  .stat-row[aria-expanded=true] .chev { transform: rotate(90deg); }
  .stat-lane { min-height: 42px; padding-left: calc(var(--pad) + 22px); }
  .stat-lane .lane-name { font-size: .9rem; }
  .stat-lane .sub { margin: 0; white-space: nowrap; }
  .lane-num { min-width: 44px; text-align: right; font-variant-numeric: tabular-nums; }
  :root[data-motion=off] .meter i, :root[data-motion=off] .stat-row .chev { transition: none; }
"""

STATS_SCRIPT = r"""window.NavisphereStats = (function () {
  "use strict";
  const VIEWS = [["boards", "Биржи"], ["routes", "Направления"]];
  const KEY = "navisphere-stats";

  return function create(tools) {
    const { h, ago } = tools;
    let view = "boards";
    try { view = localStorage.getItem(KEY) || view; } catch (e) {}
    if (!VIEWS.some(([id]) => id === view)) view = "boards";
    const open = new Set();
    let data = null;
    const node = h("div", { class: "card statcard", id: "stats" });

    const shown = (count) => count === null || count === undefined ? "—" : String(count);
    const money = (rpm) => rpm ? "$" + Number(rpm).toFixed(2) + "/mi" : "";
    const since = (at) => at ? ago(Math.max(0, Date.now() / 1000 - at)) : "";
    const meter = (count, most) => h("div", { class: "meter", "aria-hidden": "true" },
      h("i", { style: "width:" + Math.round(100 * (count || 0) / Math.max(1, most)) + "%" }));
    const most = (items) => Math.max(1, ...items.map((item) => item.loads || 0));
    const clock = (seconds) => seconds ? new Date(seconds * 1000).toLocaleTimeString("ru-RU",
      { hour: "2-digit", minute: "2-digit" }) : "—";

    function head() {
      return h("div", { class: "row stat-head" },
        h("div", { class: "grow", text: "Статистика" }),
        h("div", { class: "seg", role: "tablist" }, VIEWS.map(([id, label]) =>
          h("button", { type: "button", role: "tab", class: view === id ? "on" : "",
                        "aria-selected": view === id ? "true" : "false", text: label,
            onclick: () => {
              view = id;
              try { localStorage.setItem(KEY, id); } catch (e) {}
              draw();
            } }))));
    }

    function boardRows() {
      const top = most(data.boards);
      return data.boards.map((board) => {
        const opened = open.has(board.slug);
        const mood = board.down || board.failed ? "bad" : board.per_min ? "ok" : "wait";
        const reading = board.down ? "не ищет с " + clock(board.down.since) + " — " + board.down.reason
          : board.failed ? (board.reason || "не читается")
          : board.per_min ? board.per_min + " чтений в минуту" : "ждёт своего чтения";
        const troubled = board.lanes.filter((lane) => lane.down && !lane.paused).length;
        const today = "сегодня " + board.sent_today +
                      (board.last_sent ? " · последний " + since(board.last_sent) : "");
        const toggle = () => { if (opened) open.delete(board.slug); else open.add(board.slug); draw(); };
        const row = h("div", { class: "row stat-row", role: "button", tabindex: "0",
                               "aria-expanded": opened ? "true" : "false", onclick: toggle,
                               onkeydown: (event) => {
                                 if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); }
                               } },
          h("span", { class: "dot " + mood }),
          h("div", { class: "grow" },
            h("div", { class: "name" }, board.name,
              troubled ? h("span", { class: "pill bad", text: troubled + " не ищется" }) : null),
            h("div", { class: "sub" + (board.down ? " bad-text" : ""), text: reading + " · " + today }),
            meter(board.loads, top)),
          h("div", { class: "stat-num" }, h("b", { text: shown(board.loads) }),
            h("span", { text: "на борде" })),
          h("span", { class: "chev", text: "›" }));
        if (!opened) return [row];
        const lanes = board.lanes.length ? board.lanes.map((lane) =>
          h("div", { class: "row stat-lane" },
            h("div", { class: "grow" },
              h("div", { class: "lane-name" }, lane.name,
                lane.paused ? h("span", { class: "pill warn", text: "пауза" }) : null),
              lane.down && !lane.paused ? h("div", { class: "sub bad-text",
                text: (lane.down.types ? "не ищется " + lane.down.types.join(", ") : "не ищется") +
                      " с " + clock(lane.down.since) + " — " + lane.down.reason }) : null),
            money(lane.best_rpm) ? h("span", { class: "sub", text: "до " + money(lane.best_rpm) }) : null,
            h("b", { class: "lane-num",
                     text: lane.down && !lane.paused && !lane.down.types ? "—" : shown(lane.loads) })))
          : [h("div", { class: "row stat-lane" }, h("span", { class: "sub", text: "направлений нет" }))];
        return [row, ...lanes];
      }).flat();
    }

    function routeRows() {
      const routes = data.routes.slice().sort((a, b) =>
        (a.paused - b.paused) || ((b.loads ?? -1) - (a.loads ?? -1)) || a.name.localeCompare(b.name));
      const top = most(routes);
      return routes.map((route) => {
        const facts = ["сегодня " + route.sent_today,
                       money(route.best_rpm) ? "лучшая " + money(route.best_rpm) : "",
                       route.last_sent ? "последний " + since(route.last_sent) : ""].filter(Boolean);
        return h("div", { class: "row stat-row" },
          h("div", { class: "grow" },
            h("div", { class: "name" }, route.name,
              route.paused ? h("span", { class: "pill warn", text: "пауза" }) : null),
            (route.down || []).length ? h("div", { class: "sub bad-text",
              text: "не ищется на: " + route.down.join(", ") }) : null,
            h("div", { class: "sub", text: facts.join(" · ") }),
            h("div", { class: "stat-boards" }, route.boards.map((board) =>
              h("span", { class: "stat-chip" + ((route.down || []).includes(board.short) ? " bad"
                                                : board.loads ? " has" : ""),
                          text: board.short + " " + ((route.down || []).includes(board.short) ? "✕"
                                                     : shown(board.loads)) }))),
            meter(route.loads, top)),
          h("div", { class: "stat-num" }, h("b", { text: shown(route.loads) }),
            h("span", { text: "на бордах" })));
      });
    }

    function draw() {
      if (!data) {
        node.replaceChildren(head(), h("div", { class: "empty", text: "Считаю…" }));
        return;
      }
      const rows = view === "boards" ? boardRows() : routeRows();
      node.replaceChildren(head(), ...(rows.length ? rows
        : [h("div", { class: "empty", text: view === "boards" ? "Бирж пока нет" : "Направлений пока нет" })]));
    }

    function update(next) {
      if (next) data = next;
      draw();
    }

    return { node, update, sentToday: () => data ? data.sent_today : null };
  };
})();
"""

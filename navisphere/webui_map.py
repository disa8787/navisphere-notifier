"""Карта маршрутов в меню: вся Америка, уже заданные маршруты и новый — двумя нажатиями.

Два режима вкладки «Маршруты». «Мои маршруты»: маршруты нарисованы дугами со стрелкой,
нажатие на дугу открывает маршрут (`onPick`), выбранный подсвечивается — с кругами дедхеда
и залитыми штатами. «Новый маршрут»: каждый конец — город (нажали на карту, бот нашёл
ближайший город, вокруг него круг дедхеда) или штаты (нажимают на сами штаты, границы даёт
бот — `/api/states`). «Искать на биржах» ставит маршрут в очередь (`/api/route`).

Карта — Leaflet с cdnjs (с проверкой целостности файла) поверх плиток OpenStreetMap.
Грузится только когда открыли «Маршруты»; нет интернета — карты нет, а маршрут можно
вписать вручную. Город у точки и подсказки по имени даёт бот (`/api/places`): он спрашивает
справочник OpenStreetMap не чаще раза в секунду.
"""

import json

# Leaflet 1.9.4 — хэши сверены со скачанными файлами.
LEAFLET_JS = ("https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js",
              "sha512-puJW3E/qXDqYp9IfhAI54BJEaWIfloJ7JWs7OeD5i6ruC9JZL1gERT1wjtwXFlh7CjE7ZJ+/"
              "vcRZRkIYIb6p4g==")
LEAFLET_CSS = ("https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css",
               "sha512-h9FcoyWjHcOcmEVkxOfTLnmZFWIH0iZhZT1H2TbOq55xssQGEJHEaIm+PgoUaZbRvQTNTluNOEfb1"
               "ZRy6D3BOw==")

MAP_STYLE = r"""
  /* ---- карта маршрутов ---- */
  .mapcard { margin-bottom: 14px; }
  .map-wrap { position: relative; height: clamp(300px, 54vh, 580px); isolation: isolate; }
  .map-box { position: absolute; inset: 0; background: var(--solid); }
  .mapcard .leaflet-container { font: inherit; background: var(--solid); outline: 0; }
  .mapcard .leaflet-interactive:focus { outline: none; }
  :root:not([data-theme=light]) .map-tiles {
    filter: invert(1) hue-rotate(180deg) brightness(.92) contrast(.86) saturate(.5); }
  :root[data-theme=midnight] .map-tiles {
    filter: invert(1) hue-rotate(185deg) brightness(.85) contrast(.9) saturate(1.4); }
  :root[data-theme=forest] .map-tiles {
    filter: invert(1) hue-rotate(150deg) brightness(.85) contrast(.9) saturate(.9); }
  :root[data-theme=light] .map-tiles { filter: saturate(.7) contrast(.96); }
  .map-glass { background: var(--glass-strong); color: var(--text); border: 1px solid var(--edge);
               box-shadow: var(--shadow); -webkit-backdrop-filter: blur(var(--blur)) saturate(180%);
               backdrop-filter: blur(var(--blur)) saturate(180%); }
  .map-top { position: absolute; z-index: 1000; top: 10px; left: 10px; right: 10px; display: flex;
             gap: 8px; align-items: flex-start; pointer-events: none; }
  .map-top > * { pointer-events: auto; }
  .map-hint { border-radius: 999px; padding: 8px 14px; font-size: .86rem; font-weight: var(--strong);
              white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;
              display: flex; align-items: center; gap: 8px; }
  .map-hint i { width: 9px; height: 9px; border-radius: 50%; flex: none; background: var(--accent); }
  .map-hint.busy i { animation: map-pulse 1s ease-in-out infinite; }
  .map-find { position: relative; margin-left: auto; flex: 0 1 270px; min-width: 160px; }
  .map-search { width: 100%; box-sizing: border-box; border-radius: 999px; padding: 9px 14px 9px 36px;
                font: inherit; font-size: .9rem; outline: 2px solid transparent; }
  .map-search:focus { outline-color: var(--accent); }
  .map-search::placeholder { color: var(--faint); }
  .map-find > svg { position: absolute; z-index: 1; left: 12px; top: 50%; width: 17px; height: 17px;
                  transform: translateY(-50%); color: var(--muted); pointer-events: none; }
  .map-suggest { position: absolute; z-index: 1; top: calc(100% + 6px); left: 0; right: 0;
                 border-radius: 16px; overflow: hidden; }
  .map-option { display: flex; justify-content: space-between; gap: 10px; width: 100%; border: 0;
                background: none; color: var(--text); padding: 11px 14px; font: inherit;
                text-align: left; cursor: pointer; }
  .map-option + .map-option { border-top: 1px solid var(--sep); }
  .map-option:hover, .map-option:focus-visible { background: var(--fill); outline: none; }
  .map-option span { color: var(--muted); }
  .map-none { padding: 11px 14px; color: var(--muted); }
  .map-fit { position: absolute; z-index: 1000; left: 10px; bottom: 10px; width: 38px; height: 38px;
             border-radius: 12px; display: grid; place-items: center; cursor: pointer; padding: 0; }
  .map-fit svg { width: 18px; height: 18px; }
  .map-status { position: absolute; inset: 0; z-index: 900; display: grid; place-items: center;
                text-align: center; padding: 24px; color: var(--muted); }
  .map-status.bad { color: var(--bad); }
  @media (max-width: 560px) {
    .map-top { flex-direction: column; align-items: stretch; }
    .map-find { margin-left: 0; flex: none; min-width: 0; }
    .map-hint { align-self: flex-start; max-width: 100%; }
  }
  .mapcard .leaflet-control-zoom { border: 1px solid var(--edge); border-radius: 12px; overflow: hidden;
                                    box-shadow: var(--shadow); }
  .mapcard .leaflet-control-zoom a { background: var(--glass-strong); color: var(--text);
    border-color: var(--sep); width: 38px; height: 38px; line-height: 38px; font-size: 20px;
    -webkit-backdrop-filter: blur(var(--blur)); backdrop-filter: blur(var(--blur)); }
  .mapcard .leaflet-control-zoom a:hover { background: var(--solid); }
  .mapcard .leaflet-control-attribution { background: var(--glass); color: var(--muted);
    font-size: 10px; border-radius: 8px 0 0 0; }
  .mapcard .leaflet-control-attribution a { color: var(--muted); }
  .leaflet-tooltip.map-tip { background: var(--glass-strong); color: var(--text); border: 1px solid var(--edge);
    border-radius: 10px; box-shadow: var(--shadow); font: inherit; font-size: .82rem;
    font-weight: var(--strong); padding: 5px 9px; -webkit-backdrop-filter: blur(var(--blur));
    backdrop-filter: blur(var(--blur)); }
  .leaflet-tooltip.map-tip::before { display: none; }
  .map-pin { width: 30px; height: 30px; box-sizing: border-box; border-radius: 50%; display: grid;
             place-items: center; color: #fff; font-weight: 700; font-size: 13px; border: 3px solid #fff;
             box-shadow: 0 3px 10px rgba(0, 0, 0, .4); cursor: grab; }
  .map-pin.origin, .map-dot.origin { background: #30d158; }
  .map-pin.destination, .map-dot.destination { background: #ff375f; }
  .map-pin.temp { opacity: .75; animation: map-pulse 1s ease-in-out infinite; }
  .map-arrow svg { width: 16px; height: 16px; display: block;
                   filter: drop-shadow(0 1px 2px rgba(0, 0, 0, .45)); }
  @keyframes map-pulse { 50% { transform: scale(.82); opacity: .55; } }
  :root[data-motion=off] .map-pin.temp, :root[data-motion=off] .map-hint.busy i { animation: none; }
  .map-panel { padding: 4px 0; }
  .map-dot { width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center;
             color: #fff; font-weight: 700; font-size: .8rem; flex: none; }
  .map-swatch { width: 14px; height: 14px; border-radius: 50%; flex: none;
                box-shadow: 0 0 0 3px var(--fill); }
  .map-end.picking .name { color: var(--accent); }
  .map-radius { min-height: 44px; }
  .map-radius .sub { margin: 0; min-width: 62px; }
  .map-mi { min-width: 62px; text-align: right; font-variant-numeric: tabular-nums;
            font-weight: var(--strong); }
  .map-range { flex: 1; min-width: 0; height: 28px; margin: 0; background: transparent;
               -webkit-appearance: none; appearance: none; cursor: pointer; --p: 30%; }
  .map-range::-webkit-slider-runnable-track { height: 4px; border-radius: 4px;
    background: linear-gradient(to right, var(--accent) var(--p), var(--fill) var(--p)); }
  .map-range::-moz-range-track { height: 4px; border-radius: 4px; background: var(--fill); }
  .map-range::-moz-range-progress { height: 4px; border-radius: 4px; background: var(--accent); }
  .map-range::-webkit-slider-thumb { -webkit-appearance: none; width: 26px; height: 26px; margin-top: -11px;
    border-radius: 50%; background: #fff; border: 0; box-shadow: 0 2px 8px rgba(0, 0, 0, .3); }
  .map-range::-moz-range-thumb { width: 26px; height: 26px; border-radius: 50%; background: #fff; border: 0;
    box-shadow: 0 2px 8px rgba(0, 0, 0, .3); }
  .map-range:focus-visible { outline: 2px solid var(--accent); outline-offset: 4px; border-radius: 8px; }
  .map-sum { padding: 2px var(--pad) 10px; color: var(--muted); font-size: .86rem; }
  .btn.small { padding: 6px 13px; font-size: .86rem; }
  .map-panel .seg { flex: none; }
  .map-panel .map-end .grow { min-width: 0; }
  .map-panel .map-end .name { overflow: hidden; text-overflow: ellipsis; }
  .map-states { padding-top: 0; }
"""

MAP_SCRIPT = r"""window.NavisphereMap = (function () {
  "use strict";
  const LEAFLET = __LEAFLET__;
  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const MILE = 1609.344;
  const USA = [[24.3, -124.9], [49.4, -66.9]];
  const AREA = [[5, -170], [72, -45]];
  const START_RADIUS = 150;
  const ENDS = ["origin", "destination"];
  const END = { origin: { label: "Откуда", letter: "A", color: "#30d158" },
                destination: { label: "Куда", letter: "B", color: "#ff375f" } };
  const COLORS = ["#0a84ff", "#ff9f0a", "#bf5af2", "#40c8e0", "#ffd60a", "#5e5ce6", "#63e6e2",
                  "#ff6482", "#64d2ff", "#ac8e68"];
  const PAUSED = "#8e8e93";
  const TRAILERS = [["van", "Dry Van"], ["reefer", "Reefer"], ["flatbed", "Flatbed"],
                    ["power_only", "Power Only"]];
  const ICON = {
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  };

  let loading = null;
  // Leaflet грузится один раз и только когда понадобилась карта.
  function leaflet() {
    if (window.L) return Promise.resolve(window.L);
    if (loading) return loading;
    loading = new Promise((resolve, reject) => {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = LEAFLET.css[0]; css.integrity = LEAFLET.css[1];
      css.crossOrigin = "anonymous"; css.referrerPolicy = "no-referrer";
      document.head.append(css);
      const js = document.createElement("script");
      js.src = LEAFLET.js[0]; js.integrity = LEAFLET.js[1];
      js.crossOrigin = "anonymous"; js.referrerPolicy = "no-referrer";
      js.onload = () => window.L ? resolve(window.L) : reject(new Error("библиотека карты не ответила"));
      js.onerror = () => { loading = null; js.remove(); reject(new Error("нет связи с интернетом")); };
      document.head.append(js);
    });
    return loading;
  }

  // Границы штатов (GeoJSON) даёт бот — один раз на страницу.
  let shapes = null, shapesLoading = null;
  function loadShapes(ask) {
    if (shapes) return Promise.resolve(shapes);
    if (!shapesLoading) {
      shapesLoading = ask("/api/states")
        .then((answer) => { shapes = answer.shapes; return shapes; })
        .catch((error) => { shapesLoading = null; throw error; });
    }
    return shapesLoading;
  }
  const featureOf = (code) => shapes && shapes.features.find((feature) => feature.id === code);
  // Рамка штатов [[юг, запад], [север, восток]] — по их границам.
  function boundsOf(codes) {
    let south = 90, west = 180, north = -90, east = -180;
    const walk = (coords) => {
      if (typeof coords[0] === "number") {
        west = Math.min(west, coords[0]); east = Math.max(east, coords[0]);
        south = Math.min(south, coords[1]); north = Math.max(north, coords[1]);
      } else coords.forEach(walk);
    };
    (codes || []).forEach((code) => { const feature = featureOf(code); if (feature) walk(feature.geometry.coordinates); });
    return south > north ? null : [[south, west], [north, east]];
  }
  function centerOf(codes) {
    const box = boundsOf(codes);
    return box ? [(box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2] : null;
  }

  const point = (place) => [place.lat, place.lng];
  const round = (value) => Math.round(value * 1e5) / 1e5;
  // Расстояние по прямой в милях.
  function distance(a, b) {
    const rad = Math.PI / 180;
    const dLat = (b[0] - a[0]) * rad, dLng = (b[1] - a[1]) * rad;
    const s = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dLng / 2) ** 2;
    return 3958.8 * 2 * Math.asin(Math.sqrt(s));
  }
  const colorOf = (route) => route.paused ? PAUSED
    : COLORS[[...route.name].reduce((sum, ch) => (sum * 31 + ch.charCodeAt(0)) >>> 0, 7) % COLORS.length];
  const accent = () => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#0a84ff";
  const statesOf = (route, end) => (route.states && route.states[end]) || null;

  // Дуга от A к B в проекции карты: туда и обратно изгибаются в разные стороны.
  function arc(L, a, b, bend) {
    const crs = L.CRS.EPSG3857;
    const p = crs.latLngToPoint(L.latLng(a), 4), q = crs.latLngToPoint(L.latLng(b), 4);
    const c = L.point((p.x + q.x) / 2 - (q.y - p.y) * bend, (p.y + q.y) / 2 + (q.x - p.x) * bend);
    const at = (t) => L.point((1 - t) ** 2 * p.x + 2 * (1 - t) * t * c.x + t * t * q.x,
                              (1 - t) ** 2 * p.y + 2 * (1 - t) * t * c.y + t * t * q.y);
    const line = [];
    for (let i = 0; i <= 48; i += 1) line.push(crs.pointToLatLng(at(i / 48), 4));
    const t = 0.55;
    const dx = 2 * (1 - t) * (c.x - p.x) + 2 * t * (q.x - c.x);
    const dy = 2 * (1 - t) * (c.y - p.y) + 2 * t * (q.y - c.y);
    return { line, middle: crs.pointToLatLng(at(t), 4), angle: Math.atan2(dy, dx) * 180 / Math.PI };
  }

  function create(tools) {
    const { h, svg, ask, toast, haptic, reload, onPick } = tools;
    const tg = window.Telegram && window.Telegram.WebApp;
    let L = null, map = null, layers = null, started = false, fitted = false, refreshTimer = 0;
    let data = { routes: [], boards: [], waiting: [] };
    // «list» — свои маршруты (нажатие на дугу открывает маршрут), «new» — новый маршрут.
    let mode = "list";
    let selected = "";
    // Радиус выбранного маршрута, пока двигают ползунок (сохраняется, когда отпустят).
    let preview = {};
    let lines = {};
    const draft = { origin: null, destination: null, pick: "origin", busy: false, boards: null,
                    radius: { origin: START_RADIUS, destination: START_RADIUS },
                    // Конец — город с кругом или несколько штатов целиком.
                    kind: { origin: "city", destination: "city" },
                    states: { origin: [], destination: [] },
                    // Тип трейлера и вес нового маршрута (equipment.py); вес пустой — общий.
                    trailers: new Set(["van"]), weight: "" };
    const circles = {};
    let ghosts = [];

    const box = h("div", { class: "map-box", role: "application", "aria-label": "Карта маршрутов" });
    const hint = h("div", { class: "map-hint map-glass", role: "status" });
    const search = h("input", { class: "map-search map-glass", type: "search", placeholder: "Найти город",
                                autocomplete: "off", spellcheck: false, "aria-label": "Найти город" });
    const suggest = h("div", { class: "map-suggest map-glass", hidden: true });
    const find = h("div", { class: "map-find", hidden: true }, svg(ICON.search), search, suggest);
    const status = h("div", { class: "map-status", text: "Загружаю карту…" });
    const fit = h("button", { type: "button", class: "map-fit map-glass", title: "Вся страна",
                              "aria-label": "Показать всю страну", onclick: () => fitAll() }, svg(ICON.fit));
    const panel = h("div", { class: "card map-panel" });
    const node = h("div", { class: "card mapcard" },
      h("div", { class: "map-wrap" }, box, h("div", { class: "map-top" }, hint, find), fit, status));

    // Telegram сворачивает мини-приложение вертикальным жестом — пока палец на карте, не даём.
    if (tg && tg.platform && tg.platform !== "unknown") {
      box.addEventListener("touchstart", () => { try { tg.disableVerticalSwipes(); } catch (e) {} }, { passive: true });
      box.addEventListener("touchend", () => { try { tg.enableVerticalSwipes(); } catch (e) {} });
    }

    function start() {
      status.textContent = "Загружаю карту…";
      status.classList.remove("bad");
      leaflet().then((lib) => {
        L = lib;
        map = L.map(box, { zoomControl: false, minZoom: 3, maxZoom: 13, maxBounds: AREA,
                           maxBoundsViscosity: 0.8, zoomSnap: 0.25, worldCopyJump: false });
        L.control.zoom({ position: "bottomright", zoomInTitle: "Ближе", zoomOutTitle: "Дальше" }).addTo(map);
        map.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener">Leaflet</a>');
        L.tileLayer(TILES, { maxZoom: 19, className: "map-tiles",
          attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>' })
          .addTo(map);
        // Штаты — под дугами маршрутов, чтобы дуги оставались нажимаемыми.
        map.createPane("states").style.zIndex = 350;
        layers = { states: L.layerGroup().addTo(map), routes: L.layerGroup().addTo(map),
                   picked: L.layerGroup().addTo(map), draft: L.layerGroup().addTo(map) };
        map.on("click", (event) => {
          if (mode === "new" && draft.pick && draft.kind[draft.pick] === "city") choose(event.latlng, draft.pick);
        });
        status.hidden = true;
        new ResizeObserver(() => {
          if (!box.clientWidth) return;
          map.invalidateSize();
          if (!fitted) { fitted = true; fitAll(true); }
        }).observe(box);
        redraw();
        loadShapes(ask).then(redraw).catch(() => {});
      }).catch((error) => {
        status.textContent = "Карта не загрузилась: " + error.message + ". Маршрут можно вписать вручную.";
        status.classList.add("bad");
        started = false;
      });
    }

    function redraw() { drawStates(); drawRoutes(); drawPicked(); drawDraft(); drawHint(); }

    // Где на карте конец маршрута: точка из поиска бирж или середина его штатов.
    function anchor(route, end) {
      const states = statesOf(route, end);
      return (states && centerOf(states)) || (route.points && route.points[end]) || null;
    }
    function endsOf(route) {
      const a = anchor(route, "origin"), b = anchor(route, "destination");
      return a && b ? { origin: a, destination: b } : null;
    }

    function fitAll(instant) {
      if (!map) return;
      const bounds = L.latLngBounds(USA);
      (data.routes || []).forEach((route) => {
        const ends = endsOf(route);
        if (ends) { bounds.extend(ends.origin); bounds.extend(ends.destination); }
      });
      map.fitBounds(bounds, { padding: [20, 20], animate: !instant });
    }

    // ------------------------------------------------------- уже заданные маршруты
    function drawRoutes() {
      if (!map) return;
      layers.routes.clearLayers();
      lines = {};
      const quiet = mode === "new";
      (data.routes || []).forEach((route) => {
        const ends = endsOf(route);
        if (!ends) return;
        const color = colorOf(route);
        const path = arc(L, ends.origin, ends.destination, 0.14);
        const line = L.polyline(path.line, { color, weight: 3.5, opacity: 0.95, lineCap: "round",
                                             dashArray: route.paused ? "6 9" : null, interactive: false });
        const parts = [line];
        if (!quiet) {
          // Широкая невидимая полоса — чтобы по дуге легко попасть пальцем.
          const touch = L.polyline(path.line, { color, opacity: 0, weight: 22, bubblingMouseEvents: false });
          touch.on("click", () => { haptic("tap"); if (onPick) onPick(route.name); });
          // Подсказка Leaflet — HTML, поэтому имя только узлом с текстом.
          touch.bindTooltip(h("span", { text: route.name + (route.paused ? " · пауза" : "") }),
                            { sticky: true, className: "map-tip" });
          parts.push(touch);
        }
        const dots = [ends.origin, ends.destination].map((at, index) =>
          L.circleMarker(at, { radius: index ? 5.5 : 4.5, color: "#fff", weight: 2, fillColor: color,
                               fillOpacity: 1, interactive: false }));
        const arrow = L.marker(path.middle, { interactive: false, keyboard: false,
          icon: L.divIcon({ className: "map-arrow", iconSize: [16, 16], iconAnchor: [8, 8],
            html: '<svg viewBox="0 0 16 16" style="transform:rotate(' + path.angle.toFixed(1) + 'deg);color:' +
                  color + '"><path d="M3 2.5 14 8 3 13.5 5.5 8z" fill="currentColor" stroke="#fff" ' +
                  'stroke-width="1.3" stroke-linejoin="round"/></svg>' }) });
        L.layerGroup([...parts, arrow, ...dots]).addTo(layers.routes);
        lines[route.name] = { line, arrow, dots };
      });
      highlight();
    }

    function highlight() {
      const quiet = mode === "new";
      Object.entries(lines).forEach(([name, item]) => {
        const on = !quiet && (!selected || name === selected);
        item.line.setStyle({ opacity: on ? 0.95 : 0.16, weight: name === selected ? 5.5 : 3.5 });
        item.arrow.setOpacity(on ? 1 : 0.15);
        item.dots.forEach((dot) => dot.setStyle({ opacity: on ? 1 : 0.2, fillOpacity: on ? 1 : 0.2 }));
        if (name === selected) item.line.bringToFront();
      });
    }

    const routeOf = (name) => (data.routes || []).find((route) => route.name === name);

    // Выбранный маршрут: круги дедхеда городских концов и залитые штаты.
    function drawPicked() {
      if (!map) return;
      layers.picked.clearLayers();
      const route = mode === "list" && routeOf(selected);
      if (!route) return;
      const color = colorOf(route);
      ENDS.forEach((end) => {
        const states = statesOf(route, end);
        if (states) {
          if (!shapes) return;
          L.geoJSON({ type: "FeatureCollection", features: states.map(featureOf).filter(Boolean) },
            { pane: "states", interactive: false,
              style: () => ({ color, weight: 1.5, opacity: 0.9, fillColor: color, fillOpacity: 0.22 }) })
            .addTo(layers.picked);
          return;
        }
        const miles = preview[end] || route[end];
        if (!miles || !route.points) return;
        L.circle(route.points[end], { radius: miles * MILE, color, weight: 1.5,
                                      dashArray: "5 7", fillOpacity: 0.1, interactive: false })
          .addTo(layers.picked);
      });
    }

    function select(name, fly) {
      selected = routeOf(name) ? name : "";
      preview = {};
      highlight(); drawPicked(); drawHint();
      const route = routeOf(selected);
      const ends = route && endsOf(route);
      if (fly && map && ends) {
        const bounds = L.latLngBounds([ends.origin, ends.destination]);
        ENDS.forEach((end) => {
          const box = statesOf(route, end) && boundsOf(statesOf(route, end));
          if (box) bounds.extend(box);
        });
        map.flyToBounds(bounds.pad(0.25), { duration: 0.6 });
      }
    }

    // ------------------------------------------------------------ новый маршрут
    const endReady = (end) => draft.kind[end] === "states" ? draft.states[end].length > 0 : !!draft[end];
    const nextPick = () => ENDS.find((end) => !endReady(end)) || null;
    const draftAnchor = (end) => draft.kind[end] === "states"
      ? (draft.states[end].length ? centerOf(draft.states[end]) : null)
      : (draft[end] ? point(draft[end]) : null);
    const labelOf = (end) => draft.kind[end] === "states" ? draft.states[end].join(", ")
      : (draft[end] ? draft[end].title : "");
    const pickingStates = () => mode === "new" && draft.pick && draft.kind[draft.pick] === "states"
      ? draft.pick : "";

    function refreshDraft() { drawStates(); drawDraft(); drawPanel(); drawHint(); }

    async function choose(latlng, end) {
      if (draft.busy) return;
      draft.busy = true;
      drawHint();
      const temp = L.marker(latlng, { icon: pin(end, true), interactive: false }).addTo(layers.draft);
      try {
        const answer = await ask("/api/places", { lat: round(latlng.lat), lng: round(latlng.lng) });
        place(end, answer.place);
        haptic("tap");
      } catch (error) {
        toast(error.message, true);
        drawDraft();
      } finally {
        draft.busy = false;
        temp.remove();
        drawHint();
      }
    }

    function place(end, found) {
      draft[end] = found;
      draft.kind[end] = "city";
      draft.pick = nextPick();
      refreshDraft();
      if (!map) return;
      const a = draftAnchor("origin"), b = draftAnchor("destination");
      if (a && b) map.flyToBounds(L.latLngBounds([a, b]).pad(0.45), { duration: 0.6 });
      else if (!map.getBounds().pad(-0.1).contains(point(found))) {
        map.flyTo(point(found), Math.max(map.getZoom(), 5), { duration: 0.6 });
      }
    }

    // Штат нажали на карте: он у этого конца появляется или пропадает. У двух концов
    // одного штата быть не может.
    function toggleState(end, code) {
      const other = end === "origin" ? "destination" : "origin";
      draft.states[other] = draft.states[other].filter((item) => item !== code);
      const list = draft.states[end];
      draft.states[end] = list.includes(code) ? list.filter((item) => item !== code) : [...list, code];
      haptic("tap");
      refreshDraft();
    }

    // Слой штатов: при выборе — все границы, нажимаемые; иначе — только выбранные штаты.
    function drawStates() {
      if (!map) return;
      layers.states.clearLayers();
      if (!shapes || mode !== "new") return;
      const owner = {};
      ENDS.forEach((end) => {
        if (draft.kind[end] === "states") draft.states[end].forEach((code) => { owner[code] = end; });
      });
      const picking = pickingStates();
      const features = picking ? shapes.features : shapes.features.filter((feature) => owner[feature.id]);
      if (!features.length) return;
      const look = (code, hover) => owner[code]
        ? { color: END[owner[code]].color, weight: 1.5, opacity: 0.95, fillColor: END[owner[code]].color,
            fillOpacity: hover ? 0.45 : 0.3 }
        : { color: accent(), weight: 1, opacity: 0.6, fillColor: accent(), fillOpacity: hover ? 0.16 : 0.03 };
      L.geoJSON({ type: "FeatureCollection", features }, {
        pane: "states", interactive: !!picking,
        style: (feature) => look(feature.id, false),
        onEachFeature: (feature, layer) => {
          if (!picking) return;
          layer.bindTooltip(h("span", { text: feature.properties.name + " · " + feature.id }),
                            { sticky: true, className: "map-tip" });
          layer.on("mouseover", () => layer.setStyle(look(feature.id, true)));
          layer.on("mouseout", () => layer.setStyle(look(feature.id, false)));
          layer.on("click", (event) => { L.DomEvent.stopPropagation(event); toggleState(picking, feature.id); });
        },
      }).addTo(layers.states);
    }

    function pin(end, temp) {
      const div = document.createElement("div");
      div.className = "map-pin " + end + (temp ? " temp" : "");
      div.textContent = END[end].letter;
      return L.divIcon({ className: "", html: div, iconSize: [30, 30], iconAnchor: [15, 15] });
    }

    function drawDraft() {
      if (!map) return;
      layers.draft.clearLayers();
      ghosts.forEach((ghost) => {
        L.polyline(arc(L, ghost.a, ghost.b, 0.14).line, { color: accent(), weight: 3, opacity: 0.6,
          dashArray: "1 8", lineCap: "round", interactive: false }).addTo(layers.draft);
      });
      if (mode !== "new") return;
      ENDS.forEach((end) => {
        delete circles[end];
        if (draft.kind[end] === "states") {
          const at = draftAnchor(end);
          if (at) L.marker(at, { icon: pin(end), interactive: false, keyboard: false }).addTo(layers.draft);
          return;
        }
        const found = draft[end];
        if (!found) return;
        circles[end] = L.circle(point(found), { radius: draft.radius[end] * MILE, color: END[end].color,
          weight: 1.5, opacity: 0.9, fillColor: END[end].color, fillOpacity: 0.13, interactive: false })
          .addTo(layers.draft);
        const marker = L.marker(point(found), { icon: pin(end), draggable: true, title: found.title,
                                                autoPan: true }).addTo(layers.draft);
        marker.bindTooltip(h("span", { text: found.title }),
                           { direction: "top", offset: [0, -16], className: "map-tip" });
        marker.on("dragend", () => choose(marker.getLatLng(), end));
      });
      const a = draftAnchor("origin"), b = draftAnchor("destination");
      if (a && b) {
        L.polyline(arc(L, a, b, 0.14).line,
          { color: accent(), weight: 3.5, dashArray: "2 9", lineCap: "round", interactive: false })
          .addTo(layers.draft);
      }
    }

    function drawHint() {
      const end = draft.pick;
      const text = mode === "list"
        ? (selected ? selected : "Нажмите на дугу — откроется маршрут")
        : draft.busy ? "Ищу город…"
        : !end ? "Проверьте и нажмите «Искать на биржах»"
        : draft.kind[end] === "states"
          ? END[end].label + ": нажимайте на штаты" + (draft.states[end].length
            ? " · выбрано " + draft.states[end].length : "")
        : end === "origin" ? (draft.destination ? "Нажмите на карту — новая точка «откуда»"
                                                : "Нажмите на карту — откуда искать")
        : "Теперь — куда";
      hint.className = "map-hint map-glass" + (draft.busy ? " busy" : "");
      hint.replaceChildren(h("i"), h("span", { text }));
    }

    // Ползунок радиуса: залитая часть дорожки — как в iOS.
    function slider(value, label, onInput, onChange) {
      const paint = (input) => input.style.setProperty("--p", ((Number(input.value) - 25) / 475 * 100) + "%");
      const input = h("input", { type: "range", class: "map-range", min: 25, max: 500, step: 5,
                                 value: value || START_RADIUS, "aria-label": label,
        oninput: (event) => { paint(event.target); onInput(Number(event.target.value)); },
        onchange: (event) => onChange && onChange(Number(event.target.value)) });
      paint(input);
      return input;
    }

    function radiusRow(end, value, onInput, onChange) {
      const shown = h("span", { class: "map-mi", text: value ? value + " mi" : "—" });
      return h("div", { class: "row map-radius" },
        h("span", { class: "sub", text: "Дедхед" }),
        slider(value, "Дедхед, " + END[end].label.toLowerCase() + ", мили",
               (miles) => { shown.textContent = miles + " mi"; onInput && onInput(miles); }, onChange),
        shown);
    }

    function kindSwitch(end) {
      return h("div", { class: "seg", role: "group", "aria-label": END[end].label + ": город или штаты" },
        [["city", "Город"], ["states", "Штаты"]].map(([kind, label]) =>
          h("button", { type: "button", class: draft.kind[end] === kind ? "on" : "", text: label,
                        "aria-pressed": draft.kind[end] === kind ? "true" : "false",
            onclick: (event) => {
              event.stopPropagation();
              haptic("tap");
              draft.kind[end] = kind;
              draft.pick = kind === "states" || !draft[end] ? end : nextPick();
              refreshDraft();
            } })));
    }

    function endRows(end) {
      const picking = draft.pick === end;
      const byStates = draft.kind[end] === "states";
      const chosen = draft.states[end];
      const name = byStates
        ? (chosen.length ? chosen.join(", ") : picking ? "нажимайте на штаты на карте" : "штаты не выбраны")
        : (draft[end] ? draft[end].title : picking ? "нажмите на карту или найдите город" : "—");
      const head = h("div", { class: "row map-end link" + (picking ? " picking" : ""), role: "button",
                              tabindex: 0, title: byStates ? "Выбрать штаты на карте" : "Выбрать город",
        onclick: () => {
          draft.pick = end; refreshDraft();
          // На телефоне клавиатура закрыла бы карту — там просто жмут на карту.
          if (!byStates && !matchMedia("(pointer: coarse)").matches) search.focus();
        } },
        h("span", { class: "map-dot " + end, text: END[end].letter }),
        h("div", { class: "grow" }, h("div", { class: "sub", text: END[end].label }),
          h("div", { class: "name", text: name })),
        kindSwitch(end));
      if (!byStates) {
        return [head, radiusRow(end, draft.radius[end], (miles) => {
          draft.radius[end] = miles;
          if (circles[end]) circles[end].setRadius(miles * MILE);
        })];
      }
      return [head, h("div", { class: "chips map-states" },
        chosen.map((code) => h("button", { type: "button", class: "chip on", text: code + " ✕",
                                           title: "Убрать " + code, onclick: () => toggleState(end, code) })),
        picking && chosen.length ? h("button", { type: "button", class: "chip", text: "Готово",
          onclick: () => { draft.pick = nextPick(); refreshDraft(); } }) : null,
        !picking ? h("button", { type: "button", class: "chip", text: chosen.length ? "Изменить" : "Выбрать на карте",
          onclick: () => { draft.pick = end; refreshDraft(); } }) : null)];
    }

    function drawPanel() {
      const boards = data.boards || [];
      if (!draft.boards) draft.boards = new Set(boards.map((board) => board.slug));
      const ready = ENDS.every(endReady);
      const chosen = boards.filter((board) => draft.boards.has(board.slug));
      const a = draftAnchor("origin"), b = draftAnchor("destination");
      const byStates = ENDS.some((end) => draft.kind[end] === "states");
      const go = h("button", { type: "button", class: "btn primary", text: "Искать на биржах",
                               disabled: !ready || !chosen.length, onclick: () => submit(go) });
      panel.replaceChildren(...[
        ...endRows("origin"),
        ...endRows("destination"),
        a && b ? h("div", { class: "map-sum", text: "≈ " + Math.round(distance(a, b)) + " mi по прямой" +
                                                     (byStates ? " (до середины штатов)" : "") }) : null,
        byStates ? h("p", { class: "hint", style: "margin:0 var(--pad) 8px",
          text: "Echo и Emerge ищут по штатам сами; CH и Uber — кругом вокруг штатов, а грузы из других штатов бот отсеет." }) : null,
        h("div", { class: "title", text: "Трейлер и вес" }),
        h("div", { class: "chips" }, TRAILERS.map(([kind, label]) => {
          const on = draft.trailers.has(kind);
          return h("button", { type: "button", class: "chip" + (on ? " on" : ""), text: label,
                               "aria-pressed": on ? "true" : "false",
            onclick: () => {
              if (on && draft.trailers.size === 1) { toast("Нужен хотя бы один тип трейлера", true); return; }
              if (on) draft.trailers.delete(kind); else draft.trailers.add(kind);
              drawPanel();
            } });
        })),
        h("div", { class: "row" },
          h("div", { class: "grow" }, h("div", { class: "sub", text: "Вес до, lb" }),
            h("div", { class: "sub", text: "пусто — общий из правил; можно и в кг: «20000 kg»" })),
          h("input", { class: "in short", inputmode: "numeric", "aria-label": "Вес до, lb",
                       value: draft.weight, placeholder: "общий",
                       oninput: (event) => { draft.weight = event.target.value; } })),
        h("div", { class: "title", text: "Биржи" }),
        h("div", { class: "chips" }, boards.map((board) => {
          const on = draft.boards.has(board.slug);
          return h("button", { type: "button", class: "chip" + (on ? " on" : ""), text: board.short,
                               "aria-pressed": on ? "true" : "false", title: board.name,
            onclick: () => { if (on) draft.boards.delete(board.slug); else draft.boards.add(board.slug); drawPanel(); } });
        })),
        h("div", { class: "actions" }, go,
          h("button", { type: "button", class: "btn", text: "⇄ Обратно",
                        disabled: !ENDS.some(endReady), onclick: swap }),
          h("button", { type: "button", class: "btn", text: "Сбросить",
                        disabled: !ENDS.some(endReady), onclick: reset })),
      ].filter(Boolean));
    }

    function swap() {
      [draft.origin, draft.destination] = [draft.destination, draft.origin];
      draft.radius = { origin: draft.radius.destination, destination: draft.radius.origin };
      draft.kind = { origin: draft.kind.destination, destination: draft.kind.origin };
      draft.states = { origin: draft.states.destination, destination: draft.states.origin };
      draft.pick = nextPick();
      refreshDraft();
    }

    function reset() {
      draft.origin = null; draft.destination = null; draft.pick = "origin";
      draft.radius = { origin: START_RADIUS, destination: START_RADIUS };
      draft.kind = { origin: "city", destination: "city" };
      draft.states = { origin: [], destination: [] };
      refreshDraft();
    }

    async function submit(button) {
      const boards = data.boards || [];
      const only = [...draft.boards];
      const body = {
        origin: labelOf("origin"), destination: labelOf("destination"),
        radius: { ...draft.radius },
        trailers: TRAILERS.map(([kind]) => kind).filter((kind) => draft.trailers.has(kind)),
        max_weight: draft.weight.trim() || 0,
      };
      const at = {}, states = {};
      ENDS.forEach((end) => {
        if (draft.kind[end] === "states") states[end] = [...draft.states[end]];
        else at[end] = point(draft[end]);
      });
      if (Object.keys(at).length) body.at = at;
      if (Object.keys(states).length) body.states = states;
      if (only.length < boards.length) body.only = only;
      const ghost = { title: body.origin + " → " + body.destination, a: draftAnchor("origin"),
                      b: draftAnchor("destination"), since: Date.now() };
      button.disabled = true;
      try {
        await ask("/api/route", body);
        ghosts.push(ghost);
        toast("Принял — маршрут встанет на биржи в течение минуты");
        reset();
        await reload();
      } catch (error) {
        toast(error.message, true);
        button.disabled = false;
      }
    }

    // ---------------------------------------------------------------- поиск
    let searchTimer = 0, searchTurn = 0;
    search.addEventListener("input", () => {
      clearTimeout(searchTimer);
      const text = search.value.trim();
      if (text.length < 2) { suggest.hidden = true; return; }
      searchTimer = setTimeout(() => lookUp(text), 450);
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { suggest.hidden = true; search.blur(); }
      if (event.key === "Enter") {
        event.preventDefault();
        const first = suggest.querySelector(".map-option");
        if (first && !suggest.hidden) first.click();
        else if (search.value.trim().length >= 2) lookUp(search.value.trim());
      }
    });
    search.addEventListener("blur", () => setTimeout(() => { suggest.hidden = true; }, 200));
    async function lookUp(text) {
      const turn = ++searchTurn;
      try {
        const answer = await ask("/api/places", { q: text });
        if (turn !== searchTurn) return;
        const found = answer.places || [];
        suggest.replaceChildren(...(found.length ? found.map((item) =>
          h("button", { type: "button", class: "map-option",
                        onmousedown: (event) => event.preventDefault(),
                        onclick: () => {
                          search.value = ""; suggest.hidden = true;
                          place(draft.pick || (draft.origin ? "destination" : "origin"), item);
                        } },
            h("b", { text: item.city }), h("span", { text: item.state })))
          : [h("div", { class: "map-none", text: "Такого города не нашёл" })]));
        suggest.hidden = false;
      } catch (error) {
        if (turn === searchTurn) toast(error.message, true);
      }
    }

    // ---------------------------------------------------------------- снаружи
    function update(next) {
      data = next || data;
      const slugs = new Set((data.boards || []).map((board) => board.slug));
      if (draft.boards) draft.boards = new Set([...draft.boards].filter((slug) => slugs.has(slug)));
      if (draft.boards && !draft.boards.size) draft.boards = null;
      const waiting = data.waiting || [];
      ghosts = ghosts.filter((ghost) => waiting.includes(ghost.title) && Date.now() - ghost.since < 600000);
      if (selected && !routeOf(selected)) selected = "";
      preview = {};
      if (!started) { started = true; requestAnimationFrame(start); }
      else redraw();
      drawPanel();
      // Пока маршрут ставится, карта сама проверяет, встал ли он.
      clearTimeout(refreshTimer);
      if (ghosts.length) refreshTimer = setTimeout(() => { if (node.isConnected) reload(); }, 8000);
    }

    // Режим вкладки: свои маршруты или новый.
    function setMode(next) {
      mode = next === "new" ? "new" : "list";
      find.hidden = mode !== "new";
      if (mode === "new") { selected = ""; if (!draft.pick) draft.pick = nextPick(); }
      redraw();
      drawPanel();
    }

    return {
      node, panel, update, setMode,
      // Открыли маршрут в списке — он выделяется на карте.
      focus: (name) => select(name, true),
      // Ползунок радиуса в карточке маршрута двигают — круг на карте меняется сразу.
      preview: (ends) => { preview = { ...ends }; drawPicked(); },
      hasPoints: (route) => !!(route.points || route.states),
    };
  }
  create.colorOf = colorOf;
  return create;
})();
""".replace("__LEAFLET__", json.dumps({"js": LEAFLET_JS, "css": LEAFLET_CSS}))

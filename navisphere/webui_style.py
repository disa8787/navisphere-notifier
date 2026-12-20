"""Оформление страницы меню в духе iOS 26: матовое стекло поверх мягкого цветного фона.

Собирается в `webui.PAGE`. Темы — наборы цветов на `:root[data-theme=…]`, по умолчанию
«Ночь». Остальное оформление выбирает человек (скрипт ставит атрибуты на `<html>`):
`data-wall` — фон, `data-glass="off"` — сплошные карточки вместо стекла, `data-size` —
размер текста, `data-density="compact"`, `data-motion="off"`, `data-bold`. Цвет акцента —
`--accent`, `--accent-soft`, `--on-accent`.

Раскладка: телефон — плавающая стеклянная панель вкладок внизу, средний экран — шапка с
вкладками, компьютер — стеклянная боковая панель слева. Списки — как «Настройки» iPhone:
сгруппированные строки с цветными значками.
"""

STYLE = r"""
  :root {
    --font: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI Variable Text", "Segoe UI",
            Roboto, system-ui, sans-serif;
    --size: 15px; --row: 52px; --pad: 16px; --radius: 22px; --blur: 30px;
    --weight: 400; --strong: 600;
    --switch-on: #30d158;
  }
  :root[data-size=s] { --size: 14px; }
  :root[data-size=l] { --size: 17px; }
  :root[data-density=compact] { --row: 44px; --pad: 13px; --radius: 18px; }
  :root[data-bold] { --weight: 500; --strong: 700; }

  /* ---- темы ---- */
  :root, :root[data-theme=dark] {
    --bg: #050507; --text: #f5f5f7; --muted: rgba(235, 235, 245, .62); --faint: rgba(235, 235, 245, .32);
    --glass: rgba(30, 30, 36, .58); --glass-strong: rgba(38, 38, 46, .82); --solid: #1c1c21;
    --edge: rgba(255, 255, 255, .09); --shine: rgba(255, 255, 255, .07);
    --sep: rgba(84, 84, 88, .55); --fill: rgba(120, 120, 128, .22); --field: rgba(118, 118, 128, .24);
    --shadow: 0 10px 40px rgba(0, 0, 0, .38); --wall-alpha: .62;
    --good: #30d158; --bad: #ff453a; --warn: #ff9f0a; --switch-off: rgba(120, 120, 128, .36);
    --bubble: #2b5278; --bubble-text: #ffffff; --chat-bg: #0e1621;
  }
  :root[data-theme=graphite] {
    --bg: #0d0d0f; --solid: #1f1f22; --glass: rgba(40, 40, 44, .62); --glass-strong: rgba(48, 48, 52, .84);
  }
  :root[data-theme=midnight] {
    --bg: #040817; --solid: #101a33; --glass: rgba(20, 32, 64, .55); --glass-strong: rgba(24, 38, 74, .84);
    --edge: rgba(150, 180, 255, .12); --sep: rgba(110, 130, 180, .3); --fill: rgba(110, 140, 220, .18);
    --field: rgba(110, 140, 220, .18);
  }
  :root[data-theme=forest] {
    --bg: #030b08; --solid: #10211b; --glass: rgba(18, 44, 34, .56); --glass-strong: rgba(22, 52, 40, .84);
    --edge: rgba(150, 255, 210, .1); --sep: rgba(100, 160, 135, .3); --fill: rgba(100, 180, 150, .18);
    --field: rgba(100, 180, 150, .18);
  }
  :root[data-theme=light] {
    --bg: #f2f2f7; --text: #1c1c1e; --muted: rgba(60, 60, 67, .62); --faint: rgba(60, 60, 67, .32);
    --glass: rgba(255, 255, 255, .62); --glass-strong: rgba(255, 255, 255, .86); --solid: #ffffff;
    --edge: rgba(255, 255, 255, .75); --shine: rgba(255, 255, 255, .6);
    --sep: rgba(60, 60, 67, .16); --fill: rgba(120, 120, 128, .12); --field: rgba(118, 118, 128, .12);
    --shadow: 0 8px 30px rgba(31, 38, 58, .09); --wall-alpha: .42;
    --good: #34c759; --bad: #ff3b30; --warn: #ff9500; --switch-on: #34c759;
    --switch-off: rgba(120, 120, 128, .16);
    --bubble: #effdde; --bubble-text: #1c1c1e; --chat-bg: #d9e4c8;
  }
  :root[data-glass=off] { --glass: var(--solid); --glass-strong: var(--solid); --blur: 0px; }

  /* ---- фон: мягкие цветные пятна под стеклом ---- */
  :root { --w1: #5e5ce6; --w2: #0a84ff; --w3: #30d0c8; --w4: #bf5af2; }
  :root[data-wall=ocean] { --w1: #0a84ff; --w2: #64d2ff; --w3: #30b0c7; --w4: #5e5ce6; }
  :root[data-wall=sunset] { --w1: #ff9f0a; --w2: #ff375f; --w3: #bf5af2; --w4: #ffd60a; }
  :root[data-wall=meadow] { --w1: #30d158; --w2: #40c8e0; --w3: #ffd60a; --w4: #34c759; }
  :root[data-wall=accent] { --w1: var(--accent); --w2: var(--accent); --w3: #8e8e93; --w4: var(--accent); }

  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  [hidden] { display: none !important; }
  html { background: var(--bg); font-size: var(--size); }
  body { margin: 0; min-height: 100vh; background: transparent; color: var(--text);
         font: var(--weight) 1rem/1.47 var(--font); letter-spacing: -.01em;
         -webkit-font-smoothing: antialiased; }
  body::before { content: ""; position: fixed; inset: -10%; z-index: -1; pointer-events: none;
    opacity: var(--wall-alpha);
    background:
      radial-gradient(38% 42% at 12% 8%, var(--w1), transparent 70%),
      radial-gradient(34% 38% at 92% 14%, var(--w2), transparent 70%),
      radial-gradient(40% 44% at 78% 92%, var(--w3), transparent 72%),
      radial-gradient(30% 34% at 18% 86%, var(--w4), transparent 72%);
    filter: blur(40px) saturate(140%); }
  :root[data-wall=none] body::before { display: none; }
  ::selection { background: var(--accent-soft); }

  .glass, .side, .card, .hero, .sheet, .toast {
    background: var(--glass);
    -webkit-backdrop-filter: blur(var(--blur)) saturate(180%);
    backdrop-filter: blur(var(--blur)) saturate(180%);
    border: 1px solid var(--edge);
    box-shadow: var(--shadow), inset 0 1px 0 var(--shine); }

  /* ---- боковая панель / шапка / панель вкладок ---- */
  .side { margin: 0; display: flex; flex-direction: column; gap: 0; border-radius: 0; }
  .brand { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .avatar { position: relative; width: 44px; height: 44px; border-radius: 14px; flex: none;
            display: grid; place-items: center; color: #fff;
            background: linear-gradient(135deg, var(--accent), #bf5af2);
            box-shadow: 0 6px 18px var(--accent-soft), inset 0 1px 0 rgba(255, 255, 255, .35); }
  .avatar svg { width: 26px; height: 26px; }
  .avatar.big { width: 64px; height: 64px; border-radius: 20px; }
  .avatar.big svg { width: 38px; height: 38px; }
  .avatar .live { position: absolute; right: -3px; bottom: -3px; width: 14px; height: 14px;
                  border-radius: 50%; background: var(--faint); border: 3px solid var(--bg); }
  .avatar .live.ok { background: var(--good); }
  .avatar .live.bad { background: var(--bad); }
  .avatar .live.wait { background: var(--warn); }
  .avatar.searching::after { content: ""; position: absolute; inset: -5px; border-radius: inherit;
    border: 2px solid var(--good); opacity: 0; animation: ping 2.4s ease-out 3; }
  @keyframes ping { 0% { transform: scale(.92); opacity: .7; } 80%, 100% { transform: scale(1.18); opacity: 0; } }
  .brand h1 { margin: 0; font-size: 1.1rem; font-weight: 700; letter-spacing: -.02em; }
  .brand .who { color: var(--muted); font-size: .8rem; margin-top: -1px; }
  .state { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: .8rem;
           min-width: 0; }
  .state span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--faint); flex: none; }
  .dot.ok { background: var(--good); box-shadow: 0 0 0 3px rgba(48, 209, 88, .18); }
  .dot.bad { background: var(--bad); } .dot.wait { background: var(--warn); }
  .side-foot { display: flex; align-items: center; gap: 10px; }
  .bell { display: flex; align-items: center; gap: 10px; font-size: .9rem; cursor: pointer;
          white-space: nowrap; }
  .look-btn { display: inline-flex; align-items: center; gap: 10px; border: 0; background: var(--fill);
              color: var(--text); border-radius: 999px; padding: 8px 12px; font: inherit;
              font-size: .9rem; font-weight: var(--strong); cursor: pointer; }
  .look-btn svg { width: 18px; height: 18px; color: var(--accent); }
  .look-btn span { display: none; }

  .tabs { display: flex; gap: 4px; }
  .tabs button { display: flex; align-items: center; gap: 12px; border: 0; background: transparent;
                 color: var(--text); font: inherit; font-weight: var(--weight); cursor: pointer;
                 border-radius: 14px; padding: 7px 10px; transition: background .2s ease, transform .2s ease; }
  .tabs button:hover { background: var(--fill); }
  .tabs button.on { background: var(--accent-soft); font-weight: var(--strong); }
  .tile { width: 30px; height: 30px; border-radius: 9px; flex: none; display: grid; place-items: center;
          color: #fff; box-shadow: inset 0 1px 0 rgba(255, 255, 255, .25); }
  .tile svg { width: 18px; height: 18px; }
  .tile.small { width: 29px; height: 29px; border-radius: 8px; }

  main { padding: 0 var(--pad) calc(40px + env(safe-area-inset-bottom)); max-width: 820px;
         margin: 0 auto; }
  .page-head h2 { margin: 22px 4px 2px; font-size: 2.1rem; font-weight: 800; letter-spacing: -.035em;
                  line-height: 1.12; }
  .page-head p { margin: 4px 4px 8px; color: var(--muted); font-size: .95rem; }

  /* телефон: плавающая стеклянная панель вкладок внизу, как в iOS 26 */
  @media (max-width: 640px) {
    .side { background: transparent; border: 0; box-shadow: none; -webkit-backdrop-filter: none;
            backdrop-filter: none; flex-direction: row; flex-wrap: wrap; align-items: center;
            justify-content: space-between; gap: 10px;
            padding: calc(14px + env(safe-area-inset-top)) var(--pad) 0; }
    .avatar { width: 38px; height: 38px; border-radius: 12px; }
    .avatar svg { width: 22px; height: 22px; }
    main { padding-bottom: calc(110px + env(safe-area-inset-bottom)); }
    .tabs { position: fixed; z-index: 20; left: 10px; right: 10px;
            bottom: calc(10px + env(safe-area-inset-bottom)); padding: 6px; border-radius: 30px;
            overflow-x: auto; scrollbar-width: none;
            background: var(--glass-strong); -webkit-backdrop-filter: blur(var(--blur)) saturate(180%);
            backdrop-filter: blur(var(--blur)) saturate(180%); border: 1px solid var(--edge);
            box-shadow: var(--shadow), inset 0 1px 0 var(--shine); }
    .tabs::-webkit-scrollbar { display: none; }
    .tabs button { flex: 1 1 0; min-width: 0; flex-direction: column; gap: 2px; padding: 6px 1px;
                   border-radius: 24px; font-size: .62rem; font-weight: 600; color: var(--muted); }
    .tabs button > span:not(.tile):not(.count) { max-width: 100%; overflow: hidden;
                                                 text-overflow: ellipsis; white-space: nowrap; }
    .side .tabs .count { position: absolute; top: 1px; left: calc(50% + 5px); margin: 0; height: 17px;
                         min-width: 17px; padding: 0 4px; font-size: .62rem; }
    .tabs button.on { color: var(--accent); background: var(--fill); }
    .tabs .tile { width: 26px; height: 26px; background: transparent !important; box-shadow: none;
                  color: inherit; }
    .tabs .tile svg { width: 23px; height: 23px; }
    .bell #bell-text { display: none; }
    .page-head h2 { font-size: 1.9rem; margin-top: 16px; }
  }
  /* средний экран: стеклянная шапка с вкладками */
  @media (min-width: 641px) and (max-width: 899px) {
    .side { position: sticky; top: 0; z-index: 20; flex-direction: row; flex-wrap: wrap;
            align-items: center; justify-content: space-between; gap: 10px;
            padding: 12px max(var(--pad), calc((100% - 788px) / 2)) 10px; border-radius: 0 0 24px 24px;
            border-top: 0; }
    .tabs { order: 3; flex-basis: 100%; overflow-x: auto; scrollbar-width: none; }
    .tabs button { padding: 6px 10px 6px 6px; gap: 8px; font-size: .9rem; white-space: nowrap; }
    .tabs .tile { width: 26px; height: 26px; border-radius: 8px; }
    .tabs .tile svg { width: 16px; height: 16px; }
  }
  /* компьютер: плоская боковая панель во всю высоту, как в Mac: имя сверху, список
     разделов, внизу — что делает бот, уведомления и оформление */
  @media (min-width: 900px) {
    body { display: grid; grid-template-columns: 232px minmax(0, 1fr); }
    .side { position: sticky; top: 0; height: 100vh; box-sizing: border-box; margin: 0;
            display: grid; grid-template-columns: 26px minmax(0, 1fr);
            grid-template-rows: auto minmax(0, 1fr) auto auto;
            grid-template-areas: "avatar title" "tabs tabs" "state state" "foot foot";
            column-gap: 10px; padding: 18px 10px 12px; border: 0; border-radius: 0;
            border-right: 1px solid var(--sep); box-shadow: none; }
    .brand, .brand > div:not(.avatar) { display: contents; }
    .side .avatar { grid-area: avatar; align-self: center; width: 26px; height: 26px;
                    border-radius: 8px; box-shadow: none; }
    .side .avatar svg { width: 17px; height: 17px; }
    .side .avatar .live { width: 10px; height: 10px; right: -3px; bottom: -3px; border-width: 2px; }
    .side .avatar.searching::after { inset: -3px; }
    .brand h1 { grid-area: title; align-self: center; font-size: 1rem; white-space: nowrap;
                overflow: hidden; text-overflow: ellipsis; }
    .tabs { grid-area: tabs; flex-direction: column; gap: 1px; overflow-y: auto; padding: 20px 0 8px; }
    .tabs::before { content: "Разделы"; padding: 0 8px 6px; color: var(--faint); font-size: .72rem;
                    font-weight: 600; letter-spacing: .02em; }
    .tabs button { width: 100%; text-align: left; gap: 9px; padding: 5px 8px; border-radius: 8px;
                   font-size: .92rem; transition: background .12s ease; }
    .tabs button:active { transform: none; }
    .tabs button.on { background: var(--accent); color: var(--on-accent); }
    .tabs .tile { width: 22px; height: 22px; border-radius: 6px; }
    .tabs .tile svg { width: 14px; height: 14px; }
    .tabs button.on .tile { box-shadow: 0 0 0 1.5px rgba(255, 255, 255, .6); }
    .side > .brand .state { grid-area: state; padding: 10px 8px 6px; border-top: 1px solid var(--sep);
                            align-items: flex-start; }
    .side .state .dot { margin-top: 5px; }
    .side .state span:last-child { white-space: normal; display: -webkit-box; -webkit-line-clamp: 2;
                                   -webkit-box-orient: vertical; line-height: 1.35; }
    .side .tabs .count { margin-left: auto; }
    .side-foot { grid-area: foot; flex-direction: column; align-items: stretch; gap: 1px; }
    .bell { justify-content: space-between; padding: 3px 8px; border-radius: 8px; font-size: .92rem; }
    .bell .sw { transform: scale(.78); transform-origin: right center; margin: -3px 0; }
    .look-btn { justify-content: flex-start; gap: 9px; padding: 6px 8px; border-radius: 8px;
                background: transparent; font-size: .92rem; font-weight: var(--weight); }
    .look-btn:hover { background: var(--fill); }
    .look-btn svg { width: 16px; height: 16px; }
    .look-btn span { display: inline; }
    main { margin: 0; max-width: 900px; padding: 26px 44px 56px; }
    .page-head h2 { margin-top: 6px; }
  }

  /* ---- группы и строки, как «Настройки» iPhone ---- */
  .title { margin: 26px 18px 8px; font-size: .8rem; font-weight: 600; color: var(--muted);
           text-transform: uppercase; letter-spacing: .03em; }
  .card { border-radius: var(--radius); margin-bottom: 12px; overflow: hidden; }
  .row { position: relative; display: flex; align-items: center; gap: 12px;
         padding: 9px var(--pad); min-height: var(--row); }
  .row + .row::before, .row + details::before, details + .row::before, .load + .load::before,
  .card > * + .row::before {
    content: ""; position: absolute; top: 0; left: var(--pad); right: 0; height: 1px;
    background: var(--sep); transform: scaleY(.6); }
  .row.has-tile + .row.has-tile::before { left: calc(var(--pad) + 42px); }
  details { position: relative; }
  .row.link { cursor: pointer; transition: background .15s ease; }
  .row.link:hover { background: var(--fill); }
  .row.link:active { background: var(--fill); }
  .chev { color: var(--faint); font-size: 1.25rem; line-height: 1; margin-left: 2px; }
  .value { color: var(--muted); font-size: .93rem; text-align: right; overflow: hidden;
           text-overflow: ellipsis; white-space: nowrap; max-width: 46%; }
  .grow { flex: 1; min-width: 0; }
  .name { font-weight: var(--strong); }
  .sub { color: var(--muted); font-size: .84rem; margin-top: 1px; overflow-wrap: anywhere; }
  .num { font-variant-numeric: tabular-nums; }
  .hint { color: var(--muted); font-size: .82rem; margin: 6px 18px 0; line-height: 1.45; }
  .empty { padding: 34px 16px; text-align: center; color: var(--muted); }
  .bad-text { color: var(--bad) !important; }
  .why { white-space: pre-wrap; font: .8rem/1.5 ui-monospace, "SF Mono", Consolas, monospace;
         color: var(--muted); background: var(--fill); border-radius: 14px; padding: 12px 14px;
         margin: 0 var(--pad) 14px; }
  .back { display: inline-flex; align-items: center; gap: 4px; border: 0; background: transparent;
          color: var(--accent); font: inherit; font-size: 1.05rem; padding: 6px 4px; margin: 10px 0 -6px;
          cursor: pointer; }
  .back span { font-size: 1.6rem; line-height: 1; margin-top: -3px; }

  /* ---- поля и кнопки ---- */
  .in { width: 100%; background: var(--field); border: 0; border-radius: 12px; padding: 10px 12px;
        color: var(--text); font: inherit; min-width: 0; outline: 2px solid transparent;
        transition: outline-color .15s ease; }
  .in:focus { outline-color: var(--accent); }
  .in::placeholder { color: var(--faint); }
  .in.short { width: 100px; text-align: right; }
  select.in { width: auto; cursor: pointer; padding-right: 28px; appearance: none;
              background-image: linear-gradient(45deg, transparent 50%, var(--muted) 50%),
                                linear-gradient(135deg, var(--muted) 50%, transparent 50%);
              background-position: calc(100% - 15px) 52%, calc(100% - 10px) 52%;
              background-size: 5px 5px; background-repeat: no-repeat; }
  select.in option { background: var(--solid); color: var(--text); }
  .btn { border: 0; background: var(--fill); color: var(--accent); border-radius: 999px;
         padding: 8px 16px; font: inherit; font-size: .93rem; font-weight: 600; cursor: pointer;
         white-space: nowrap; transition: transform .12s ease, filter .15s ease, background .15s ease; }
  .btn:hover { filter: brightness(1.12); }
  .btn:active { transform: scale(.97); }
  .btn.primary { background: var(--accent); color: var(--on-accent);
                 box-shadow: 0 4px 14px var(--accent-soft); }
  .btn.danger { color: var(--bad); }
  .btn:disabled { opacity: .45; cursor: default; transform: none; }
  .btn:focus-visible, .tabs button:focus-visible, .chip:focus-visible, .seg button:focus-visible,
  .look-btn:focus-visible, .theme:focus-visible, .accent:focus-visible, .row.link:focus-visible,
  .back:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; padding: 4px var(--pad) 14px; }
  .pair { display: grid; grid-template-columns: 1fr 1fr auto; gap: 8px; padding: 14px var(--pad); }
  @media (max-width: 520px) { .pair { grid-template-columns: 1fr 1fr; }
                              .pair .btn { grid-column: span 2; } }
  .chip { border: 0; background: var(--fill); color: var(--text); border-radius: 999px;
          padding: 6px 13px; font: inherit; font-size: .84rem; font-weight: 500; cursor: pointer;
          transition: background .15s ease, color .15s ease; }
  .chip.on { background: var(--accent); color: var(--on-accent); font-weight: 600; }
  .chip.wait { opacity: .6; cursor: default; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 2px var(--pad) 12px; }
  .seg { display: inline-flex; gap: 2px; padding: 2px; border-radius: 10px; background: var(--fill); }
  .seg button { border: 0; background: transparent; color: var(--text); font: inherit; font-size: .84rem;
                font-weight: 500; padding: 5px 12px; border-radius: 8px; cursor: pointer; }
  .seg button.on { background: var(--glass-strong); font-weight: 650;
                   box-shadow: 0 2px 8px rgba(0, 0, 0, .18), inset 0 1px 0 var(--shine); }
  .pill { font-size: .74rem; font-weight: 600; padding: 2px 9px; border-radius: 999px;
          background: var(--fill); color: var(--muted); white-space: nowrap; }
  .pill.warn { color: var(--warn); background: rgba(255, 159, 10, .14); }
  .pill.good { color: var(--good); background: rgba(48, 209, 88, .14); }
  .pill.bad { color: var(--bad); background: rgba(255, 69, 58, .14); }

  /* ---- переключатель iOS ---- */
  .sw { position: relative; width: 51px; height: 31px; flex: none; }
  .sw input { position: absolute; inset: 0; opacity: 0; margin: 0; cursor: pointer; z-index: 1; }
  .sw i { position: absolute; inset: 0; border-radius: 999px; background: var(--switch-off);
          pointer-events: none; transition: background .25s ease; }
  .sw i::after { content: ""; position: absolute; top: 2px; left: 2px; width: 27px; height: 27px;
                 border-radius: 50%; background: #fff;
                 box-shadow: 0 3px 8px rgba(0, 0, 0, .15), 0 3px 1px rgba(0, 0, 0, .06);
                 transition: transform .28s cubic-bezier(.3, 1.4, .5, 1); }
  .sw input:checked + i { background: var(--switch-on); }
  .sw input:checked + i::after { transform: translateX(20px); }
  .sw input:focus-visible + i { outline: 2px solid var(--accent); outline-offset: 2px; }

  /* ---- карточка бота ---- */
  .hero { border-radius: calc(var(--radius) + 4px); padding: 18px var(--pad) 14px; margin: 14px 0 12px;
          position: relative; overflow: hidden; }
  .hero::after { content: ""; position: absolute; right: -60px; top: -80px; width: 220px; height: 220px;
                 border-radius: 50%; background: var(--accent); opacity: .16; filter: blur(50px);
                 pointer-events: none; }
  .hero .top { display: flex; align-items: center; gap: 14px; }
  .hero .down { margin: 14px 0 2px; padding: 10px 12px; border-radius: 14px;
                background: rgba(255, 69, 58, .14); box-shadow: inset 0 0 0 1px rgba(255, 69, 58, .35); }
  .hero .down-title { font-weight: 700; color: var(--bad); margin-bottom: 4px; }
  .hero .down-item { padding: 4px 0; font-size: .92rem; }
  .hero .down-item + .down-item { border-top: 1px solid var(--sep); }
  .hero .down-item .sub { margin-top: 2px; }
  .hero .need-item { display: flex; align-items: center; gap: 10px; }
  .hero .need-item .btn { flex: none; }
  .hero .headline { font-size: 1.3rem; font-weight: 750; letter-spacing: -.025em; line-height: 1.2; }
  .stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 14px; }
  .stat { background: var(--fill); border-radius: 16px; padding: 10px 12px; min-width: 0; }
  .stat b { display: block; font-size: 1.35rem; font-weight: 750; letter-spacing: -.03em;
            font-variant-numeric: tabular-nums; }
  .stat span { display: block; color: var(--muted); font-size: .74rem; line-height: 1.25; }
  .boards { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
  .board { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 999px;
           background: var(--fill); font-size: .8rem; font-weight: 600; }
  .board small { color: var(--muted); font-weight: 500; }

  /* ---- лента грузов: откуда-куда слева, деньги справа ---- */
  .load { position: relative; padding: 12px var(--pad) 13px; display: grid; gap: 7px;
          transition: background .15s ease; }
  .load:hover { background: rgba(120, 120, 128, .07); }
  .load.fresh { background: linear-gradient(90deg, var(--accent-soft), transparent 55%); }
  .load.fresh::after { content: ""; position: absolute; left: 0; top: 12px; bottom: 12px; width: 3px;
                       border-radius: 0 3px 3px 0; background: var(--accent); }
  .load .head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: .78rem;
                color: var(--muted); }
  .load .when { white-space: nowrap; }
  .load .body { display: flex; align-items: flex-start; gap: 14px; }
  .load .what { flex: 1; min-width: 0; display: grid; gap: 3px; }
  .load .route { font-weight: var(--strong); font-size: 1.06rem; letter-spacing: -.02em; line-height: 1.3;
                 overflow-wrap: anywhere; }
  .load .meta { font-size: .86rem; color: var(--muted); }
  .load .lane { font-size: .8rem; }
  .load .facts { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 3px; }
  .fact { font-size: .74rem; font-weight: 600; padding: 2px 8px; border-radius: 7px;
          background: var(--fill); color: var(--muted); white-space: nowrap; }
  .load .price { flex: none; display: grid; justify-items: end; gap: 1px; min-width: 88px;
                 text-align: right; }
  .load .price b { font-size: 1.34rem; font-weight: 760; letter-spacing: -.035em; line-height: 1.15; }
  .load .price span { font-size: .8rem; color: var(--muted); white-space: nowrap; }
  .load .price .rpm { color: var(--good); font-weight: 650; }
  .load.hot .price b { color: var(--warn); }
  .load .acts { display: flex; flex-wrap: wrap; gap: 6px; }
  .load .act { display: inline-flex; align-items: center; gap: 6px; border: 0; border-radius: 999px;
               padding: 5px 12px; background: var(--fill); color: var(--text); font: inherit;
               font-size: .82rem; font-weight: 600; text-decoration: none; cursor: pointer;
               transition: transform .12s ease, filter .15s ease; }
  .load .act:hover { filter: brightness(1.18); }
  .load .act:active { transform: scale(.96); }
  .load .act:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .load .act.primary { background: var(--accent-soft); color: var(--accent); }
  .load .act svg { width: 14px; height: 14px; color: var(--muted); }
  .pill.new { color: var(--on-accent); background: var(--accent); }
  .pill.hot { color: #fff; background: linear-gradient(135deg, #ff9f0a, #ff375f); }
  .row a { color: var(--accent); text-decoration: none; font-size: .86rem; font-weight: 600; }
  @media (max-width: 520px) {
    .load .body { gap: 10px; }
    .load .price { min-width: 74px; }
    .load .price b { font-size: 1.18rem; }
  }

  /* ---- поиск и фильтры над лентой ---- */
  .feed-bar { display: grid; gap: 8px; margin: 0 0 12px; }
  .search-box { position: relative; display: flex; align-items: center; }
  .search-box svg { position: absolute; left: 12px; width: 17px; height: 17px; color: var(--faint);
                    pointer-events: none; }
  .search-box .in { padding-left: 38px; min-height: 40px; border-radius: 14px; }
  .feed-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .feed-controls:empty { display: none; }
  .feed-controls .chips { padding: 0; }
  .feed-controls .route-pick { max-width: 100%; }
  .empty .btn { margin-top: 12px; }

  /* ---- «новые» у раздела «Грузы» ---- */
  .tabs button { position: relative; }
  .tabs .count { margin-left: 4px; min-width: 20px; height: 20px; padding: 0 6px; border-radius: 999px;
                 display: inline-grid; place-items: center; background: var(--bad); color: #fff;
                 font-size: .72rem; font-weight: 700; font-variant-numeric: tabular-nums; flex: none;
                 box-shadow: 0 2px 6px rgba(255, 69, 58, .35); }

  /* ---- пока раздел грузится ---- */
  .skeleton .row { min-height: 58px; }
  .bone { display: block; height: 12px; border-radius: 6px; background-size: 200% 100%;
          background-image: linear-gradient(90deg, var(--fill) 25%, var(--field) 50%, var(--fill) 75%);
          animation: shimmer 1.4s ease-in-out infinite; }
  @keyframes shimmer { from { background-position: 100% 0; } to { background-position: -100% 0; } }

  /* ---- широкий экран: лента слева, бот и статистика справа ---- */
  @media (min-width: 1280px) {
    body[data-tab=loads] main { max-width: 1260px; }
    .loads-view { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 0 26px;
                  align-items: start; }
    .loads-feed { grid-column: 1; grid-row: 1; }
    .loads-feed > .title:first-child { margin-top: 18px; }
    .loads-info { grid-column: 2; grid-row: 1; position: sticky; top: 0; max-height: 100vh;
                  overflow-y: auto; padding: 4px 6px 24px; margin: 0 -6px; scrollbar-width: thin;
                  scrollbar-color: var(--fill) transparent; }
    .loads-info .hero { margin-top: 14px; }
  }
  .tag { font-size: .7rem; font-weight: 750; letter-spacing: .02em; padding: 2px 8px;
         border-radius: 999px; color: #fff; background: #8e8e93; }
  details > summary { list-style: none; cursor: pointer; }
  details > summary::-webkit-details-marker { display: none; }

  /* ---- образец сообщения в Telegram ---- */
  .chat { background: var(--chat-bg); padding: 16px var(--pad); border-radius: var(--radius);
          margin-bottom: 12px; border: 1px solid var(--edge); }
  .bubble { max-width: 440px; background: var(--bubble); color: var(--bubble-text);
            border-radius: 16px 16px 16px 4px; padding: 9px 12px 8px; font-size: .88rem;
            line-height: 1.42; white-space: pre-wrap; box-shadow: 0 1px 1px rgba(0, 0, 0, .18); }
  .bubble code { font-family: ui-monospace, Consolas, monospace; }
  .keys { max-width: 440px; display: flex; gap: 4px; margin-top: 4px; }
  .keys span { flex: 1; text-align: center; padding: 8px; border-radius: 10px; font-size: .82rem;
               font-weight: 600; color: #fff; background: rgba(0, 0, 0, .28); }

  /* ---- окно «Оформление» ---- */
  .sheet-back { position: fixed; inset: 0; z-index: 40; display: grid; place-items: center;
                padding: 16px; background: rgba(0, 0, 0, .35); animation: fade .2s ease; }
  .sheet { width: min(520px, 100%); max-height: calc(100vh - 32px); overflow: auto;
           background: var(--glass-strong); border-radius: 30px; padding: 12px 16px 18px;
           animation: rise .32s cubic-bezier(.2, 1, .3, 1); }
  .grabber { width: 38px; height: 5px; border-radius: 3px; background: var(--faint);
             margin: 0 auto 8px; }
  @media (max-width: 640px) {
    .sheet-back { place-items: end center; padding: 0; }
    .sheet { border-radius: 30px 30px 0 0; padding-bottom: calc(18px + env(safe-area-inset-bottom));
             max-height: 88vh; }
  }
  @keyframes fade { from { opacity: 0; } }
  @keyframes rise { from { transform: translateY(40px); opacity: 0; } }
  .label { color: var(--muted); font-size: .8rem; font-weight: 600; text-transform: uppercase;
           letter-spacing: .03em; margin: 18px 4px 8px; }
  .themes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
  .theme { border: 0; border-radius: 16px; padding: 7px; background: var(--fill); color: var(--text);
           font: inherit; font-size: .84rem; text-align: center; cursor: pointer;
           outline: 2px solid transparent; transition: outline-color .15s ease; }
  .theme.on { outline-color: var(--accent); font-weight: 650; }
  .preview { display: block; position: relative; height: 54px; border-radius: 11px; margin-bottom: 6px;
             overflow: hidden; }
  .preview i { position: absolute; left: 8px; right: 8px; top: 9px; height: 16px; border-radius: 6px;
               background: rgba(255, 255, 255, .22); -webkit-backdrop-filter: blur(6px);
               backdrop-filter: blur(6px); border: 1px solid rgba(255, 255, 255, .25); }
  .preview b { position: absolute; left: 8px; bottom: 8px; width: 30px; height: 9px; border-radius: 5px; }
  .accents { display: flex; flex-wrap: wrap; gap: 10px; }
  .accent { width: 34px; height: 34px; border-radius: 50%; border: 3px solid var(--glass-strong);
            box-shadow: 0 0 0 2px transparent; cursor: pointer; transition: transform .15s ease; }
  .accent:hover { transform: scale(1.08); }
  .accent.on { box-shadow: 0 0 0 2px var(--text); }

  /* ---- уведомление внизу (на компьютере — сверху, как «островок») ---- */
  .toast { position: fixed; left: 50%; top: calc(14px + env(safe-area-inset-top)); z-index: 50;
           max-width: calc(100% - 32px); padding: 11px 18px; border-radius: 999px;
           background: rgba(20, 20, 24, .86); color: #fff; font-size: .9rem; font-weight: 600;
           pointer-events: none; opacity: 0; transform: translate(-50%, -16px) scale(.96);
           transition: opacity .25s ease, transform .35s cubic-bezier(.2, 1.3, .4, 1); }
  .toast.on { opacity: 1; transform: translate(-50%, 0) scale(1); }
  .toast.err { background: var(--bad); }

  /* Windows «Эффекты прозрачности» выключены — сплошные карточки, как «Стекло: выкл.» */
  @media (prefers-reduced-transparency: reduce) {
    :root { --glass: var(--solid); --glass-strong: var(--solid); --blur: 0px; }
  }

  :root[data-motion=off] *, :root[data-motion=off] *::before, :root[data-motion=off] *::after {
    animation: none !important; transition: none !important; }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation: none !important; transition-duration: .01ms !important; } }

  /* Рабочая панель и карточки рейсов */
  :root[data-theme=dark] { --bg:#0b111d; --solid:#131e2e; --glass:rgba(19,30,46,.92);
    --sep:#28384d; --wall-alpha:.16; --muted:#a9bbd0; --good:#65dfc4; --shadow:none; }
  .feed-heading { display:flex; align-items:center; justify-content:space-between; gap:6px; margin:12px 0; }
  .feed-heading .title { margin:0; letter-spacing:.03em; }
  .feed-heading .btn { flex:none; font-size:.84rem; }
  .star { background:transparent; border:0; color:var(--muted); cursor:pointer; font-size:23px;
          line-height:1; padding:3px; }
  .star[aria-pressed=true], .star:hover { color:var(--warn); }
  .star:focus-visible { outline:2px solid var(--accent); }
  .feed-controls .chips { max-width:100%; }
  .loads-feed { min-width:0; }
  .load .fact { max-width:100%; white-space:normal; overflow-wrap:anywhere; }
  .load .act { min-height:32px; border-radius:9px; }
  .card.feed { overflow:visible; background:none; border:none; box-shadow:none;
    backdrop-filter:none; -webkit-backdrop-filter:none; }
  .feed .load { background:var(--glass); border-radius:15px; margin-bottom:10px; border:1px solid var(--edge); }
  .feed .load.fresh { border-left:3px solid var(--accent); }
  .feed .load.fresh::after,.feed .load + .load::before { display:none; }
  .feed .load:hover { border-color:var(--accent); }
  @media(min-width:900px) {
    .tabs button { padding:10px; gap:12px; }
    .tabs { gap:4px; }
    .tabs button.on { background:var(--accent-soft); color:var(--text); box-shadow:inset 3px 0 var(--accent); }
    .tabs .tile,.tabs button.on .tile { background:transparent!important; color:var(--muted); box-shadow:none; }
    .tabs button.on .tile { color:var(--accent); }
    .tabs .tile svg { width:19px; height:19px; }
    .page-head h2 { font-size:1.8rem; }
    .page-head p { margin-bottom:18px; }
    main { padding:20px 30px 50px; }
    .feed-bar { padding:14px; border:1px solid var(--edge); background:var(--glass); border-radius:14px; }
    .feed-controls .chip { border-radius:8px; }
    .card,.hero { border-radius:15px; }
    .toast { max-width:min(480px,80vw); overflow-wrap:anywhere; border-radius:12px; }
  }
"""

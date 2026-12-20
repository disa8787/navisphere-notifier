"""Страница меню бота: та, что открывается кнопкой в Telegram, с Vercel и в окне на компьютере.

Лежит прямо в коде, а не отдельными файлами: так она попадает в сборку без настроек. Разметка —
здесь, оформление — `webui_style.py`, поведение — `webui_script.py`, вкладка маршрутов —
`webui_routes.py`, её карта — `webui_map.py`, вкладка G-chat — `webui_gchat.py`.

Всё разложено по вкладкам — Грузы, Маршруты, Биржи, Правила, G-chat, Настройки (а в окне
программы ещё Браузер и Журнал). На телефоне вкладки внизу плавающей панелью, на компьютере —
боковая панель слева. Вид — в духе iOS 26: стекло поверх цветного фона; тему, цвет, фон,
размер текста и прочее выбирают в «Настройки → Оформление».
"""

from .brand import APP_NAME
from .webui_gchat import GCHAT_SCRIPT, GCHAT_STYLE
from .webui_map import MAP_SCRIPT, MAP_STYLE
from .webui_routes import ROUTES_SCRIPT, ROUTES_STYLE
from .webui_script import SCRIPT
from .webui_stats import STATS_SCRIPT, STATS_STYLE
from .webui_style import STYLE

PAGE = r"""<!doctype html>
<html lang="ru" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#050507">
<title>""" + APP_NAME + r"""</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>""" + STYLE + MAP_STYLE + ROUTES_STYLE + STATS_STYLE + GCHAT_STYLE + r"""</style>
</head>
<body>
<aside class="side">
  <div class="brand">
    <div class="avatar" id="avatar" aria-hidden="true"><i class="live" id="live"></i></div>
    <div style="min-width:0">
      <h1>""" + APP_NAME + r"""</h1>
      <div class="state"><span class="dot" id="dot"></span><span id="state">загрузка…</span></div>
    </div>
  </div>
  <nav class="tabs" id="tabs" role="tablist" aria-label="Разделы"></nav>
  <div class="side-foot">
    <label class="bell" title="Выключили — бот всё равно читает биржи и запоминает грузы">
      <span id="bell-text">Уведомления</span>
      <span class="sw"><input type="checkbox" id="notify" checked
            aria-label="Присылать грузы в Telegram"><i></i></span>
    </label>
    <button type="button" class="look-btn" id="look-button" aria-label="Оформление"></button>
  </div>
</aside>
<main>
  <header class="page-head"><h2 id="page-title"></h2><p id="page-sub"></p></header>
  <section id="tab-loads" hidden></section>
  <section id="tab-routes" hidden></section>
  <section id="tab-boards" hidden></section>
  <section id="tab-rules" hidden></section>
  <section id="tab-gchat" hidden></section>
  <section id="tab-settings" hidden></section>
  <section id="tab-browser" hidden></section>
  <section id="tab-log" hidden></section>
</main>
<div class="toast" id="toast" role="status"></div>
<script>
""" + MAP_SCRIPT + "\n" + ROUTES_SCRIPT + "\n" + STATS_SCRIPT + "\n" + GCHAT_SCRIPT + "\n" + SCRIPT + r"""</script>
</body>
</html>
"""

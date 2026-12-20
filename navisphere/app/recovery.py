"""Восстановление отсутствующего файла поиска. Доступно только в окне Windows."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ..errors import ConfigError
from ..install_home import previous
from ..search_config import Sites


def search_path(root: Path) -> Path:
    return root / (os.environ.get("SEARCH_CONFIG_PATH", "").strip() or "search.json")


def candidate(root: Path, target: Path) -> Path | None:
    try:
        old = previous(root)
    except (AttributeError, ValueError, OSError):
        old = None
    if old and target == root / "search.json" and (old / "search.json").is_file():
        return old / "search.json"
    folder = target.parent / "backups"
    return next((p for p in sorted(folder.glob("search-*.json"), reverse=True)
                 if p.is_file()), None)


def restore(source: Path, target: Path) -> None:
    """Проверить именно те байты, которые установим. Никогда не заменять файл."""
    if target.exists():
        raise FileExistsError(target)
    data = source.read_text(encoding="utf-8-sig")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(data, encoding="utf-8")
        Sites.load(temp)
        # В Windows rename отказывает, если файл уже появился. В POSIX так работает link.
        if os.name == "nt":
            temp.rename(target)
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def recover(source: Path | None, target: Path) -> str:
    try:
        if source is not None and not target.exists():
            restore(source, target)
        if not target.is_file():
            return "Файл пока не найден. Выберите search.json из рабочей версии."
        Sites.load(target)
    except (ConfigError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        if target.exists():
            return "Файл в папке программы не прошёл проверку. Исправьте его и нажмите «Проверить снова»."
        return "Нужен рабочий файл с активным маршрутом. Проверьте выбранный файл или выберите другую копию."
    except OSError:
        return "Не удалось прочитать или сохранить файл. Проверьте доступ к папке."
    return ""


PAGE = r"""<!doctype html><html lang="ru"><meta charset="utf-8">
<style>
*{box-sizing:border-box}body{margin:0;background:#0b111d;color:#eff5ff;min-height:100vh;
display:grid;place-items:center;font:15px/1.55 "Segoe UI",system-ui}
main{width:min(580px,92vw);padding:32px;background:#131e2e;border:1px solid #2b3b50;border-radius:20px}
small{color:#72dac7;letter-spacing:.12em;font-weight:700}h1{font-size:26px;margin:8px 0}
p{color:#bac9de;margin:8px 0 20px}code{display:block;overflow-wrap:anywhere;color:#bbd5ff;
background:#0b1422;padding:12px;border-radius:9px;margin:8px 0 16px;user-select:all}
button{border:0;border-radius:10px;font:600 14px "Segoe UI",system-ui;padding:12px 15px;
background:#25364d;color:white;cursor:pointer;margin:4px 5px 4px 0}
button:first-child{background:#65dfc4;color:#071c1b}button:hover{filter:brightness(1.14)}
#note{color:#ffca80;margin-top:12px}#copy{overflow-wrap:anywhere}details{margin-top:18px;color:#abc1dd}
summary{cursor:pointer}
</style><main><small>109 BOT　 /　 НАСТРОЙКА</small>
<h1>Подключите свои маршруты</h1>
<p>Для поиска грузов нужен файл search.json. Выберите его в папке прежней версии
или возьмите копию из папки backups. Программа проверит файл перед запуском.</p>
<div id="copy" hidden>Найдена копия<code id="found"></code></div>
<div><button data-action="choose">Выбрать файл</button>
<button data-action="restore" hidden>Использовать копию</button>
<button data-action="check">Проверить снова</button></div>
<div role="status" id="note"></div>
<details><summary>Куда сохранить настройки?</summary><code id="target"></code>
Можно вручную положить файл по этому пути и нажать «Проверить снова».
В архиве GitHub есть только шаблон search.example.json. Для первого запуска без копии
потребуется настроить источник и хотя бы один маршрут.</details></main>
<script>
const host=window.chrome.webview;
host.addEventListener('message',({data})=>{
  document.getElementById('note').textContent=data.note||'';
  document.getElementById('target').textContent=data.target;
  document.getElementById('found').textContent=data.found||'';
  document.getElementById('copy').hidden=!data.found;
  document.querySelector('[data-action=restore]').hidden=!data.found;
  document.querySelectorAll('button').forEach(b=>b.disabled=false);
});
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('button').forEach(btn=>btn.disabled=true);
  host.postMessage({type:'setup',action:b.dataset.action});
});
host.postMessage({type:'setup',action:'ready'});
</script></html>"""

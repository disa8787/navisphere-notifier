"""Диагностика страницы Find Loads: снять реальную структуру для search.json.

Ничего не отправляет и ничего не меняет — только сохраняет наблюдения в папку,
по которым заполняются find_loads_url, селекторы и карта полей.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import Response

from .config import Config
from .session import browser_session, ensure_session, open_session

LOG = logging.getLogger(__name__)

INTERESTING_TYPES = ("application/json", "text/json")

# Признаки того, что в ответе едут грузы, а не служебная телеметрия портала.
LOAD_HINTS = (
    "origin", "destination", "pickup", "delivery", "equipment",
    "loadnumber", "loadid", "miles", "rate", "stops", "shipment",
)
MAX_BODY_CHARS = 400_000
SETTLE_MS = 8_000
# Сколько ждать, пока человек задаст фильтры и нажмёт Search в своём браузере.
ATTACH_WAIT_MS = 120_000

# Ищем повторяющиеся блоки — кандидаты в строки результата.
CANDIDATE_ROWS_JS = r"""
() => {
  const counts = new Map();
  for (const el of document.querySelectorAll('[class]')) {
    const cls = (el.getAttribute('class') || '').trim().split(/\s+/).slice(0, 3).join('.');
    if (!cls) continue;
    const entry = counts.get(cls) || { count: 0, sample: '' };
    entry.count += 1;
    if (!entry.sample) entry.sample = (el.innerText || '').slice(0, 120);
    counts.set(cls, entry);
  }
  return [...counts.entries()]
    .filter(([, v]) => v.count >= 3 && v.sample.trim().length > 20)
    .sort((a, b) => b[1].sample.length - a[1].sample.length)
    .slice(0, 25)
    .map(([selector, v]) => ({ selector: '.' + selector, count: v.count, sample: v.sample }));
}
"""


@dataclass(frozen=True)
class CapturedCall:
    url: str
    method: str
    status: int
    post_data: str
    body_path: str


def score_payload(body: str) -> tuple[int, str]:
    """Грубая оценка «это список грузов?»: сколько записей и сколько признаков.

    Нужна, чтобы среди десятков запросов страницы сразу показать нужный.
    """
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return 0, ""

    best: tuple[int, str] = (0, "")
    stack: list[tuple[Any, str]] = [(data, "")]
    while stack:
        node, path = stack.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                stack.append((value, f"{path}.{key}" if path else key))
        elif isinstance(node, list) and node and isinstance(node[0], dict):
            keys = " ".join(node[0].keys()).lower()
            hits = sum(1 for hint in LOAD_HINTS if hint in keys)
            if hits and (hits, len(node)) > (best[0], 0):
                best = (hits * 10 + min(len(node), 9), path)
    return best


def _post_data(request) -> str:
    """Тело запроса как текст. Сжатое или бинарное тело — не повод ронять probe."""
    try:
        return (request.post_data or "")[:4000]
    except UnicodeDecodeError:
        try:
            raw = request.post_data_buffer or b""
        except Exception:  # noqa: BLE001
            return "<бинарное тело, прочитать не удалось>"
        return f"<бинарное тело, {len(raw)} байт>"
    except Exception as exc:  # noqa: BLE001
        LOG.debug("Не прочитать тело запроса %s: %s", request.url, exc)
        return ""


def probe(config: Config, url: str, *, out_dir: Path, headful: bool,
          wait_seconds: int = ATTACH_WAIT_MS // 1000) -> Path:
    """Записывает JSON-ответы, HTML и скриншот страницы поиска.

    В режиме attach ничего не открывает и не навигирует: слушает вкладку, которую
    человек настраивает сам, и записывает запросы, которые она делает.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = out_dir / stamp
    target.mkdir(parents=True, exist_ok=True)
    captured: list[CapturedCall] = []
    wait_ms = max(5, wait_seconds) * 1000

    def on_response(response: Response) -> None:
        try:
            _record(response)
        except Exception as exc:  # noqa: BLE001 — диагностика не должна ломать probe
            LOG.debug("Пропускаю ответ %s: %s", response.url, exc)

    def _record(response: Response) -> None:
        content_type = (response.headers.get("content-type") or "").lower()
        if not any(kind in content_type for kind in INTERESTING_TYPES):
            return
        try:
            body = response.text()[:MAX_BODY_CHARS]
        except Exception as exc:  # noqa: BLE001 — тело могло быть уже отброшено
            LOG.debug("Не прочитать тело %s: %s", response.url, exc)
            return
        name = f"call-{len(captured):03d}.json"
        (target / name).write_text(body, encoding="utf-8")
        captured.append(
            CapturedCall(
                url=response.url,
                method=response.request.method,
                status=response.status,
                post_data=_post_data(response.request),
                body_path=name,
            )
        )

    if config.attached:
        with open_session(config) as (_context, page):
            page.on("response", on_response)
            LOG.warning(
                "Слушаю вашу вкладку. Нажмите Search на портале (или измените фильтр "
                "и запустите поиск заново) — запросы запишутся. Жду %s секунд, "
                "Ctrl+C прерывает ожидание и всё равно сохраняет результат.",
                wait_ms // 1000,
            )
            try:
                page.wait_for_timeout(wait_ms)
            except KeyboardInterrupt:
                LOG.info("Ожидание прервано — сохраняю то, что успел записать")
            final_url, candidates = _snapshot(page, target)
    else:
        with browser_session(config, headful=headful) as (_browser, _context, page):
            page.on("response", on_response)
            LOG.info("Открываем %s", url)
            page.goto(url, wait_until="domcontentloaded")
            ensure_session(page, config)
            page.wait_for_timeout(SETTLE_MS)
            if headful:
                LOG.warning(
                    "Окно браузера открыто. Задайте фильтры поиска руками и нажмите "
                    "Search — запросы запишутся. Ждём %s секунд.", SETTLE_MS * 5 // 1000,
                )
                page.wait_for_timeout(SETTLE_MS * 5)
            final_url, candidates = _snapshot(page, target)

    ranked = []
    for call in captured:
        score, records_path = score_payload((target / call.body_path).read_text(encoding="utf-8"))
        ranked.append({**call.__dict__, "load_score": score, "records_path": records_path})
    ranked.sort(key=lambda item: item["load_score"], reverse=True)

    summary = {
        "probed_at": stamp,
        "requested_url": url,
        "final_url": final_url,
        "json_calls": ranked,
        "row_selector_candidates": candidates,
    }
    (target / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    LOG.info("Записано в %s: %s JSON-ответ(ов), %s кандидат(ов) в строки",
             target, len(captured), len(candidates))
    for item in ranked[:3]:
        if item["load_score"]:
            LOG.info(
                "Похоже на выдачу грузов: %s %s → %s (records_path=%r)",
                item["method"], item["url"][:120], item["body_path"], item["records_path"],
            )
    if ranked and not ranked[0]["load_score"]:
        LOG.warning(
            "Запроса со списком грузов не видно. Убедитесь, что нажали Search, "
            "пока команда слушала вкладку."
        )
    return target


def _snapshot(page, target: Path) -> tuple[str, list[dict[str, Any]]]:
    """HTML, скриншот и кандидаты в селекторы строк — по текущему состоянию вкладки."""
    (target / "page.html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(target / "page.png"), full_page=True)
    return page.url, page.evaluate(CANDIDATE_ROWS_JS)

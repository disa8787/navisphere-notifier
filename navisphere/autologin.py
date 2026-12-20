"""Автовход: вход кончился, а браузер сам подставил сохранённый пароль — бот нажимает «Войти».

Включается отдельно для каждой биржи (по умолчанию выключен). Границы жёсткие:

* Бот не знает пароля и не вводит его. Значения полей не читаются: только «заполнено ли».
* Капча и код — всегда за человеком: увидев их, бот ничего не нажимает.
* Неверный пароль может заблокировать рабочий аккаунт. Поэтому не больше одной попытки в
  15 минут, а после трёх неудачных подряд автовход на этой бирже молчит, пока она снова не
  прочитается (`signed_in`). Счёт хранится в файле: ни время, ни перезапуск его не сбрасывают.
* Браузер не подставил пароль (25.11 у Arrive так и не вошли) — бот обновляет страницу входа,
  не чаще раза в 5 минут: сохранённый пароль браузер подставляет при загрузке. Это не попытка
  входа — счёт неудач не трогает.
* Смотрим только на видимое. 30.11 у Echo (Auth0) на странице email было скрытое поле пароля:
  бот принял «Продолжить» за попытку входа, а на настоящей странице пароля 15 минут «ждал».
  Теперь email и пароль проходятся за одну попытку: «Продолжить», затем сразу «Войти».
* 2.12 у CH вход не нажимался: у CH 7 вкладок, бот смотрел первую (поиск грузов), а поле
  города с подсказкой «Zip code» принимал за поле кода. Теперь вкладку входа выбирает
  `pick_tab` (где форма входа на экране), поле кода при видимом пароле не считается, «Войти»
  берётся из той же формы, что и пароль (нет формы — Enter в поле). Вкладка без формы входа
  (вход кончился, а страница старая) обновляется — сайт сам уводит на вход. Между попытками
  пароля — 5 минут.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

LOG = logging.getLogger(__name__)

STATE_NAME = "autologin.json"
ATTEMPT_EVERY_SECONDS = 5 * 60
# Первая страница входа (только email): сама пароль не отправляет, можно почаще.
IDENTIFIER_EVERY_SECONDS = 300
MAX_FAILED_ATTEMPTS = 3
# Поле пароля пустое — обновить страницу, чтобы браузер подставил сохранённый, не чаще этого.
RELOAD_EVERY_SECONDS = 5 * 60
# Нажали «Продолжить» столько раз, а страницы с паролем нет — дальше зовём человека.
MAX_FIRST_STEPS = 3
PRESS_WAIT_MS = 4_000
# После обновления страницы — подождать, пока браузер подставит пароль.
RELOAD_SETTLE_MS = 2_000
# Только что нажали — страница ещё грузится, человека пока не беспокоим.
PRESS_GRACE_SECONDS = 120

PASSWORD = "input[type='password']"
IDENTIFIER = ("input[name='identifier'], input[name='username'], input[name='email'], "
              "input[type='email'], input[autocomplete='username']")
REMEMBER = "input[name='rememberMe'], input[name='remember'], input[name='remember_me']"
SUBMIT = "button[type='submit'], input[type='submit']"

PRESSED, FIRST_STEP, NOT_FILLED, WAITING, TOO_SOON, GAVE_UP, BLOCKED = (
    "pressed", "first-step", "not-filled", "waiting", "too-soon", "gave-up", "blocked")
# Чем кончилось — и нужно ли теперь звать человека.
HANDLED = {PRESSED, FIRST_STEP, WAITING}

# Заполнено ли поле: сам браузер (даже пока странице значение не показывает) или человеком.
# Значение наружу не уходит — только да или нет.
FILLED_JS = """(field) => field.value.length > 0 || field.matches(':autofill')"""


def attempt(page, source, state_path: Path, tell, *, now: float | None = None) -> str:
    """Одна попытка входа на открытой странице. Возвращает, чем кончилось."""
    moment = time.time() if now is None else now
    slug = source.slug
    site = source.name or slug
    record = dict(_load(state_path).get(slug) or {})
    if (int(record.get("fails") or 0) >= MAX_FAILED_ATTEMPTS
            or int(record.get("steps") or 0) >= MAX_FIRST_STEPS):
        return GAVE_UP
    if _blocked(page, source):
        return BLOCKED
    if _present(page, PASSWORD):
        return _password_step(page, site, slug, state_path, tell, moment)
    if not _present(page, IDENTIFIER):
        return _no_form(page, site, slug, state_path, moment)

    outcome = _first_step(page, site, slug, state_path, moment)
    if outcome != FIRST_STEP:
        return outcome
    # Следом открылась страница пароля (Auth0 у Echo) — жмём «Войти» сразу, а не через цикл.
    if _blocked(page, source):
        return BLOCKED
    if not _present(page, PASSWORD):
        return FIRST_STEP
    if not _filled(page, PASSWORD):
        page.wait_for_timeout(RELOAD_SETTLE_MS)     # браузер подставляет пароль при загрузке
        if not _filled(page, PASSWORD):
            return FIRST_STEP
    return _password_step(page, site, slug, state_path, tell, moment)


def pick_tab(pages):
    """Из вкладок биржи — та, где на экране форма входа (пароль или email). Нет такой — None."""
    for page in pages:
        if _present(page, PASSWORD) or _present(page, IDENTIFIER):
            return page
    return None


def describe(page) -> str:
    """Что видно на странице входа — для журнала. Значений полей здесь нет, только да/нет."""
    def state(selector: str) -> str:
        if not _present(page, selector):
            return "нет"
        return "заполнен" if _filled(page, selector) else "пустой"

    try:
        url = str(page.url or "").split("?")[0][:80]
    except Exception:  # noqa: BLE001 — вкладку могли закрыть
        url = ""
    return (f"{url}: пароль — {state(PASSWORD)}, email — {state(IDENTIFIER)}, "
            f"кнопка — {'есть' if _present(page, SUBMIT) else 'нет'}")


def _no_form(page, site: str, slug: str, state_path: Path, moment: float) -> str:
    """Формы входа на вкладке нет: вход кончился, а страница старая — обновляем её, сайт сам
    уведёт на вход (не чаще раза в 5 минут; это не попытка входа)."""
    state = _load(state_path)
    record = dict(state.get(slug) or {})
    if moment - float(record.get("reload_at") or 0) < RELOAD_EVERY_SECONDS:
        return NOT_FILLED
    if not _reload(page, site, "формы входа на вкладке нет — обновил её, сайт уведёт на вход"):
        return NOT_FILLED
    record.update(reload_at=moment)
    _save(state_path, {**state, slug: record})
    return WAITING


def _password_step(page, site: str, slug: str, state_path: Path, tell, moment: float) -> str:
    """Страница пароля: «Войти», если пароль подставил браузер, — не чаще раза в 5 минут."""
    state = _load(state_path)
    record = dict(state.get(slug) or {})
    since = moment - float(record.get("at") or 0)
    if since < PRESS_GRACE_SECONDS:
        return WAITING
    if since < ATTEMPT_EVERY_SECONDS:
        return TOO_SOON                 # нажатие не помогло, а повторять рано — зовём человека
    if not _filled(page, PASSWORD):
        # Сохранённый пароль браузер подставляет при загрузке — обновляем страницу.
        if moment - float(record.get("reload_at") or 0) < RELOAD_EVERY_SECONDS:
            return NOT_FILLED
        if not _reload(page, site, "пароль не подставлен — обновил страницу входа"):
            return NOT_FILLED
        record.update(reload_at=moment)
        _save(state_path, {**state, slug: record})
        return WAITING
    _tick_remember(page)
    if not _press(page, PASSWORD, site):
        return NOT_FILLED
    record.update(at=moment, fails=int(record.get("fails") or 0) + 1, steps=0)
    _save(state_path, {**state, slug: record})
    _tell(tell, f"🔑 {site}: вход кончился — нажал «Войти» с сохранённым паролем.")
    return PRESSED


def _first_step(page, site: str, slug: str, state_path: Path, moment: float) -> str:
    """Страница только с email: «Продолжить» — это ещё не попытка пароля."""
    state = _load(state_path)
    record = dict(state.get(slug) or {})
    since = moment - float(record.get("step_at") or 0)
    if since < PRESS_GRACE_SECONDS:
        return WAITING
    if since < IDENTIFIER_EVERY_SECONDS:
        return TOO_SOON
    if not _filled(page, IDENTIFIER):
        return NOT_FILLED
    if not _press(page, IDENTIFIER, site):
        return NOT_FILLED
    record.update(step_at=moment, steps=int(record.get("steps") or 0) + 1)
    _save(state_path, {**state, slug: record})
    return FIRST_STEP


def signed_in(state_path: Path, slug: str) -> None:
    """Биржа снова читается: неудачи забыты."""
    state = _load(state_path)
    record = state.get(slug) or {}
    if int(record.get("fails") or 0) or int(record.get("steps") or 0):
        _save(state_path, {**state, slug: {**record, "fails": 0, "steps": 0}})


def _blocked(page, source) -> bool:
    """На странице капча или запрос кода — это только для человека."""
    login = source.login
    if _present(page, login.captcha):
        return True
    # Поле пароля на экране — это вход паролем, а не код (у Okta пароль зовётся passcode).
    if not _present(page, login.code_field) or _present(page, PASSWORD):
        return False
    try:
        kind = _shown(page, login.code_field).first.get_attribute("type")
    except Exception as exc:  # noqa: BLE001 — не узнали тип — не рискуем
        LOG.debug("Тип поля не прочитался: %s", exc)
        return True
    return str(kind or "").lower() != "password"


def _shown(page, selector: str):
    """Только видимые: скрытые поля и пустые блоки в разметке человеку не показаны."""
    return page.locator(selector).filter(visible=True)


def _present(page, selector: str) -> bool:
    if not selector:
        return False
    try:
        return _shown(page, selector).first.count() > 0
    except Exception as exc:  # noqa: BLE001 — страницы нет — и поля нет
        LOG.debug("Поле %r не проверилось: %s", selector, exc)
        return False


def _filled(page, selector: str) -> bool:
    try:
        return bool(_shown(page, selector).first.evaluate(FILLED_JS))
    except Exception as exc:  # noqa: BLE001 — не узнали — не нажимаем
        LOG.debug("Заполненность поля не проверилась: %s", exc)
        return False


def _tick_remember(page) -> None:
    """«Оставаться в системе» — чтобы следующий вход понадобился как можно позже."""
    try:
        box = page.locator(REMEMBER).first
        if box.count() > 0 and not box.is_checked():
            box.check(timeout=3_000, force=True)
    except Exception as exc:  # noqa: BLE001 — галочка не обязательна
        LOG.debug("Галочка входа не поставилась: %s", exc)


def _reload(page, site: str, why: str) -> bool:
    try:
        page.reload(timeout=30_000)
        page.wait_for_timeout(RELOAD_SETTLE_MS)
    except Exception as exc:  # noqa: BLE001 — страница могла смениться
        LOG.warning("%s: страница входа не обновилась: %s", site, str(exc).splitlines()[0][:150])
        return False
    LOG.info("%s: %s", site, why)
    return True


def _press(page, field: str, site: str) -> bool:
    """«Войти» той формы, где поле; без формы — видимая кнопка отправки; нет и её — Enter."""
    try:
        button = _form_button(page, field)
        if button is not None:
            button.click(timeout=5_000)
        else:
            _shown(page, field).first.press("Enter", timeout=5_000)
        page.wait_for_timeout(PRESS_WAIT_MS)
    except Exception as exc:  # noqa: BLE001 — страница могла смениться
        LOG.warning("%s: «Войти» не нажалось: %s", site, str(exc).splitlines()[0][:150])
        return False
    LOG.info("%s: нажал «Войти»", site)
    return True


def _form_button(page, field: str):
    try:
        own = (_shown(page, field).first.locator("xpath=ancestor::form[1]")
               .locator(SUBMIT).filter(visible=True))
        if own.count() > 0:
            return own.first
    except Exception as exc:  # noqa: BLE001 — формы нет — ищем кнопку на странице
        LOG.debug("Кнопка формы не нашлась: %s", exc)
    anywhere = _shown(page, SUBMIT)
    return anywhere.first if anywhere.count() > 0 else None


def _tell(tell, text: str) -> None:
    try:
        tell(text)
    except Exception as exc:  # noqa: BLE001 — чат недоступен, вход важнее
        LOG.debug("Про автовход не написали: %s", exc)


def _load(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, state: dict) -> None:
    target = Path(path)
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        LOG.warning("Счёт попыток автовхода не записался: %s", exc)

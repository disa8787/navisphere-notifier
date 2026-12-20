"""Сценарий одного запуска: exe должен объяснять, что не так, а не падать молча."""

import pytest

from navisphere import launcher
from navisphere.config import Config
from navisphere.errors import TelegramError
from navisphere.launcher import (app_root, check_config, check_search, check_telegram,
                                 ensure_browser, open_board_tabs, start)
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

READY_SEARCH = (
    '{"mode":"dom","find_loads_url":"https://x/find-loads","lanes":[{"name":"x"}],'
    '"dom":{"row_selector":"tr","field_selectors":{"a":".a","b":".b"}}}'
)
UNFILLED_SEARCH = '{"mode":"dom","find_loads_url":"FILL_ME","lanes":[{"name":"x"}]}'
MINIMAL_ENV = "TELEGRAM_BOT_TOKEN=1:2\nTELEGRAM_CHAT_ID=42\n"


class RecordingNotifier:
    """Телеграм-заглушка: либо запоминает сообщения, либо падает заданной ошибкой."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.messages: list[str] = []

    def send(self, text: str, **_kwargs: object) -> None:
        if self.error:
            raise self.error
        self.messages.append(text)


# ----------------------------------------------------------------------- окружение

def test_app_root_is_cwd_for_a_normal_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delattr(launcher.sys, "frozen", raising=False)
    assert app_root() == tmp_path


def test_app_root_is_the_exe_folder_when_frozen(tmp_path, monkeypatch):
    """Рядом с exe лежат .env и search.json — не в текущем каталоге консоли."""
    exe = tmp_path / "NavisphereBot.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(exe))

    assert app_root() == tmp_path


# ----------------------------------------------------------------------- проверки

class Wizard:
    """Мастер первого запуска: либо пишет .env, либо человек сдался."""

    def __init__(self, text: str | None) -> None:
        self.text = text
        self.runs = 0

    def write(self, root):
        self.runs += 1
        if self.text is None:
            return None
        target = root / ".env"
        target.write_text(self.text, encoding="utf-8")
        return target


def test_missing_env_starts_the_first_run_wizard(tmp_path):
    """На новом компьютере .env нет — бот сам спрашивает токен, а не падает."""
    wizard = Wizard(MINIMAL_ENV)

    config, step = check_config(tmp_path, wizard=wizard)

    assert wizard.runs == 1
    assert step.ok and config is not None
    assert config.telegram_chat_id == "42"


def test_a_wizard_that_gave_up_is_explained(tmp_path):
    config, step = check_config(tmp_path, wizard=Wizard(None))

    assert config is None
    assert not step.ok
    assert "заново" in step.hint


def test_an_existing_env_skips_the_wizard(tmp_path):
    (tmp_path / ".env").write_text(MINIMAL_ENV, encoding="utf-8")
    wizard = Wizard(MINIMAL_ENV)

    check_config(tmp_path, wizard=wizard)

    assert wizard.runs == 0


def test_incomplete_env_is_explained(tmp_path):
    (tmp_path / ".env").write_text("BROWSER_MODE=attach\n", encoding="utf-8")

    config, step = check_config(tmp_path)

    assert config is None
    assert "TELEGRAM_BOT_TOKEN" in step.hint


def test_valid_env_passes(tmp_path):
    (tmp_path / ".env").write_text(MINIMAL_ENV, encoding="utf-8")

    config, step = check_config(tmp_path)

    assert step.ok
    assert config is not None
    assert "attach" in step.message


def test_unfilled_search_config_is_explained(tmp_path, telegram_env):
    (tmp_path / "search.json").write_text(UNFILLED_SEARCH, encoding="utf-8")

    step = check_search(Config.load(tmp_path))

    assert not step.ok
    assert "find_loads_url" in step.hint


def test_ready_search_config_reports_lanes_per_site(tmp_path, telegram_env):
    (tmp_path / "search.json").write_text(READY_SEARCH, encoding="utf-8")

    step = check_search(Config.load(tmp_path))

    assert step.ok
    assert "1 лейн" in step.message


def test_telegram_chat_not_found_gets_a_recipe():
    step = check_telegram(RecordingNotifier(TelegramError("chat not found")), "42")

    assert not step.ok
    assert "Start" in step.hint


def test_telegram_other_failure_is_reported():
    step = check_telegram(RecordingNotifier(TelegramError("HTTP 401")), "42")

    assert not step.ok
    assert "401" in step.hint


def test_telegram_success_names_the_chat():
    notifier = RecordingNotifier()

    step = check_telegram(notifier, "42")

    assert step.ok
    assert "42" in step.message
    assert notifier.messages


# ----------------------------------------------------------------------- браузер

def test_running_browser_is_reused(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    monkeypatch.setattr(launcher, "launch_chrome",
                        lambda *_a: pytest.fail("Chrome уже открыт, второй раз не нужен"))

    step = ensure_browser(Config.load(tmp_path))

    assert step.ok
    assert "Chrome/152" in step.message


def test_browser_is_launched_when_missing(tmp_path, telegram_env, monkeypatch):
    states = [None, None, {"Browser": "Chrome/152"}]
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: states.pop(0))
    monkeypatch.setattr(launcher, "find_chrome", lambda _path: "C:/chrome.exe")
    launched: list[tuple] = []
    monkeypatch.setattr(launcher, "launch_chrome", lambda *args: launched.append(args))
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)

    step = ensure_browser(Config.load(tmp_path))

    assert step.ok
    assert launched, "Chrome должен быть запущен"


def test_browser_that_never_answers_is_reported(tmp_path, telegram_env, monkeypatch):
    monkeypatch.delenv("CDP_PORT", raising=False)
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: None)
    monkeypatch.setattr(launcher, "find_chrome", lambda _path: "C:/chrome.exe")
    monkeypatch.setattr(launcher, "launch_chrome", lambda *_a: None)
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)
    monkeypatch.setattr(launcher, "CHROME_BOOT_SECONDS", 0)

    step = ensure_browser(Config.load(tmp_path))

    assert not step.ok
    assert "9222" in step.hint


# ----------------------------------------------------------------------- вкладки

def board(name, url_match, url="", enabled=True):
    return SearchConfig(mode="graphql", find_loads_url=url, lanes=(Lane(name="л"),),
                        api=ApiSettings(), dom=DomSettings(), name=name, slug=name.lower(), url_match=url_match, enabled=enabled)


def test_boards_without_a_tab_are_opened_for_sign_in(tmp_path, telegram_env):
    """Новый компьютер: открываем каждую биржу, чтобы войти можно было сразу во все."""
    sites = Sites(sources=(
        board("CH", "navispherecarrier.com", "https://www.navispherecarrier.com/find-loads/single"),
        board("Emerge", "emergemarket.io", "https://app.emergemarket.io/cp/source/spot/open"),
    ))
    opened = []

    names = open_board_tabs(
        Config.load(tmp_path), sites,
        tabs=lambda _port: [{"url": "https://www.navispherecarrier.com/find-loads/single"}],
        open_url=lambda _port, url: opened.append(url) or True)

    assert names == ["Emerge"], "у CH вкладка уже есть — второй не нужно"
    assert opened == ["https://app.emergemarket.io/cp/source/spot/open"]


def test_switched_off_boards_and_boards_without_an_address_are_left_alone(tmp_path,
                                                                           telegram_env):
    sites = Sites(sources=(board("Uber", "uber.com", "https://uber.com/x", enabled=False),
                           board("Пустой", "x.test", "")))

    names = open_board_tabs(Config.load(tmp_path), sites, tabs=lambda _p: [],
                            open_url=lambda *_a: pytest.fail("открывать нечего"))

    assert names == []


# ----------------------------------------------------------------------- сценарий

def test_start_stops_on_the_first_failed_check(tmp_path, capsys):
    assert start(tmp_path, wizard=Wizard(None)) == 2
    assert "ОШИБКА" in capsys.readouterr().out


def test_start_runs_the_loop_when_everything_is_ready(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text(MINIMAL_ENV, encoding="utf-8")
    (tmp_path / "search.json").write_text(READY_SEARCH, encoding="utf-8")
    monkeypatch.setattr(launcher.TelegramNotifier, "send", lambda _s, _t, **_k: None)
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    monkeypatch.setattr(launcher, "open_board_tabs", lambda *_a, **_k: ["Emerge"])
    monkeypatch.setattr(launcher, "run_forever", lambda *_a: 0)

    assert start(tmp_path) == 0
    assert "[5/5]" in capsys.readouterr().out


def test_start_never_waits_for_a_particular_tab(tmp_path, monkeypatch, capsys):
    """Раньше exe 15 минут ждал вкладку CH — на чужом компьютере это выглядело как зависание."""
    (tmp_path / ".env").write_text(MINIMAL_ENV, encoding="utf-8")
    (tmp_path / "search.json").write_text(READY_SEARCH, encoding="utf-8")
    monkeypatch.setattr(launcher.TelegramNotifier, "send", lambda _s, _t, **_k: None)
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    monkeypatch.setattr(launcher, "open_board_tabs", lambda *_a, **_k: [])
    monkeypatch.setattr(launcher, "attached_session",
                        lambda _c: pytest.fail("ждать вкладку не нужно"), raising=False)
    monkeypatch.setattr(launcher, "run_forever", lambda *_a: 0)

    assert start(tmp_path) == 0
    assert "Telegram" in capsys.readouterr().out


def test_short_intervals_are_shown_in_seconds():
    """Раньше 50 секунд показывались как «раз в 0 мин»."""
    from navisphere.launcher import every

    assert every(50) == "раз в 50 сек"
    assert every(300) == "раз в 5 мин"


def test_the_real_wizard_asks_in_the_console(tmp_path, monkeypatch, capsys):
    """Без подмен: вопрос печатается в окне, ответ читается с клавиатуры."""
    answers = iter(["123:abc", ""])     # токен бота; Cloudflare пропускаем
    monkeypatch.setattr("builtins.input", lambda: next(answers))

    class Probe:
        def bot_name(self, token):
            return "MyLoadsBot" if token == "123:abc" else ""

        def chats(self, _token, _offset):
            return [{"update_id": 1, "message": {"chat": {"id": 42}}}]

    monkeypatch.setattr(launcher.FirstRun, "__init__", _with_probe(Probe()))

    config, step = check_config(tmp_path)

    assert step.ok and config.telegram_chat_id == "42"
    out = capsys.readouterr().out
    assert "токен" in out.lower() and "@MyLoadsBot" in out


def _with_probe(probe):
    original = launcher.FirstRun.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **{**kwargs, "telegram": probe})

    return init


def test_a_closed_console_gives_an_empty_answer(monkeypatch):
    def closed():
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)

    assert launcher.ask("Токен: ") == ""


def test_a_board_waiting_on_its_sign_in_page_is_not_opened_again(tmp_path, telegram_env):
    from navisphere.search_config import LoginSettings

    arrive = SearchConfig(mode="graphql", find_loads_url="https://carrier.arrivelogistics.com/x",
                          lanes=(Lane(name="л"),), api=ApiSettings(), dom=DomSettings(),
                          name="Arrive", slug="arrive", url_match="arrivelogistics.com",
                          login=LoginSettings(page_match="arrivelogisticsapp.okta.com"))

    names = open_board_tabs(
        Config.load(tmp_path), Sites(sources=(arrive,)),
        tabs=lambda _p: [{"url": "https://arrivelogisticsapp.okta.com/oauth2/v1/authorize"}],
        open_url=lambda *_a: pytest.fail("вкладка входа уже открыта"))

    assert names == []

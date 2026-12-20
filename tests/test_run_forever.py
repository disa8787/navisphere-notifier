"""Поведение сервиса при сбоях — то, ради чего он вообще под systemd."""

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import FetchError, ManualInterventionRequired, SessionExpired
from navisphere.runner import EXIT_MANUAL_ACTION, PollResult, run_forever
# Ссылка на настоящую паузу: автофикстура ниже подменяет её в модуле, а этот
# тест проверяет именно её поведение.
from navisphere.runner import _wait_between_cycles as real_wait


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)

    def send_all(self, messages):
        collected = list(messages)
        self.messages.extend(collected)
        return len(collected)


@pytest.fixture
def config(tmp_path, telegram_env):
    return Config.load(tmp_path)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    # Пауза между циклами слушает клавиатуру в реальном времени — в тестах её
    # надо убрать целиком, иначе каждый цикл ждёт настоящую минуту.
    monkeypatch.setattr(runner, "_wait_between_cycles", lambda *_args: None)
    monkeypatch.setattr(runner.time, "sleep", lambda _s: None)


def scripted(monkeypatch, outcomes):
    """poll_once, который по очереди отдаёт заданные результаты/исключения."""
    queue = list(outcomes)

    def fake_poll(*_args, **_kwargs):
        if not queue:
            # SystemExit — BaseException, цикл его не глотает: тест не зависнет.
            raise SystemExit("сценарий кончился, а цикл всё крутится")
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(runner, "poll_once", fake_poll)
    return queue


@pytest.mark.parametrize("error", [
    ManualInterventionRequired("Okta просит код из SMS"),
    SessionExpired("сессия истекла"),
])
def test_manual_action_stops_the_service_and_warns(config, monkeypatch, error):
    scripted(monkeypatch, [error])
    notifier = RecordingNotifier()

    code = run_forever(config, search=None, notifier=notifier)

    assert code == EXIT_MANUAL_ACTION, "сервис должен выйти, а не ретраить MFA бесконечно"
    assert len(notifier.messages) == 1
    assert "нужен ручной вход" in notifier.messages[0]


def test_manual_action_message_explains_how_to_recover(config, monkeypatch):
    scripted(monkeypatch, [ManualInterventionRequired("капча")])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert "запустите бота заново" in notifier.messages[0]


def test_transient_fetch_errors_do_not_alert_immediately(config, monkeypatch):
    scripted(monkeypatch, [
        FetchError("таймаут"),
        FetchError("таймаут"),
        ManualInterventionRequired("стоп"),
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    # Два сбоя подряд — ещё не повод будить человека; сигнал только про релогин.
    assert len(notifier.messages) == 1
    assert "нужен ручной вход" in notifier.messages[0]


def test_three_fetch_errors_in_a_row_raise_an_alert(config, monkeypatch):
    scripted(monkeypatch, [
        FetchError("таймаут"), FetchError("таймаут"), FetchError("таймаут"),
        ManualInterventionRequired("стоп"),
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert any("не удаётся получить грузы" in message for message in notifier.messages)


def test_successful_poll_resets_the_failure_counter(config, monkeypatch):
    scripted(monkeypatch, [
        FetchError("раз"), FetchError("два"),
        PollResult(total=3, new=1, sent=1, seeded=False),
        FetchError("три"),
        ManualInterventionRequired("стоп"),
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert not any("не удаётся получить" in message for message in notifier.messages)


def test_unexpected_error_does_not_kill_the_loop(config, monkeypatch):
    scripted(monkeypatch, [
        RuntimeError("что-то пошло не так"),
        PollResult(total=0, new=0, sent=0, seeded=False),
        ManualInterventionRequired("стоп"),
    ])
    notifier = RecordingNotifier()

    assert run_forever(config, None, notifier) == EXIT_MANUAL_ACTION


def test_keyboard_interrupt_exits_cleanly(config, monkeypatch):
    scripted(monkeypatch, [KeyboardInterrupt()])
    assert run_forever(config, None, RecordingNotifier()) == 0


def empty_poll():
    return PollResult(total=0, new=0, sent=0, seeded=False)


def test_long_empty_streak_raises_an_alert(config, monkeypatch):
    """Пустая выдача час подряд — скорее всего сломались селекторы, а не рынок."""
    scripted(monkeypatch, [empty_poll() for _ in range(12)] + [ManualInterventionRequired("стоп")])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert any("выдача пуста" in message for message in notifier.messages)


def test_short_empty_streak_is_silent(config, monkeypatch):
    scripted(monkeypatch, [empty_poll() for _ in range(5)] + [ManualInterventionRequired("стоп")])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert not any("выдача пуста" in message for message in notifier.messages)


def test_a_single_non_empty_poll_resets_the_empty_streak(config, monkeypatch):
    scripted(monkeypatch, [
        *[empty_poll() for _ in range(11)],
        PollResult(total=4, new=1, sent=1, seeded=False),
        *[empty_poll() for _ in range(11)],
        ManualInterventionRequired("стоп"),
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert not any("выдача пуста" in message for message in notifier.messages)


def test_the_pause_listens_to_the_chat(monkeypatch):
    """Во время паузы бот успевает ответить на команды из чата."""
    polled = []

    class Commands:
        def poll(self):
            polled.append(True)

    # Фикстура выше подменяет паузу заглушкой — зовём настоящую.
    monkeypatch.setattr(runner.time, "sleep", lambda _s: None)
    real_wait(0.01, Commands())

    assert polled, "команды должны опрашиваться"




# ------------------------------------------------------------------- пауза

def test_a_paused_bot_reads_but_does_not_send(config, monkeypatch):
    """На паузе цикл идёт как «запомнить без отправки» — после паузы старьё не придёт."""
    from navisphere.pause import pause

    pause(config.seen_store_path.with_name("pause.json"), hours=None)
    seeds = []

    def fake_poll(*_args, seed=False, **_kwargs):
        seeds.append(seed)
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "poll_once", fake_poll)

    run_forever(config, None, RecordingNotifier())

    assert seeds == [True]


def test_the_end_of_a_timed_pause_is_announced(config, monkeypatch):
    from navisphere.pause import is_paused, pause

    path = config.seen_store_path.with_name("pause.json")
    pause(path, hours=1, now=0.0)          # кончилась давным-давно
    seeds = []

    def fake_poll(*_args, seed=False, **_kwargs):
        seeds.append(seed)
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "poll_once", fake_poll)
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert seeds == [False]
    assert not is_paused(path)
    assert any("Пауза закончилась" in text for text in notifier.messages)


# ------------------------------------------- правки из меню без перезапуска

def test_changes_from_the_menu_reach_the_next_cycle(config, monkeypatch):
    """Биржу выключили в меню — следующий цикл уже идёт без неё, без перезапуска."""
    import json

    path = config.search_config_path
    board = {"name": "Arrive", "slug": "arrive", "mode": "graphql",
             "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
             "url_match": "arrivelogistics.com",
             "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
             "lanes": [{"name": "MUN-DAL", "saved_search": "MUN-DAL"}]}
    other = {**board, "name": "Emerge", "slug": "emerge", "url_match": "emergemarket.io"}
    path.write_text(json.dumps({"sources": [board, other]}), encoding="utf-8")
    from navisphere.search_config import Sites

    started_with = Sites.load(path)
    seen = []

    def fake_poll(_config, sites, _notifier, **_kwargs):
        seen.append([source.name for source in sites.sources])
        if len(seen) == 1:
            path.write_text(json.dumps({"sources": [{**board, "enabled": False}, other]}),
                            encoding="utf-8")
            return PollResult(total=1, new=0, sent=0, seeded=False)
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "poll_once", fake_poll)

    run_forever(config, started_with, RecordingNotifier())

    assert seen == [["Arrive", "Emerge"], ["Emerge"]]


def test_a_broken_edit_keeps_the_last_good_config(config, monkeypatch, caplog):
    import json

    path = config.search_config_path
    path.write_text(json.dumps({"sources": [{
        "name": "Arrive", "slug": "arrive", "mode": "graphql",
        "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
        "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
        "lanes": [{"name": "MUN-DAL", "saved_search": "MUN-DAL"}]}]}), encoding="utf-8")
    from navisphere.search_config import Sites

    started_with = Sites.load(path)
    seen = []

    def fake_poll(_config, sites, _notifier, **_kwargs):
        seen.append(sites)
        if len(seen) == 1:
            path.write_text("{сломано", encoding="utf-8")
            return PollResult(total=1, new=0, sent=0, seeded=False)
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "poll_once", fake_poll)

    run_forever(config, started_with, RecordingNotifier())

    assert seen[1].sources[0].name == "Arrive", "сломанный файл не останавливает поиск"
    assert not any(record.levelname == "ERROR" for record in caplog.records),         "это ожидаемая ситуация, а не сбой цикла"


# ------------------------------------------------- Chrome закрылся или завис

@pytest.mark.parametrize("problem", ["unavailable", "stuck"])
def test_a_chrome_problem_does_not_stop_the_bot(config, monkeypatch, problem):
    """Раньше закрытый Chrome останавливал бота насовсем («нужен ручной вход»)."""
    from navisphere.errors import BrowserStuck, BrowserUnavailable

    error = BrowserUnavailable("нет Chrome") if problem == "unavailable" else BrowserStuck("висит")
    treated = []
    monkeypatch.setattr(runner.BrowserDoctor, "treat", lambda self, exc: treated.append(exc))
    scripted(monkeypatch, [error, KeyboardInterrupt()])

    code = run_forever(config, None, RecordingNotifier())

    assert code == 0, "бот дожил до ручной остановки"
    assert treated == [error]


# --------------------------------------------------- отчёт о сбое в чат

class WithFiles(RecordingNotifier):
    def __init__(self):
        super().__init__()
        self.files = []

    def send_document(self, filename, content, caption=""):
        self.files.append((filename, content.decode("utf-8"), caption))


def test_an_unexpected_failure_sends_a_report_once(config, monkeypatch):
    """Вместо скриншота консоли — файл с ошибкой, состоянием и хвостом журнала."""
    scripted(monkeypatch, [RuntimeError("Playwright отвалился"),
                           RuntimeError("Playwright отвалился"), KeyboardInterrupt()])
    notifier = WithFiles()

    run_forever(config, None, notifier)

    assert len(notifier.files) == 1, "одна и та же ошибка — один отчёт, а не каждый цикл"
    name, text, caption = notifier.files[0]
    assert name.endswith(".txt") and "Playwright отвалился" in text
    assert "Playwright отвалился" in caption

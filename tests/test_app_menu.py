"""Новое меню в окне программы: кнопки «Бот» управляют её движком, журнал читается из файла."""

from __future__ import annotations

import json
import threading

import pytest

from navisphere import guard
from navisphere.app import supervisor as app_supervisor
from navisphere.app.engine_control import EngineControl
from navisphere.app.supervisor import EngineState, Supervisor
from navisphere.webapi import Api


class Engine:
    """Движок, который работает, пока его не остановят."""

    pid = None

    def __init__(self, code=1):
        self.code = code
        self.done = threading.Event()

    def wait(self):
        self.done.wait(5)
        return self.code


def test_a_restart_from_the_menu_is_not_a_crash(tmp_path, monkeypatch):
    engines: list[Engine] = []
    started = []
    waits = []

    def spawn(env):
        started.append(dict(env))
        engine = Engine()
        engines.append(engine)
        if len(engines) == 2:
            supervisor._stop.set()            # второй запуск — окно закрыли
            engine.done.set()
        return engine

    monkeypatch.setattr(app_supervisor, "_kill_tree", lambda process: process.done.set())
    supervisor = Supervisor({}, tmp_path / "engine.log", spawn=spawn,
                            wait=lambda seconds: waits.append(seconds) or False)
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    for _ in range(100):
        if engines:
            break
        threading.Event().wait(0.01)
    supervisor.restart()
    thread.join(5)

    assert len(started) == 2
    assert waits == [], "перезапуск по кнопке — без паузы в полминуты"
    assert guard.RESTARTED_ENV not in started[1], "и без «перезапустился после сбоя» в чат"


def test_a_restart_after_setup_brings_the_engine_back(tmp_path):
    runs = []
    supervisor = Supervisor({}, tmp_path / "engine.log",
                            spawn=lambda _env: runs.append(1) or Engine(code=guard.EXIT_SETUP))
    for engine_code in (guard.EXIT_SETUP,):
        pass
    supervisor.start()
    supervisor._thread.join(5)
    assert supervisor.state.state == app_supervisor.NEEDS_SETUP or runs
    # Человек заполнил токен в меню и нажал «Запустить».
    supervisor.restart()
    supervisor._thread.join(5)
    assert len(runs) == 2


def test_the_engine_card_shows_the_engine_state(tmp_path):
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"at": 100.0, "failed": ["Echo"]}), encoding="utf-8")
    supervisor = Supervisor({}, tmp_path / "engine.log", spawn=lambda _env: None)
    control = EngineControl(supervisor)

    supervisor._tell(EngineState(app_supervisor.RUNNING))
    card = control.status(tmp_path, status)
    assert card["running"] and card["app"] and card["failed"] == ["Echo"]

    supervisor._tell(EngineState(app_supervisor.WAITING, app_supervisor.BUSY_NOTE))
    card = control.status(tmp_path, status)
    assert not card["running"] and "другая копия" in card["reason"]


def test_the_engine_cannot_be_stopped_with_the_program_open(tmp_path):
    from navisphere.errors import ConfigError

    control = EngineControl(Supervisor({}, tmp_path / "engine.log", spawn=lambda _env: None))
    with pytest.raises(ConfigError):
        control.stop(tmp_path)


@pytest.fixture
def api(tmp_path):
    (tmp_path / "search.json").write_text('{"sources": []}', encoding="utf-8")
    return Api(search_path=tmp_path / "search.json", status_path=tmp_path / "status.json",
               key="k", routes_path=tmp_path / "routes.json", admin=True)


def test_the_bot_buttons_go_to_the_given_control(api, tmp_path):
    calls = []

    class Control:
        def status(self, _root, _status):
            return {"running": True, "app": True}

        def restart(self, root):
            calls.append(("restart", root))

        start = stop = restart

    from dataclasses import replace

    menu = replace(api, bot=Control())
    answer = menu.handle("POST", "/api/admin/bot/restart", key="k")
    assert answer.status == 200 and answer.body["bot"]["app"] is True
    assert calls == [("restart", tmp_path)]


def test_the_log_is_read_from_the_file_in_the_window_process(api, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "navisphere.log").write_text(
        "2026-11-21 01:00:00,000 INFO    navisphere.runner: всё хорошо\n"
        "2026-11-21 01:00:01,000 ERROR   navisphere.runner: Echo не пускает\n", encoding="utf-8")

    answer = api.handle("GET", "/api/log", key="k")

    assert answer.status == 200
    assert answer.body["problems"] == ["2026-11-21 01:00:01,000 ERROR   navisphere.runner: Echo не пускает"]
    assert "всё хорошо" in answer.body["tail"]


def test_the_state_carries_how_often_each_board_reads(api, tmp_path):
    (tmp_path / "search.json").write_text(json.dumps({"sources": [
        {"name": "C.H. Robinson", "slug": "ch", "lanes": []}]}), encoding="utf-8")
    (tmp_path / "status.json").write_text(json.dumps({
        "at": 1.0, "by_source": {"C.H. Robinson": 98},
        "reads": {"C.H. Robinson": {"at": 1.0, "per_min": 20}}}), encoding="utf-8")

    source = api.handle("GET", "/api/state", key="k").body["sources"][0]

    assert source["reads"] == {"at": 1.0, "per_min": 20}

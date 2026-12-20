"""Туннель наружу: адрес, по которому Telegram открывает меню.

Меню живёт на этом компьютере, а Telegram умеет открывать мини-приложение
только по адресу из интернета. Туннель даёт такой адрес, пока бот работает.
"""

import pytest

from navisphere.tunnel import Tunnel, find_address


# ------------------------------------------------- адрес из вывода программы

@pytest.mark.parametrize("line", [
    "2026-10-14T01:00:00Z INF |  https://funny-words-here.trycloudflare.com  |",
    "https://funny-words-here.trycloudflare.com",
    "INF Your quick Tunnel: https://funny-words-here.trycloudflare.com",
])
def test_the_address_is_picked_out(line):
    assert find_address(line) == "https://funny-words-here.trycloudflare.com"


@pytest.mark.parametrize("line", [
    "INF Thank you for trying Cloudflare Tunnel.",
    "ERR failed to connect",
    "",
])
def test_other_lines_are_not_addresses(line):
    assert find_address(line) == ""


def test_an_http_address_is_ignored():
    """Telegram открывает мини-приложение только по https."""
    assert find_address("http://insecure.trycloudflare.com") == ""


# ------------------------------------------------------------ запуск и стоп

class FakeProcess:
    def __init__(self, lines, alive=True):
        self.lines = list(lines)
        self.terminated = False
        self.killed = False
        self._alive = alive
        self.stdout = self

    def readline(self):
        return self.lines.pop(0) if self.lines else ""

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated = True
        self._alive = False

    def kill(self):
        self.killed = True
        self._alive = False

    def wait(self, timeout=None):
        return 0


def tunnel(process, **kwargs):
    kwargs.setdefault("program", "cloudflared")
    kwargs.setdefault("wait_seconds", 1)
    return Tunnel(port=8765, start=lambda _cmd: process, **kwargs)


def test_the_address_comes_back_from_the_start():
    process = FakeProcess([
        "INF Thank you for trying Cloudflare Tunnel.\n",
        "INF |  https://brave-mountain.trycloudflare.com  |\n",
    ])

    assert tunnel(process).open() == "https://brave-mountain.trycloudflare.com"


def test_silence_means_no_address():
    assert tunnel(FakeProcess([]), wait_seconds=0).open() == ""


def test_a_refusal_is_explained_in_the_log(caplog):
    """trycloudflare отвечает 429 на частые запуски — так и надо написать."""
    process = FakeProcess([
        "INF Requesting new quick Tunnel on trycloudflare.com...\n",
        "quick tunnel provisioning failed with status 429\n",
    ], alive=False)

    with caplog.at_level("WARNING"):
        assert tunnel(process).open() == ""

    text = " ".join(record.getMessage() for record in caplog.records)
    assert "429" in text
    assert "40 с" not in text, "адреса не ждали — программа сама закрылась с отказом"


def test_a_missing_program_is_not_fatal():
    def refuse(_cmd):
        raise FileNotFoundError("cloudflared не установлен")

    assert Tunnel(port=8765, start=refuse, wait_seconds=1).open() == ""


def test_closing_stops_the_program():
    process = FakeProcess(["INF |  https://a.trycloudflare.com  |\n"])
    running = tunnel(process)
    running.open()

    running.close()

    assert process.terminated


def test_closing_twice_is_quiet():
    process = FakeProcess(["INF |  https://a.trycloudflare.com  |\n"])
    running = tunnel(process)
    running.open()

    running.close()
    running.close()


def test_a_stubborn_program_gets_killed():
    class Stubborn(FakeProcess):
        def terminate(self):
            self.terminated = True      # делает вид, что остановился

        def wait(self, timeout=None):
            raise TimeoutError("не отпускает")

    process = Stubborn(["INF |  https://a.trycloudflare.com  |\n"])
    running = tunnel(process)
    running.open()

    running.close()

    assert process.killed


def test_the_command_points_at_our_port():
    seen = {}

    def remember(command):
        seen["command"] = command
        return FakeProcess(["INF |  https://a.trycloudflare.com  |\n"])

    Tunnel(port=9099, start=remember, program="cloudflared", wait_seconds=1).open()

    assert "http://127.0.0.1:9099" in seen["command"]
    assert "--url" in seen["command"]


# -------------------------------------------- где искать саму программу

def test_the_program_is_found_in_the_usual_places(tmp_path, monkeypatch):
    """После установки PATH обновляется не сразу — ищем и по обычным путям."""
    from navisphere import tunnel as module

    installed = tmp_path / "cloudflared" / "cloudflared.exe"
    installed.parent.mkdir()
    installed.write_text("", encoding="utf-8")

    monkeypatch.setattr(module, "beside_app", lambda *_a: ())
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    monkeypatch.setattr(module, "KNOWN_PLACES", (str(installed),))

    assert module.program_path() == str(installed)
    assert module.available() is True


def test_path_wins_when_it_has_the_program(monkeypatch):
    from navisphere import tunnel as module

    monkeypatch.setattr(module, "beside_app", lambda *_a: ())
    monkeypatch.setattr(module.shutil, "which", lambda _name: "/usr/bin/cloudflared")

    assert module.program_path() == "/usr/bin/cloudflared"


def test_nothing_installed_means_no_tunnel(monkeypatch):
    from navisphere import tunnel as module

    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    monkeypatch.setattr(module, "KNOWN_PLACES", ())
    monkeypatch.setattr(module, "beside_app", lambda *_a: ())

    assert module.program_path() == ""
    assert module.available() is False


def test_a_copy_next_to_the_exe_is_used_first(tmp_path, monkeypatch):
    """Папку с ботом переносят на другой компьютер — cloudflared едет в ней же."""
    from navisphere import tunnel as module

    exe = tmp_path / "NavisphereBot.exe"
    exe.write_text("", encoding="utf-8")
    bundled = tmp_path / "cloudflared.exe"
    bundled.write_text("", encoding="utf-8")
    monkeypatch.setattr(module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(module.sys, "executable", str(exe))
    monkeypatch.setattr(module.shutil, "which", lambda _name: "/usr/bin/cloudflared")

    assert module.program_path() == str(bundled)


# ------------------------------------------- туннель может оборваться

def test_a_live_tunnel_is_seen_as_live():
    running = tunnel(FakeProcess(["INF |  https://a.trycloudflare.com  |\n"]))
    running.open()

    assert running.alive() is True


def test_a_dead_tunnel_is_seen_as_dead():
    process = FakeProcess(["INF |  https://a.trycloudflare.com  |\n"])
    running = tunnel(process)
    running.open()
    process._alive = False

    assert running.alive() is False


def test_a_tunnel_that_never_started_is_not_alive():
    assert Tunnel(port=1, start=lambda _c: None, wait_seconds=0).alive() is False


def test_the_keeper_retries_when_the_service_refused():
    """Бесплатный туннель иногда отвечает «слишком много запросов»."""
    from navisphere.tunnel import TunnelKeeper

    attempts = []

    class Refusing:
        def __init__(self):
            self.address = ""

        def alive(self):
            return False

        def open(self):
            attempts.append(True)
            self.address = "" if len(attempts) < 2 else "https://late.trycloudflare.com"
            return self.address

        def close(self):
            pass

    keeper = TunnelKeeper(port=1, retry_seconds=0, make=Refusing)

    assert keeper.ensure(now=0.0) == ""
    assert keeper.ensure(now=1.0) == "https://late.trycloudflare.com"
    assert len(attempts) == 2


def test_the_keeper_waits_between_attempts():
    from navisphere.tunnel import TunnelKeeper

    attempts = []

    class Refusing:
        address = ""

        def alive(self):
            return False

        def open(self):
            attempts.append(True)
            return ""

        def close(self):
            pass

    keeper = TunnelKeeper(port=1, retry_seconds=600, make=Refusing)
    keeper.ensure(now=0.0)
    keeper.ensure(now=60.0)

    assert len(attempts) == 1, "сервис отказал — не долбим его каждую минуту"


def test_a_working_tunnel_is_not_touched():
    from navisphere.tunnel import TunnelKeeper

    class Live:
        address = "https://live.trycloudflare.com"

        def __init__(self):
            self.opened = 0

        def alive(self):
            return self.opened > 0

        def open(self):
            self.opened += 1
            assert self.opened == 1, "живой туннель переоткрывать незачем"
            return self.address

        def close(self):
            pass

    live = Live()
    keeper = TunnelKeeper(port=1, retry_seconds=0, make=lambda: live)
    keeper.ensure(now=0.0)

    assert keeper.ensure(now=100.0) == "https://live.trycloudflare.com"


def test_closing_the_keeper_closes_the_tunnel():
    from navisphere.tunnel import TunnelKeeper

    class Live:
        address = "https://live.trycloudflare.com"

        def __init__(self):
            self.closed = False

        def alive(self):
            return True

        def open(self):
            return self.address

        def close(self):
            self.closed = True

    made = []

    def make():
        tunnel = Live()
        made.append(tunnel)
        return tunnel

    keeper = TunnelKeeper(port=1, retry_seconds=0, make=make)
    keeper.ensure(now=0.0)
    keeper.close()

    assert made[0].closed


def test_the_bot_picks_up_the_address_when_it_appears():
    """Адрес дали не сразу — бот обновляет кнопку, как только он появился."""
    from navisphere import runner

    class Keeper:
        def __init__(self):
            self.address = ""

        def ensure(self):
            self.address = "https://late.trycloudflare.com"
            return self.address

    class Commands:
        public_url = ""
        menu_url = "http://127.0.0.1:8765/?key=k"

    class Notifier:
        button = ""

        def set_menu_button(self, url, text="Меню"):
            self.button = url
            return True

    notifier, commands = Notifier(), Commands()
    runner._watch_tunnel(Keeper(), commands, notifier, key="k", menu_path=None)

    assert commands.public_url == "https://late.trycloudflare.com/?key=k"
    assert notifier.button == commands.public_url


def test_the_bot_does_not_touch_an_unchanged_address():
    from navisphere import runner

    class Keeper:
        address = "https://same.trycloudflare.com"

        def ensure(self):
            return self.address

    class Commands:
        public_url = "https://same.trycloudflare.com/?key=k"
        menu_url = ""

    class Loud:
        def set_menu_button(self, *_args, **_kwargs):
            raise AssertionError("кнопка и так верная")

    runner._watch_tunnel(Keeper(), Commands(), Loud(), key="k", menu_path=None)


def test_without_a_tunnel_the_bot_just_works():
    from navisphere import runner

    runner._watch_tunnel(None, object(), object(), key="k", menu_path=None)


# ---------------------------------------------- туннели прошлых запусков

class Proc:
    def __init__(self, pid, name, cmdline):
        self.info = {"pid": pid, "name": name, "cmdline": cmdline}
        self.killed = False

    def terminate(self):
        self.killed = True


def test_a_tunnel_left_from_a_previous_run_is_stopped(monkeypatch):
    """Окно бота закрыли крестиком — его cloudflared остался жить. При старте гасим."""
    from navisphere import tunnel as module

    ours = Proc(1, "cloudflared.exe",
                ["cloudflared", "tunnel", "--url", "http://127.0.0.1:8765", "--no-autoupdate"])
    other_port = Proc(2, "cloudflared.exe", ["cloudflared", "tunnel", "--url",
                                             "http://127.0.0.1:9999"])
    stranger = Proc(3, "chrome.exe", ["chrome", "http://127.0.0.1:8765"])
    monkeypatch.setattr(module.psutil, "process_iter", lambda _attrs: [ours, other_port, stranger])

    assert module.stop_strays(8765) == 1
    assert ours.killed and not other_port.killed and not stranger.killed

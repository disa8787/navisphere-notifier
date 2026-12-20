"""Первый запуск на новом компьютере: настройки без ручной правки файлов."""

import pytest

from navisphere.setup_wizard import FirstRun, env_text


class FakeTelegram:
    """Telegram: знает один токен и отдаёт сообщение от человека."""

    def __init__(self, good_token="123:abc", updates=None):
        self.good_token = good_token
        self.updates = list(updates if updates is not None else [
            [], [{"update_id": 5, "message": {"text": "/start",
                                               "chat": {"id": 5550001234, "type": "private",
                                                        "first_name": "Dan"}}}]])

    def bot_name(self, token):
        return "MyLoadsBot" if token == self.good_token else ""

    def chats(self, token, offset):
        return self.updates.pop(0) if self.updates else []


def wizard(answers, telegram=None):
    asked, said = [], []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else ""

    return FirstRun(ask=ask, say=said.append, telegram=telegram or FakeTelegram(),
                    wait_seconds=1, pause=lambda _s: None), asked, said


# ------------------------------------------------------------------- токен

def test_a_good_token_and_the_chat_are_found(tmp_path):
    run, _asked, said = wizard(["123:abc"])

    settings = run.collect()

    assert settings == {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "5550001234"}
    assert any("MyLoadsBot" in line for line in said), "человек видит, к какому боту подключились"


def test_a_wrong_token_is_asked_again():
    run, asked, said = wizard(["не токен", "999:bad", "123:abc"])

    settings = run.collect()

    assert settings["TELEGRAM_BOT_TOKEN"] == "123:abc"
    assert len([prompt for prompt in asked if "токен бота" in prompt.lower()]) == 3


def test_giving_up_after_too_many_tries():
    run, _asked, _said = wizard(["плохо"] * 10)

    assert run.collect() is None


def test_silence_in_the_chat_is_explained():
    run, _asked, said = wizard(["123:abc"], telegram=FakeTelegram(updates=[[], [], []]))

    assert run.collect() is None
    assert any("/start" in line for line in said), "подсказываем, что написать боту"


# -------------------------------------------------------------- файл .env

def test_env_text_keeps_the_secrets_and_sane_defaults():
    text = env_text({"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "42"})

    assert "TELEGRAM_BOT_TOKEN=123:abc" in text
    assert "TELEGRAM_CHAT_ID=42" in text
    for line in ("BROWSER_MODE=attach", "CHROME_PROFILE_DIR=",
                 "MENU_PORT=8765", "USE_TUNNEL=1", "NOTIFY_ON_FIRST_RUN=0"):
        assert line in text


def test_the_file_is_written_once(tmp_path):
    run, _asked, _said = wizard(["123:abc"])

    path = run.write(tmp_path)

    assert path == tmp_path / ".env"
    assert "TELEGRAM_CHAT_ID=5550001234" in path.read_text(encoding="utf-8")


def test_an_existing_env_is_never_overwritten(tmp_path):
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=старый\n", encoding="utf-8")
    run, asked, _said = wizard(["123:abc"])

    assert run.write(tmp_path) is None
    assert asked == [], "чужие настройки не трогаем и ничего не спрашиваем"
    assert "старый" in (tmp_path / ".env").read_text(encoding="utf-8")


# ------------------------------------------- постоянный адрес (по желанию)

def test_a_cloudflare_token_can_be_given_on_the_way(tmp_path):
    run, _asked, said = wizard(["123:abc", "cf-token"])
    run.cloudflare = lambda token: token == "cf-token"

    settings = run.collect()

    assert settings["CLOUDFLARE_API_TOKEN"] == "cf-token"
    assert "CLOUDFLARE_API_TOKEN=cf-token" in env_text(settings)


def test_the_cloudflare_step_can_be_skipped(tmp_path):
    run, _asked, _said = wizard(["123:abc", ""])
    run.cloudflare = lambda token: pytest.fail("пропустили — проверять нечего")

    settings = run.collect()

    assert "CLOUDFLARE_API_TOKEN" not in settings
    assert "CLOUDFLARE_API_TOKEN=\n" in env_text(settings), "строка есть — вписать можно позже"


def test_a_wrong_cloudflare_token_is_not_kept(tmp_path):
    run, _asked, said = wizard(["123:abc", "плохой"])
    run.cloudflare = lambda token: False

    settings = run.collect()

    assert "CLOUDFLARE_API_TOKEN" not in settings
    assert any("Cloudflare" in line for line in said)


# ---------------------------------------- профиль Chrome переживает обновления

def test_a_new_install_keeps_chrome_in_a_lasting_place(monkeypatch, tmp_path):
    """Новая версия в другой папке не должна начинать с пустого браузера."""
    from navisphere.setup_wizard import profile_home

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))

    text = env_text({"TELEGRAM_BOT_TOKEN": "1:2", "TELEGRAM_CHAT_ID": "3"})

    assert f"CHROME_PROFILE_DIR={profile_home()}" in text
    assert str(tmp_path / "Local" / "NavisphereBot" / "chrome-profile") == str(profile_home())

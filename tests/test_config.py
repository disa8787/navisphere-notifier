import pytest

from navisphere.config import MIN_POLL_INTERVAL_SECONDS, Config
from navisphere.errors import ConfigError


def test_load_requires_telegram_settings(tmp_path):
    with pytest.raises(ConfigError, match="TELEGRAM_BOT_TOKEN"):
        Config.load(tmp_path)


def test_load_uses_defaults(tmp_path, telegram_env):
    config = Config.load(tmp_path)

    assert config.poll_interval_seconds == 300
    assert config.headful is False
    assert config.notify_on_first_run is False
    assert config.storage_state_path == tmp_path / "storage_state.json"


def test_relative_paths_resolve_against_root(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("SEEN_STORE_PATH", "state/seen.json")
    assert Config.load(tmp_path).seen_store_path == tmp_path / "state" / "seen.json"


def test_absolute_paths_are_respected(tmp_path, telegram_env, monkeypatch):
    absolute = tmp_path / "elsewhere" / "seen.json"
    monkeypatch.setenv("SEEN_STORE_PATH", str(absolute))
    assert Config.load(tmp_path).seen_store_path == absolute


def test_poll_interval_below_floor_is_rejected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", str(MIN_POLL_INTERVAL_SECONDS - 1))
    with pytest.raises(ConfigError, match="меньше минимума"):
        Config.load(tmp_path)


def test_non_numeric_interval_is_rejected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "часто")
    with pytest.raises(ConfigError, match="числом"):
        Config.load(tmp_path)


def test_negative_jitter_is_rejected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_JITTER_SECONDS", "-5")
    with pytest.raises(ConfigError, match="отрицательным"):
        Config.load(tmp_path)


@pytest.mark.parametrize("raw,expected", [("1", True), ("true", True), ("YES", True),
                                          ("0", False), ("no", False), ("", False)])
def test_bool_parsing(tmp_path, telegram_env, monkeypatch, raw, expected):
    monkeypatch.setenv("HEADFUL", raw)
    assert Config.load(tmp_path).headful is expected


def test_require_credentials_reports_missing(tmp_path, telegram_env):
    with pytest.raises(ConfigError, match="NAVISPHERE_USERNAME"):
        Config.load(tmp_path).require_credentials()


def test_require_credentials_passes_when_set(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("NAVISPHERE_USERNAME", "user@example.com")
    monkeypatch.setenv("NAVISPHERE_PASSWORD", "secret")
    Config.load(tmp_path).require_credentials()


def test_secrets_stay_out_of_repr(tmp_path, telegram_env, monkeypatch):
    """repr(config) попадает в трейсбеки — пароль и токен туда не должны."""
    monkeypatch.setenv("NAVISPHERE_USERNAME", "user@example.com")
    monkeypatch.setenv("NAVISPHERE_PASSWORD", "СуперСекрет")

    text = repr(Config.load(tmp_path))

    assert "СуперСекрет" not in text
    assert "user@example.com" not in text
    assert "123:abc" not in text


def test_attach_is_the_default_mode(tmp_path, telegram_env, monkeypatch):
    """По умолчанию бот работает в браузере пользователя, а не поднимает свой."""
    monkeypatch.delenv("CDP_PORT", raising=False)
    config = Config.load(tmp_path)

    assert config.browser_mode == "attach"
    assert config.attached is True
    assert config.cdp_port == 9222
    assert config.reload_before_read is False, "чужую вкладку не перезагружаем без спроса"


def test_own_mode_can_be_selected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("BROWSER_MODE", "own")
    assert Config.load(tmp_path).attached is False


def test_unknown_browser_mode_is_rejected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("BROWSER_MODE", "magic")
    with pytest.raises(ConfigError, match="BROWSER_MODE"):
        Config.load(tmp_path)


def test_chrome_profile_dir_resolves_against_root(tmp_path, telegram_env):
    assert Config.load(tmp_path).chrome_profile_dir == tmp_path / "chrome-profile"


def test_fifty_second_polling_is_allowed(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "50")
    assert Config.load(tmp_path).poll_interval_seconds == 50


def test_below_the_floor_is_still_refused(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "0")
    with pytest.raises(ConfigError, match="меньше минимума"):
        Config.load(tmp_path)


def test_back_to_back_polling_is_allowed(tmp_path, telegram_env, monkeypatch):
    """Цикл за циклом: следующий через секунду после предыдущего."""
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "1")
    assert Config.load(tmp_path).poll_interval_seconds == 1


def test_a_fraction_of_a_second_between_cycles_is_allowed(tmp_path, telegram_env, monkeypatch):
    """Цикл теперь в основном читает Uber — короткая пауза ускоряет именно его."""
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "0.3")
    assert Config.load(tmp_path).poll_interval_seconds == 0.3


def test_contact_only_is_the_default_mode(tmp_path, telegram_env):
    assert Config.load(tmp_path).send_kinds == frozenset({"contact"})


@pytest.mark.parametrize("raw,expected", [
    ("contact", {"contact"}),
    ("chr", {"contact"}),
    ("online", {"online"}),
    ("online_only", {"online"}),
    ("all", {"contact", "online"}),
    ("both", {"contact", "online"}),
    ("contact,online", {"contact", "online"}),
    ("ONLINE", {"online"}),
])
def test_send_kinds_parsing(tmp_path, telegram_env, monkeypatch, raw, expected):
    monkeypatch.setenv("SEND_KINDS", raw)
    assert Config.load(tmp_path).send_kinds == frozenset(expected)


def test_unknown_send_kind_is_rejected_with_the_list(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("SEND_KINDS", "everything")
    with pytest.raises(ConfigError, match="Допустимо"):
        Config.load(tmp_path)


def test_empty_send_kinds_is_rejected(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("SEND_KINDS", ",")
    with pytest.raises(ConfigError, match="не может быть пустым"):
        Config.load(tmp_path)


def test_tests_never_touch_the_real_browser_port(tmp_path, telegram_env):
    """Защита от того, что тест откроет вкладку в браузере пользователя."""
    assert Config.load(tmp_path).cdp_port == 9

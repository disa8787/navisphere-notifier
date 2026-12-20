import pytest

ENV_VARS = (
    "NAVISPHERE_USERNAME", "NAVISPHERE_PASSWORD", "NAVISPHERE_LOGIN_URL",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    "STORAGE_STATE_PATH", "SEEN_STORE_PATH", "SEARCH_CONFIG_PATH",
    "POLL_INTERVAL_SECONDS", "POLL_JITTER_SECONDS", "SEEN_TTL_DAYS",
    "HEADFUL", "NOTIFY_ON_FIRST_RUN", "BROWSER_TIMEOUT_MS",
    "ALERT_COOLDOWN_MINUTES", "LOG_LEVEL", "NAVISPHERE_HOME", "CDP_PORT",
    "LOGIN_WAIT_SECONDS", "MENU_PORT", "USE_TUNNEL", "MINI_APP_URL", "CLOUDFLARE_API_TOKEN",
    "VERCEL_TOKEN", "CHROME_PROFILE_DIR", "GCHAT_PORT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Тесты не должны зависеть от .env разработчика.

    Отдельно уводим отладочный порт в заведомо пустой: иначе код, открывающий
    вкладки, лезет в настоящий браузер пользователя и засоряет его. И не даём
    тестам всерьёз ждать ответа в Telegram: ждать там некого.

    Меню и туннель в тестах не поднимаются: иначе каждый прогон занимал порт
    работающего бота и дёргал настоящий cloudflared, а trycloudflare за частые
    запросы отвечает 429 — и у живого бота пропадала кнопка меню.
    """
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CDP_PORT", "9")
    monkeypatch.setenv("LOGIN_WAIT_SECONDS", "1")
    monkeypatch.setenv("MENU_PORT", "0")
    monkeypatch.setenv("USE_TUNNEL", "0")
    monkeypatch.setenv("GCHAT_PORT", "0")
    # Тесты запускают бота напрямую, без сторожа и рабочего процесса.
    monkeypatch.setenv("NAVISPHERE_NO_GUARD", "1")
    monkeypatch.delenv("NAVISPHERE_RESTARTED", raising=False)
    # Движок в тестах — сам по себе, не внутри окна программы.
    monkeypatch.delenv("NAVISPHERE_APP_BRIDGE", raising=False)
    monkeypatch.delenv("NAVISPHERE_APP_PID", raising=False)
    # Тесты не запускают Chrome через настоящий PowerShell/WMI.
    monkeypatch.setattr("navisphere.browser._launch_outside", lambda _command: False)
    # Биржи не перезапускаются сами и не ждут своего темпа — кроме тестов, которые это проверяют.
    monkeypatch.setattr("navisphere.runner.CHAIN_ENABLED", False)
    monkeypatch.setattr("navisphere.runner.BOARD_GAP_SECONDS", 0.0)
    monkeypatch.setattr("navisphere.runner.LANE_REQUEST_SECONDS", 0.0)
    # Грузы направления сразу в чат — только в тестах, которые это проверяют.
    monkeypatch.setattr("navisphere.runner.EARLY_SEND", False)
    # Память «уже в ленте окна» — своя у каждого теста.
    monkeypatch.setattr("navisphere.runner._FED", {})
    monkeypatch.setattr("navisphere.runner._AUTO_SENT", {})
    # Смена статуса — с первого чтения и без памяти о прошлых тестах (кроме тестов фильтра).
    from navisphere.status_watch import StatusWatch

    monkeypatch.setattr("navisphere.runner.STATUS_WATCH", StatusWatch(confirm_reads=1))
    from navisphere.lane_trouble import LaneTrouble

    monkeypatch.setattr("navisphere.runner.LANE_TROUBLE", LaneTrouble())
    from navisphere.lane_stats import LaneStats

    monkeypatch.setattr("navisphere.runner.LANE_STATS", LaneStats())
    from navisphere.search_watch import SearchWatch

    monkeypatch.setattr("navisphere.runner.SEARCH_WATCH", SearchWatch())
    # Карточки грузов кэшируются на часы — между тестами память чистая.
    from navisphere.cards import CACHE

    CACHE.clear()
    # Где бот жил в прошлый раз — только во временной папке, не в настоящей Windows.
    monkeypatch.setenv("NAVISPHERE_INSTALL_FILE", str(tmp_path / "install-home.json"))
    # Паузы после 429 — у каждого теста свои.
    from navisphere.pacer import PACER

    PACER.clear()
    from navisphere import runner as _runner

    _runner._LAST_COUNTS.clear()
    _runner._INFLIGHT.clear()
    _runner._set_post(None)
    _runner._take_tally()
    _runner._STORE.clear()
    _runner._take_aside_error()
    _runner._LAST_SENT = 0.0
    _runner._TOOK.clear()
    _runner._UBER_CARRIER.clear()
    from navisphere.presence import PRESENCE

    PRESENCE.clear()
    _runner._AUTHS.clear()
    # Подключение к Chrome и драйвер Playwright живут весь сеанс — у тестов свои.
    from navisphere import session as _session

    monkeypatch.setattr(_session, "_BROWSER", None)
    monkeypatch.setattr(_session, "_BROWSER_PING", None)
    monkeypatch.setattr(_session, "_DRIVER", None)
    # Снятые входы, начатые обновления и «сайт не пустил» — тоже свои у каждого теста.
    from navisphere import login_ahead as _login_ahead

    _login_ahead.forget()


@pytest.fixture
def telegram_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100500")

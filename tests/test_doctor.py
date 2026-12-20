"""Chrome бота закрылся или завис — бот лечит его сам и не останавливается."""

import pytest

from navisphere import doctor
from navisphere.config import Config
from navisphere.doctor import BrowserDoctor
from navisphere.errors import BrowserStuck, BrowserUnavailable
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


class Chrome:
    """Chrome бота глазами доктора: вкладки, закрытие, перезапуск."""

    def __init__(self, stuck=(), ours=True, comes_back=True):
        self.stuck = list(stuck)
        self.closed = []
        self.launched = 0
        self.restarted = 0
        self.ours = ours
        self.comes_back = comes_back

    def stuck_tabs(self, _port):
        return list(self.stuck)

    def close_tab(self, _port, target_id):
        self.closed.append(target_id)
        self.stuck = [tab for tab in self.stuck if tab["id"] != target_id]
        return True

    def launch(self):
        self.launched += 1
        return self.comes_back

    def restart(self):
        if not self.ours:
            return False
        self.restarted += 1
        return True


def sites():
    board = SearchConfig(mode="graphql", find_loads_url="https://carrier.arrivelogistics.com/x",
                         lanes=(Lane(name="л"),), api=ApiSettings(), dom=DomSettings(),
                         name="Arrive", slug="arrive", url_match="arrivelogistics.com")
    return Sites(sources=(board,))


@pytest.fixture
def config(tmp_path, telegram_env):
    return Config.load(tmp_path)


def make(config, chrome, notifier=None):
    return BrowserDoctor(config=config, notifier=notifier or Notifier(), sites=sites,
                         stuck_tabs=chrome.stuck_tabs, close_tab=chrome.close_tab,
                         launch=chrome.launch, restart=chrome.restart)


def test_a_closed_chrome_is_opened_again(config):
    chrome = Chrome()
    notifier = Notifier()

    make(config, chrome, notifier).treat(BrowserUnavailable("нет Chrome"))

    assert chrome.launched == 1
    assert any("открыл" in text.lower() for text in notifier.sent)


def test_a_frozen_board_tab_is_closed_first(config):
    frozen = {"id": "T1", "url": "https://carrier.arrivelogistics.com/find-loads",
              "title": "Arrive"}
    chrome = Chrome(stuck=[frozen])

    make(config, chrome).treat(BrowserStuck("висит"))

    assert chrome.closed == ["T1"]
    assert chrome.restarted == 0, "сначала — самое мягкое средство"


def test_a_frozen_foreign_tab_is_not_closed_but_named(config):
    """Чужую вкладку (почта, банк) бот не трогает — только называет её."""
    foreign = {"id": "T9", "url": "https://mail.example.com/", "title": "Почта"}
    chrome = Chrome(stuck=[foreign])
    notifier = Notifier()

    make(config, chrome, notifier).treat(BrowserStuck("висит"))

    assert chrome.closed == []
    assert any("Почта" in text for text in notifier.sent)


def test_when_closing_tabs_did_not_help_chrome_is_restarted(config):
    chrome = Chrome()
    notifier = Notifier()
    patient = make(config, chrome, notifier)

    patient.treat(BrowserStuck("висит"))
    patient.treat(BrowserStuck("всё ещё висит"))

    assert chrome.restarted == 1
    assert any("перезапустил" in text.lower() for text in notifier.sent)


def test_someone_elses_chrome_is_never_restarted(config):
    chrome = Chrome(ours=False)
    notifier = Notifier()
    patient = make(config, chrome, notifier)

    patient.treat(BrowserStuck("висит"))
    patient.treat(BrowserStuck("всё ещё висит"))

    assert chrome.restarted == 0
    assert any("закройте" in text.lower() or "перезапустите" in text.lower()
               for text in notifier.sent)


def test_a_good_cycle_resets_the_treatment(config):
    chrome = Chrome()
    patient = make(config, chrome)

    patient.treat(BrowserStuck("висит"))
    patient.healthy()
    patient.treat(BrowserStuck("снова висит"))

    assert chrome.restarted == 0, "после хорошего цикла лечение начинается с начала"


def test_the_chat_is_not_spammed(config):
    chrome = Chrome(comes_back=False)
    notifier = Notifier()
    patient = make(config, chrome, notifier)

    for _ in range(5):
        patient.treat(BrowserUnavailable("нет Chrome"))

    assert len(notifier.sent) <= 2


def test_a_stuck_cycle_restarts_chrome_at_once(config):
    """Сторож цикла: зависло посреди чтения — перезапускаем Chrome, это обрывает ожидание."""
    chrome = Chrome()
    notifier = Notifier()

    make(config, chrome, notifier).emergency()

    assert chrome.restarted == 1
    assert any("завис" in text for text in notifier.sent)

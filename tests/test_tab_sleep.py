"""Экономия памяти: вкладки, которые давно не смотрели, засыпают — как в Chrome.

Каждая открытая страница биржи в браузере программы — ~185 МБ. Движок читает биржи через
вкладки бирж, а вкладки направлений и обычные нужны только глазам. Поэтому они
загружаются, когда их открыли, и засыпают (страница выгружается, вкладка остаётся в
полосе), когда их долго не открывали. Вкладки бирж не засыпают никогда.

30.11 человек: «вкладки поиска пустые / долго грузятся». Памяти на этом компьютере 64 ГБ, а
вкладки направлений — то, на что он смотрит. Теперь по умолчанию они не засыпают: грузятся
следом за вкладками бирж и освежаются в фоне, пока скрыты, — при нажатии выдача уже на экране.
Усыпление осталось по желанию (`TAB_SLEEP_MINUTES` > 0).
"""

import pytest

from navisphere import env_settings
from navisphere.app import tab_sleep
from navisphere.app.tabs_model import Tab, Tabs

BOARD = Tab(id="b", url="https://ch.test", board="ch")
LANE = Tab(id="l", url="https://ch.test/?lane", lane="ch|Dallas → Mundelein")
PLAIN = Tab(id="p", url="https://news.test")


def test_only_board_tabs_load_at_start():
    tabs = Tabs([BOARD, LANE, PLAIN], active="l")

    assert [tab.id for tab in tab_sleep.wanted_at_start(tabs)] == ["b"]


def test_a_tab_hidden_too_long_falls_asleep():
    asleep = tab_sleep.to_sleep([BOARD, LANE, PLAIN], awake={"b", "l", "p"}, visible="",
                                seen_at={"b": 0.0, "l": 0.0, "p": 500.0}, now=700.0, minutes=10)

    assert asleep == ["l"], "вкладка биржи не засыпает, а обычную смотрели недавно"


def test_the_visible_tab_never_sleeps():
    asleep = tab_sleep.to_sleep([LANE], awake={"l"}, visible="l", seen_at={"l": 0.0},
                                now=10_000.0, minutes=10)

    assert asleep == []


def test_a_sleeping_tab_is_not_put_to_sleep_again():
    asleep = tab_sleep.to_sleep([LANE, PLAIN], awake={"p"}, visible="",
                                seen_at={"l": 0.0, "p": 0.0}, now=10_000.0, minutes=10)

    assert asleep == ["p"]


def test_a_tab_never_seen_waits_for_its_turn():
    """Только что созданную вкладку (без отметки) сразу не усыпляем."""
    asleep = tab_sleep.to_sleep([PLAIN], awake={"p"}, visible="", seen_at={}, now=10_000.0,
                                minutes=10)

    assert asleep == []


def test_zero_minutes_means_never():
    asleep = tab_sleep.to_sleep([LANE], awake={"l"}, visible="", seen_at={"l": 0.0},
                                now=10_000.0, minutes=0)

    assert asleep == []


@pytest.mark.parametrize("raw, minutes", [(None, 0), ("", 0), ("0", 0), ("30", 30),
                                          ("мусор", 0), ("-5", 0), ("99999", 1440)])
def test_minutes_come_from_the_settings(raw, minutes):
    values = {} if raw is None else {tab_sleep.SETTING: raw}

    assert tab_sleep.sleep_minutes(values) == minutes


def test_the_setting_is_in_the_menu(tmp_path):
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=1:a\n", encoding="utf-8")

    fields = {field["key"]: field for group in env_settings.view(tmp_path)
              for field in group["fields"]}
    assert fields[tab_sleep.SETTING]["value"] in ("", "0")

    env_settings.update(tmp_path, {tab_sleep.SETTING: "25"})
    assert env_settings.read_values(tmp_path)[tab_sleep.SETTING] == "25"
    with pytest.raises(Exception, match="не больше"):
        env_settings.update(tmp_path, {tab_sleep.SETTING: "5000"})


def test_the_tab_strip_shows_which_tabs_sleep():
    tabs = Tabs([BOARD, LANE, PLAIN], active="b")

    state = {item["id"]: item for item in tabs.state(awake={"b", "p"})}

    assert state["l"]["asleep"] is True
    assert state["b"]["asleep"] is False and state["p"]["asleep"] is False
    assert "asleep" not in tabs.state()[0], "без сведений о просыпании — как раньше"


def test_by_default_tabs_do_not_sleep():
    assert tab_sleep.DEFAULT_MINUTES == 0


def test_search_tabs_load_right_after_the_boards_when_they_never_sleep():
    tabs = Tabs([BOARD, LANE, PLAIN], active="b")

    assert [tab.id for tab in tab_sleep.preload(tabs, minutes=0)] == ["l"]
    assert tab_sleep.preload(tabs, minutes=10) == [], "со сном — по нажатию, как раньше"


OTHER = Tab(id="m", url="https://ch.test/?lane2", lane="ch|Miami → Mundelein")


def test_the_stalest_hidden_search_tab_is_refreshed():
    picked = tab_sleep.due_refresh([BOARD, LANE, OTHER, PLAIN], awake={"b", "l", "m", "p"},
                                   visible="", loaded_at={"b": 0.0, "l": 50.0, "m": 10.0,
                                                          "p": 0.0},
                                   now=500.0, every=180)

    assert picked == "m", "вкладку биржи и обычную не трогаем; сначала самую старую"


def test_a_tab_on_screen_or_fresh_or_asleep_is_not_refreshed():
    kwargs = {"now": 500.0, "every": 180}
    assert tab_sleep.due_refresh([LANE], awake={"l"}, visible="l", loaded_at={"l": 0.0},
                                 **kwargs) is None, "человек смотрит — не дёргаем"
    assert tab_sleep.due_refresh([LANE], awake={"l"}, visible="", loaded_at={"l": 400.0},
                                 **kwargs) is None
    assert tab_sleep.due_refresh([LANE], awake=set(), visible="", loaded_at={"l": 0.0},
                                 **kwargs) is None
    assert tab_sleep.due_refresh([LANE], awake={"l"}, visible="", loaded_at={},
                                 **kwargs) is None, "ещё грузится в первый раз"

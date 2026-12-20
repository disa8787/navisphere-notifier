"""Маршруты в чате кнопками: список, карточка, биржи, радиус, пауза, удаление."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from navisphere import lane_chat
from navisphere.inbox import Inbox
from navisphere.lane_chat import CALLBACK_PREFIX, list_screen, press, route_key, route_screen
from navisphere.menu import BotCommands
from navisphere.routes import pending
from navisphere.search_config import Sites

ROUTE = "Dallas, TX → Mundelein, IL"
OTHER = "Houston, TX → Miami, FL"
CH_URL = ("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"
          "&originRadiusMiles=200&destinationCity=Mundelein&destinationRadiusMiles=250")


def ch_lane(name, url=CH_URL):
    return {"name": name, "url": url}


def arrive_lane(name):
    return {"name": name, "max_miles": {"origin": 200, "destination": 250},
            "filter": {"PickupRadius": 4, "DropoffRadius": 5, "CITY": "x"}}


def source(slug, name, lanes, **extra):
    return {"slug": slug, "name": name, "mode": "graphql", "url_match": f"{slug}.test",
            "find_loads_url": f"https://{slug}.test/find",
            "graphql": {"url": f"https://{slug}.test/g", "kind": slug}, "lanes": lanes,
            **extra}


@pytest.fixture
def files(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [
        source("ch", "C.H. Robinson", [ch_lane(ROUTE), ch_lane(OTHER)]),
        source("arrive", "Arrive Logistics", [arrive_lane(ROUTE)]),
        source("echo", "Echo", [{"name": OTHER, "filter": {"originDeadhead": 150,
                                                           "destinationDeadhead": 150}}]),
    ]}, ensure_ascii=False), encoding="utf-8")
    return search, tmp_path / "routes.json"


def lanes_of(search, slug):
    data = json.loads(search.read_text(encoding="utf-8"))
    return next(item for item in data["sources"] if item["slug"] == slug)["lanes"]


def buttons(screen):
    return [button for row in screen.markup["inline_keyboard"] for button in row]


def tap(files, action, name=ROUTE, extra=None):
    data = f"{CALLBACK_PREFIX}{action}:{route_key(name)}" + (f":{extra}" if extra else "")
    return press(*files, data)


# ------------------------------------------------------------------ экраны

def test_the_list_shows_every_route_with_its_boards(files):
    screen = list_screen(*files)

    assert "Маршруты</b> — 2" in screen.text
    assert f"{ROUTE} — CH, Arrive" in screen.text and "200/250 mi" in screen.text
    names = [button["text"] for button in buttons(screen)]
    assert ROUTE in names and OTHER in names and "➕ Добавить маршрут" in names


def test_every_button_fits_telegram_limits(files):
    for screen in (list_screen(*files), route_screen(*files, route_key(ROUTE))):
        for button in buttons(screen):
            assert len(button["callback_data"].encode("utf-8")) <= 64
            assert len(button["text"]) <= 64


def test_the_route_card_shows_where_it_is_searched(files):
    screen = route_screen(*files, route_key(ROUTE))

    assert "✅ CH · ✅ Arrive · ➕ Echo" in screen.text
    assert "откуда 200 mi · куда 250 mi" in screen.text
    assert any(button["text"] == "➕ Echo" for button in buttons(screen))


def test_names_are_escaped_for_telegram_html(files):
    search, routes = files
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"][0]["lanes"].append(ch_lane("A&B <x> → C"))
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    assert "A&amp;B &lt;x&gt; → C" in list_screen(search, routes).text
    assert "A&amp;B &lt;x&gt;" in route_screen(search, routes, route_key("A&B <x> → C")).text


# ------------------------------------------------------------------ биржи

def test_a_board_can_be_taken_off_the_route(files):
    screen = tap(files, "b", extra="arrive")

    assert lanes_of(files[0], "arrive") == []
    assert [lane["name"] for lane in lanes_of(files[0], "ch")] == [ROUTE, OTHER]
    assert "Убрал с Arrive" in screen.note


def test_a_board_is_added_through_the_queue_with_the_same_name(files):
    screen = tap(files, "b", extra="echo")

    [request] = pending(files[1])
    assert request == {"origin": "Dallas, TX", "destination": "Mundelein, IL",
                       "only": ["echo"], "name": ROUTE}
    assert "Ставлю на Echo" in screen.note and "⏳ Ставлю на: Echo" in screen.text


def test_taking_off_the_last_board_asks_to_delete_the_route(files):
    tap(files, "b", name=OTHER, extra="ch")             # осталась одна биржа — Echo
    confirm = tap(files, "b", name=OTHER, extra="echo")

    assert confirm.text.startswith("Удалить")
    assert [lane["name"] for lane in lanes_of(files[0], "echo")] == [OTHER], "без «да» не удаляем"


# ------------------------------------------------------------------ удаление и пауза

def test_a_route_is_deleted_everywhere_after_confirmation(files):
    ask = tap(files, "x")
    assert any(button["text"] == "🗑 Да, удалить" for button in buttons(ask))

    screen = tap(files, "X")

    assert [lane["name"] for lane in lanes_of(files[0], "ch")] == [OTHER]
    assert lanes_of(files[0], "arrive") == []
    assert "Удалил" in screen.note and ROUTE not in screen.text
    assert list((files[0].parent / "backups").glob("search-*.json")), "откат возможен"


def test_the_last_searched_route_is_not_deleted(files):
    tap(files, "X", name=OTHER)
    screen = tap(files, "X")

    assert "последний маршрут" in screen.note
    assert [lane["name"] for lane in lanes_of(files[0], "ch")] == [ROUTE]


def test_a_paused_route_stays_but_is_not_searched(files):
    screen = tap(files, "p")

    assert "На паузе" in screen.note and "⏸ на паузе" in screen.text
    assert all(lane["paused"] for lane in lanes_of(files[0], "ch") if lane["name"] == ROUTE)
    sites = Sites.load(files[0])
    searched = {lane.name for item in sites.sources for lane in item.lanes}
    assert ROUTE not in searched and OTHER in searched
    assert "arrive" not in {item.slug for item in sites.sources}, "биржа без маршрутов — пропуск"


def test_resuming_asks_the_cycle_for_a_first_look(files):
    tap(files, "p")
    screen = tap(files, "p")

    assert "Снова ищу" in screen.note
    assert not any(lane.get("paused") for lane in lanes_of(files[0], "ch"))
    assert {"resume": ROUTE} in pending(files[1])


# ------------------------------------------------------------------ радиус и обратный

def test_the_radius_steps_up_on_every_board(files):
    screen = tap(files, "o", extra="+")

    url = next(lane["url"] for lane in lanes_of(files[0], "ch") if lane["name"] == ROUTE)
    assert parse_qs(urlsplit(url).query)["originRadiusMiles"] == ["250"]
    arrive = lanes_of(files[0], "arrive")[0]
    assert arrive["max_miles"] == {"origin": 250, "destination": 250}
    assert arrive["filter"]["PickupRadius"] == 5, "у Arrive радиус — пункт списка"
    assert "откуда 250 mi" in screen.text


def test_the_reverse_route_is_queued_or_opened(files):
    screen = tap(files, "v")
    assert pending(files[1]) == [{"origin": "Mundelein, IL", "destination": "Dallas, TX"}]
    assert "Mundelein, IL → Dallas, TX" in screen.note

    search, routes = files
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"][0]["lanes"].append(ch_lane("Mundelein, IL → Dallas, TX"))
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    opened = tap(files, "v")

    assert "Обратный уже есть" in opened.note
    assert opened.text.startswith("<b>🧭 Mundelein, IL → Dallas, TX</b>")


def test_a_route_that_is_gone_brings_back_the_list(files):
    screen = press(*files, f"{CALLBACK_PREFIX}r:0123456789")

    assert "уже нет" in screen.note and "Маршруты" in screen.text


# ------------------------------------------------------------------ в чате

class EditingNotifier:
    def __init__(self, updates):
        self.batches = [list(updates)]
        self.sent, self.edited, self.answers = [], [], []

    def send(self, text, **kwargs):
        self.sent.append({"text": text, **kwargs})

    def edit(self, message_id, text, **kwargs):
        self.edited.append({"id": message_id, "text": text, **kwargs})

    def answer_callback(self, query_id, text=""):
        self.answers.append(text)

    def updates_since(self, offset, timeout_seconds=0):
        return self.batches.pop(0) if self.batches else []


def test_a_button_changes_the_same_message(files, tmp_path):
    press_update = {"update_id": 5, "callback_query": {
        "id": "q1", "data": f"{CALLBACK_PREFIX}b:{route_key(ROUTE)}:arrive",
        "message": {"message_id": 77, "chat": {"id": "-100500"}}}}
    notifier = EditingNotifier([press_update])
    bot = BotCommands(inbox=Inbox(notifier), chat_id="-100500", search_path=files[0],
                      status_path=tmp_path / "status.json")

    bot.poll()

    assert notifier.answers == ["Убрал с Arrive"]
    assert notifier.edited[0]["id"] == 77 and "✅ CH · ➕ Arrive" in notifier.edited[0]["text"]
    assert notifier.sent == [], "новое сообщение не нужно"


def test_lanes_command_sends_the_list_with_buttons(files, tmp_path):
    notifier = EditingNotifier([{"update_id": 1, "message": {"text": "/lanes",
                                                             "chat": {"id": "-100500"}}}])
    BotCommands(inbox=Inbox(notifier), chat_id="-100500", search_path=files[0],
                status_path=tmp_path / "status.json").poll()

    assert ROUTE in notifier.sent[0]["text"]
    assert notifier.sent[0]["reply_markup"]["inline_keyboard"]


def test_plain_replies_are_escaped(files, tmp_path):
    notifier = EditingNotifier([{"update_id": 1, "message": {"text": "/add <b>",
                                                             "chat": {"id": "-100500"}}}])
    BotCommands(inbox=Inbox(notifier), chat_id="-100500", search_path=files[0],
                status_path=tmp_path / "status.json").poll()

    assert "<" not in notifier.sent[0]["text"].replace("&lt;", "")


def test_the_route_card_lists_boards_from_settings(files):
    assert [board.short for board in lane_chat.boards_of(
        json.loads(files[0].read_text(encoding="utf-8")))] == ["CH", "Arrive", "Echo"]



# ------------------------------------------------------------------ после ревью

def test_one_end_of_the_radius_leaves_the_other_end_of_each_board(files):
    """«куда ➕» не трогает «откуда» — у каждой биржи остаётся её собственный."""
    search, routes = files
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"][2]["lanes"].append({"name": ROUTE, "filter": {"originDeadhead": 300,
                                                                  "destinationDeadhead": 100}})
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    tap(files, "d", extra="+")

    echo = next(lane for lane in lanes_of(search, "echo") if lane["name"] == ROUTE)
    assert echo["filter"]["originDeadhead"] == 300, "откуда — как было у Echo"
    assert echo["filter"]["destinationDeadhead"] == 300, "куда — общий новый"
    url = next(lane["url"] for lane in lanes_of(search, "ch") if lane["name"] == ROUTE)
    assert parse_qs(urlsplit(url).query)["originRadiusMiles"] == ["200"]


def test_the_last_link_lane_of_a_board_leaves_a_template(files):
    """Убрали с CH последний маршрут — образец поиска CH остаётся, чтобы поставить снова."""
    tap(files, "b", name=OTHER, extra="ch")
    tap(files, "b", extra="ch")

    data = json.loads(files[0].read_text(encoding="utf-8"))
    ch = next(item for item in data["sources"] if item["slug"] == "ch")
    assert ch["lanes"] == [] and ch["lane_template"] == CH_URL


def test_a_whole_state_route_is_not_guessed_into_cities(files):
    search, routes = files
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"][2]["lanes"].append({"name": "Mundelein, IL → TX", "filter": {}})
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    screen = tap(files, "b", name="Mundelein, IL → TX", extra="ch")

    assert "не знаю городов" in screen.note and pending(routes) == []


def test_a_partly_paused_route_still_counts_its_searched_lanes(files):
    """Маршрут на паузе не везде: снять последний ищущийся лейн нельзя."""
    search, routes = files
    data = json.loads(search.read_text(encoding="utf-8"))
    for item in data["sources"]:
        for lane in item["lanes"]:
            lane["paused"] = not (item["slug"] == "ch" and lane["name"] == ROUTE)
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    screen = tap(files, "b", extra="ch")

    assert "последний маршрут" in screen.note
    assert any(lane["name"] == ROUTE for lane in lanes_of(search, "ch"))


def test_only_the_shown_page_is_listed_in_text(files, monkeypatch):
    monkeypatch.setattr(lane_chat, "PAGE_SIZE", 1)

    first = list_screen(*files, page=0)
    second = list_screen(*files, page=1)

    assert ROUTE in first.text and OTHER not in first.text
    assert OTHER in second.text and "2. " in second.text

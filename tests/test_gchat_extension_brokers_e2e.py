"""Расширение держит чаты брокеров наготове и пишет в них сразу — в настоящем Chromium."""

import socket
import threading
import time

import pytest

from fake_gchat import browser_with, wait_in
from navisphere import gchat_extension
from navisphere.gchat import GChatError
from navisphere.gchat_background import BACKGROUND_JS, CHAT_JS
from navisphere.gchat_relay import ExtensionRelay

playwright_api = pytest.importorskip("playwright.sync_api")

KEY = "e2e-key-" + "x" * 24
UBER = "https://chat.google.com/room/UBERuber999"
ECHO = "https://chat.google.com/dm/ECHOecho777"
SLOW = "https://chat.google.com/room/SLOWslow555"
DEAF = "https://chat.google.com/room/DEAFdeaf333"
SWALLOW = "https://chat.google.com/room/SWALLOWswallow1"
WALL = "https://chat.google.com/room/WALLwall1"
BLINK = "https://chat.google.com/room/BLINKblink1"
VANISH = "https://chat.google.com/room/VANISHvanish1"
LOGIN = "https://chat.google.com/room/LOGINlogin1"
LOGIN2 = "https://chat.google.com/room/LOGINlogin2"
OTHER = "https://chat.google.com/room/OTHERother1"
BOUNCE = "https://chat.google.com/room/BOUNCEbounce1"
STRAY = "https://chat.google.com/room/STRAYstray1"
PERSON = "https://chat.google.com/room/PERSONperson1"
FLIP = "https://chat.google.com/room/FLIPflip1"
DRAFT = "https://chat.google.com/room/DRAFTdraft1"
NAMES = {"uber": "Uber Freight", "echo": "Echo"}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def bot(tmp_path):
    """Мост бота и Chromium с расширением. `brokers` — чьи грузы в какой чат."""
    brokers = {}

    def control(message):
        if message["type"] == "assign":
            if message["on"]:
                brokers[message["slug"]] = message["url"]
            else:
                brokers.pop(message["slug"], None)
        return {"channels": [], "chat": "", "text": "номер - d", "recent": [],
                "brokers": [{"slug": slug, "name": name, "url": brokers.get(slug, ""),
                             "key": brokers.get(slug, "").rpartition("/")[2],
                             "own": slug in brokers, "button": slug in brokers}
                            for slug, name in NAMES.items()]}

    relay = ExtensionRelay(port=free_port(), key=KEY, connect_wait=20, answer_wait=40,
                           on_control=control).start()
    relay.brokers = brokers
    try:
        with browser_with(relay, tmp_path, KEY) as context:
            assert wait_in(context, lambda: relay.connected), "расширение не подключилось"
            yield context, relay
    finally:
        relay.close()


def states(relay):
    return {tab["key"]: tab["state"] for tab in relay.tabs}


def chats(context):
    return [page for page in context.pages if "google.com" in page.url]


def press(context, relay, *presses, seconds=30):
    """Нажатия кнопок разом, каждое в своём потоке. Возвращает {текст: ошибка или None}."""
    outcome = {}

    def run(url, text):
        try:
            relay(url, text)
            outcome[text] = None
        except GChatError as exc:
            outcome[text] = str(exc)

    for url, text in presses:
        threading.Thread(target=run, args=(url, text), daemon=True).start()
    assert wait_in(context, lambda: len(outcome) == len(presses), seconds), outcome
    return outcome


def walk(page, url):
    """Щёлкнули другой чат в списке слева: страница та же, меняется только адрес."""
    page.evaluate("(path) => history.pushState({}, '', path)", url.partition("google.com")[2])


def messages(page):
    return page.locator(".msg").all_inner_texts()


def test_names_and_links_of_chats():
    """Имя — из заголовка вкладки. Пока страница грузится, в нём адрес: это не имя."""
    names = {"(3) Mike Smith - Chat": "Mike Smith", "Echo reps - Google Chat": "Echo reps",
             "Google Chat": "", "Chat": "", "Inbox": "",
             "chat.google.com/dm/ECHOecho777": "", "https://chat.google.com/room/AAAAbbbb": "",
             "mail.google.com/mail/u/0/#chat/space/AAAAbbbb": ""}
    links = {"https://chat.google.com/room/AAAAbbbb?cls=7": "https://chat.google.com/room/AAAAbbbb",
             "https://mail.google.com/mail/u/1/#chat/space/AAAAbbbb":
                 "https://chat.google.com/u/1/app/chat/AAAAbbbb",
             "https://mail.google.com/mail/u/0/#chat/dm/AAAAbbbb": "https://chat.google.com/dm/AAAAbbbb",
             "https://example.com/room/AAAAbbbb": ""}
    with playwright_api.sync_playwright() as play:
        try:
            browser = play.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — нет Chromium от Playwright
            pytest.skip(f"Chromium от Playwright недоступен: {exc}")
        page = browser.new_page()
        page.add_script_tag(content=CHAT_JS)
        assert page.evaluate("(all) => all.map(chatTitle)", list(names)) == list(names.values())
        assert page.evaluate("(all) => all.map(chatLink)", list(links)) == list(links.values())
        browser.close()


def test_brokers_chats_are_opened_before_the_button_is_pressed(bot):
    context, relay = bot
    relay.keep_ready([UBER, ECHO])

    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready",
                                                      "ECHOecho777": "ready"}), relay.tabs
    assert wait_in(context, lambda: {tab["title"] for tab in relay.tabs}
                   == {"Mike Uber", "Echo reps"}, 5), relay.tabs

    assert press(context, relay, (UBER, "1 - d"), (ECHO, "2 - d")) == {"1 - d": None,
                                                                       "2 - d": None}
    assert len(chats(context)) == 2, "новых вкладок не открывали"
    by_chat = {page.url.rpartition("/")[2]: messages(page) for page in chats(context)}
    assert by_chat == {"UBERuber999": ["1 - d"], "ECHOecho777": ["2 - d"]}


def test_a_ready_chat_gets_the_number_fast(bot):
    """17.12: из-за пауз «на всякий случай» номер шёл полсекунды."""
    context, relay = bot
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready"})
    page, waits = chats(context)[0], []
    for number in range(5):
        started = time.time()
        assert press(context, relay, (UBER, f"57000{number} - d")) == {f"57000{number} - d": None}
        landed = float(page.locator(".msg").last.get_attribute("data-at")) / 1000
        waits.append(landed - started)

    assert sorted(waits)[2] < 0.25, f"номер шёл {sorted(waits)[2]:.2f} с"
    assert messages(page) == [f"57000{number} - d" for number in range(5)]


def test_a_chat_that_wakes_its_button_slowly_still_gets_one_message(bot):
    context, relay = bot
    relay.keep_ready([SLOW])
    assert wait_in(context, lambda: states(relay) == {"SLOWslow555": "ready"})

    assert press(context, relay, (SLOW, "1 - d")) == {"1 - d": None}

    assert messages(chats(context)[0]) == ["1 - d"]


def test_a_lost_enter_is_pressed_again(bot):
    context, relay = bot
    relay.keep_ready([DEAF])
    assert wait_in(context, lambda: states(relay) == {"DEAFdeaf333": "ready"})

    assert press(context, relay, (DEAF, "1 - d")) == {"1 - d": None}

    assert messages(chats(context)[0]) == ["1 - d"], "ровно одно сообщение"


def open_chat(context, relay, url):
    relay.keep_ready([url])
    assert wait_in(context, lambda: states(relay) == {url.rpartition("/")[2]: "ready"}), relay.tabs
    return chats(context)[0]


def test_a_text_lost_by_the_page_is_typed_again(bot):
    """Google Chat дорисовывал страницу и потерял напечатанное — печатаем ещё раз."""
    context, relay = bot
    page = open_chat(context, relay, SWALLOW)

    assert press(context, relay, (SWALLOW, "1 - d")) == {"1 - d": None}

    assert messages(page) == ["1 - d"], "ушло, и ровно один раз"


def test_a_chat_that_takes_no_text_is_never_called_sent(bot):
    """17.12: пустое поле считалось «ушло», хотя текст в него так и не попал."""
    context, relay = bot
    page = open_chat(context, relay, WALL)

    said = press(context, relay, (WALL, "1 - d"), seconds=10)

    assert "не принял текст" in str(said["1 - d"])
    assert messages(page) == []


def test_a_box_redrawn_after_the_send_is_still_a_send(bot):
    context, relay = bot
    page = open_chat(context, relay, BLINK)

    assert press(context, relay, (BLINK, "1 - d")) == {"1 - d": None}

    assert messages(page) == ["1 - d"]


def test_a_page_gone_right_after_the_send_is_reported_as_unknown(bot):
    context, relay = bot
    page = open_chat(context, relay, VANISH)

    said = press(context, relay, (VANISH, "1 - d"), seconds=15)

    assert "проверьте чат" in str(said["1 - d"])
    assert messages(page) == ["1 - d"], "второй раз не печатали"


def test_when_google_wants_a_sign_in_tabs_do_not_pile_up(bot):
    context, relay = bot
    relay.keep_ready([LOGIN, LOGIN2, UBER])
    assert wait_in(context, lambda: states(relay).get("LOGINlogin1") == "login"), relay.tabs

    for _again in range(3):
        relay.keep_ready([LOGIN, LOGIN2, UBER])
    said = press(context, relay, (LOGIN2, "1 - d"), seconds=10)

    assert "войдите в Google" in said["1 - d"]
    assert len(chats(context)) == 1, "одной страницы входа хватит"


def test_a_chat_of_another_account_is_named_as_such(bot):
    context, relay = bot
    relay.keep_ready([OTHER])

    assert wait_in(context, lambda: states(relay) == {"OTHERother1": "lost"}), relay.tabs
    said = press(context, relay, (OTHER, "1 - d"), seconds=10)
    assert "учётную запись" in said["1 - d"]


@pytest.mark.parametrize("chat, said", [(BOUNCE, "войдите в Google"), (STRAY, "учётную запись")])
def test_a_page_that_leaves_the_chat_by_itself_does_not_breed_tabs(bot, chat, said):
    """Адрес чата уже был, а поля ввода — нет: это Google увёл страницу, а не человек."""
    context, relay = bot
    for _load in range(3):
        relay.keep_ready([chat])
        context.pages[0].wait_for_timeout(700)

    answer = press(context, relay, (chat, "1 - d"), seconds=30)

    assert said in answer["1 - d"]
    assert len(chats(context)) == 1, [page.url for page in chats(context)]


def set_const(monkeypatch, old, new):
    """Другое число в коде расширения — чтобы тест не ждал столько же, сколько человек."""
    assert BACKGROUND_JS.count(old) == 1, old
    monkeypatch.setattr(gchat_extension, "BACKGROUND_JS", BACKGROUND_JS.replace(old, new))


@pytest.fixture
def three_tabs_at_most(monkeypatch):
    set_const(monkeypatch, "const MAX_MADE = 16;", "const MAX_MADE = 3;")


@pytest.fixture
def short_visit(monkeypatch):
    set_const(monkeypatch, "const YOURS_MS = 5000;", "const YOURS_MS = 900;")


def test_tabs_have_a_limit_whatever_the_page_does(three_tabs_at_most, bot):
    context, relay = bot
    relay.keep_ready([FLIP])

    assert wait_in(context, lambda: len(chats(context)) == 3, 25), chats(context)
    context.pages[0].wait_for_timeout(4000)
    said = press(context, relay, (FLIP, "1 - d"), seconds=10)

    assert len(chats(context)) == 3, [page.url for page in chats(context)]
    assert "закройте лишние" in said["1 - d"]


def test_the_number_goes_from_a_background_tab_not_from_the_one_on_the_screen(bot):
    """На экране чат брокера, и вы в нём пишете: текст и курсор — ваши, номер уходит сам."""
    context, relay = bot
    own = context.new_page()
    own.goto(UBER)
    own.locator("[role=textbox]").fill("hi Mike, can you do")
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: len(chats(context)) == 2), "своя вкладка, в фоне"
    back = next(page for page in chats(context) if page is not own)
    back.locator("[role=textbox]").wait_for()

    assert press(context, relay, (UBER, "1 - d"), seconds=10) == {"1 - d": None}

    assert messages(back) == ["1 - d"] and messages(own) == []
    assert own.locator("[role=textbox]").inner_text() == "hi Mike, can you do"


def test_walking_through_chats_never_takes_a_broker_away(bot):
    """Человек ходит по чатам в одной вкладке — чат брокера готов всё это время."""
    context, relay = bot
    own = context.new_page()
    own.goto(UBER)
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: len(chats(context)) == 2)

    for number, chat in enumerate((PERSON, ECHO, UBER, PERSON)):
        walk(own, chat)
        assert press(context, relay, (UBER, f"{number} - d"), seconds=5) == {f"{number} - d": None}

    assert messages(own) == [], "в чужой чат номер не попал"
    assert len(chats(context)) == 2, [page.url for page in chats(context)]


def test_a_brokers_tab_taken_by_the_person_gets_a_twin(short_visit, bot):
    """Вы открыли нашу вкладку и пишете в ней: она ваша, а для номеров рядом такая же."""
    context, relay = bot
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready"}), relay.tabs
    [first] = chats(context)

    first.bring_to_front()
    first.locator("[role=textbox]").fill("hi Mike")
    assert wait_in(context, lambda: len(chats(context)) == 2, 5), "пара к вашей — не дожидаясь груза"
    twin = next(page for page in chats(context) if page is not first)
    twin.locator("[role=textbox]").wait_for()
    assert press(context, relay, (UBER, "1 - d"), seconds=10) == {"1 - d": None}
    assert messages(twin) == ["1 - d"] and messages(first) == []
    assert first.locator("[role=textbox]").inner_text() == "hi Mike"

    for page in (twin, first, twin, first):        # дальше их хватает
        page.bring_to_front()
        page.wait_for_timeout(1200)
        relay.keep_ready([UBER])
    assert len(chats(context)) == 2, [page.url for page in chats(context)]


def test_a_draft_seen_in_every_tab_is_left_alone(bot):
    context, relay = bot
    relay.keep_ready([DRAFT])
    assert wait_in(context, lambda: states(relay) == {"DRAFTdraft1": "ready"}), relay.tabs

    said = press(context, relay, (DRAFT, "1 - d"), seconds=10)
    again = press(context, relay, (DRAFT, "2 - d"), seconds=10)

    assert "ваш текст «hi Mike» — не трогаю" in said["1 - d"] and "не трогаю" in again["2 - d"]
    assert len(chats(context)) == 1, "вкладка за вкладкой тут не помогут"


def test_a_page_that_is_just_switching_chats_is_not_written_to(bot):
    """Адрес уже новый, а на странице ещё прежний чат: номер ушёл бы не тому брокеру."""
    context, relay = bot
    own = context.new_page()
    own.goto(PERSON)
    own.wait_for_timeout(1500)

    walk(own, UBER)
    assert press(context, relay, (UBER, "1 - d"), seconds=15) == {"1 - d": None}

    landed = [(page.locator(".msg").get_attribute("data-chat"), messages(page))
              for page in chats(context) if messages(page)]
    assert landed == [("UBERuber999", ["1 - d"])]


def test_a_chat_the_person_closed_waits_for_the_next_load(short_visit, bot):
    """Открыли вкладку, чтобы закрыть, — новая на её месте не вырастает. Понадобится — откроем."""
    context, relay = bot
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready"}), relay.tabs
    [page] = chats(context)
    page.bring_to_front()
    page.wait_for_timeout(400)
    page.close()
    context.pages[0].wait_for_timeout(2000)

    assert chats(context) == [] and relay.tabs == []


def test_a_closed_chat_is_opened_again_for_the_next_load(bot):
    context, relay = bot
    relay.keep_ready([UBER])
    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready"})
    chats(context)[0].close()
    assert wait_in(context, lambda: relay.tabs == [])

    relay.keep_ready([UBER])                       # пришёл новый груз с кнопкой

    assert wait_in(context, lambda: states(relay) == {"UBERuber999": "ready"})


def test_the_popup_gives_this_chat_to_a_broker(bot):
    context, relay = bot
    chat = context.new_page()
    chat.goto(UBER)
    worker = (context.service_workers or [None])[0] or context.wait_for_event("serviceworker")
    popup = context.new_page()
    chat.bring_to_front()
    popup.goto(f"chrome-extension://{worker.url.split('/')[2]}/popup.html")

    chip = popup.locator("[data-broker=uber]")
    chip.wait_for()
    assert popup.locator("#here-title").inner_text() == "Mike Uber"
    assert chip.get_attribute("aria-pressed") == "false"
    chip.click()
    popup.wait_for_selector("[data-broker=uber][aria-pressed=true]")

    assert relay.brokers == {"uber": UBER}
    popup.locator("[data-broker=uber]").click()
    popup.wait_for_selector("[data-broker=uber][aria-pressed=false]")
    assert relay.brokers == {}

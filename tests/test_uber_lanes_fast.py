"""Uber по направлениям: ответило одно — его грузы сразу в чат, отстало другое — остальных не держит.

Замер 17.12: 18 раз за четыре часа одно медленное направление держало все остальные, всего 203 секунды.
"""

import json
import shutil
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from navisphere import runner, uber_tab
from navisphere.config import Config
from navisphere.errors import FetchError, SessionExpired
from navisphere.search_config import Lane, Sites
from navisphere.uber import fetch_uber_loads
from navisphere.uber_tab import FETCH_STREAM_JS, SILENCE_SECONDS, SlowLane, page_post_many
from tests.test_uber_api import CITY_TO_CITY, CITY_TO_STATE, NOW_MS, OFFER
from tests.test_uber_source import source as uber_source

API = "https://www.uber.com/freight/carriers/fleet/api/"
EMPTY = json.dumps({"status": "success", "data": {"offers": []}})


@pytest.fixture(autouse=True)
def fresh_patience():
    uber_tab.PATIENCE.clear()
    yield
    uber_tab.PATIENCE.clear()


class Box:
    """Объект во вкладке: отдаёт ответы порциями, как скажет тест. Пустая порция — «молчат»."""

    def __init__(self, portions):
        self.portions = list(portions)
        self.waits = []
        self.stopped = self.disposed = False

    def evaluate(self, script, arg=None):
        if "stop" in script:
            self.stopped = True
            return None
        self.waits.append(arg)
        portion = self.portions.pop(0) if self.portions else []
        return portion() if callable(portion) else portion

    def dispose(self):
        self.disposed = True


class Tab:
    url = "https://www.uber.com/freight/carriers/fleet/search-loads"

    def __init__(self, *boxes):
        self.boxes = list(boxes)
        self.asked = []

    def evaluate_handle(self, _script, args):
        self.asked.append([body for _url, body in args[0]])
        return self.boxes.pop(0)


def ok(index, text=EMPTY):
    return [index, 200, text]


# ------------------------------------------------------------ запрос из вкладки

def test_every_answer_is_handed_over_as_soon_as_it_comes():
    box = Box([[ok(1)], [ok(0), ok(2)]])
    came = []

    answers = page_post_many(Tab(box), API, "search", [{"a": 1}, {"b": 2}, {"c": 3}],
                             names=["A", "B", "C"],
                             on_answer=lambda index, answer, more: came.append((index, more)))

    assert came == [(1, True), (0, True), (2, False)], "порядок — как ответил сервер"
    assert [answer["status"] for answer in answers] == ["success"] * 3
    assert box.disposed and not box.stopped


def test_a_lane_that_fell_behind_does_not_hold_the_others():
    box = Box([[ok(0)], []])

    answers = page_post_many(Tab(box), API, "search", [{}, {}], names=["A", "B"])

    assert answers[0]["status"] == "success"
    assert isinstance(answers[1], SlowLane) and isinstance(answers[1], FetchError)
    assert box.stopped and box.disposed, "запрос, которого не дождались, отменён"
    assert box.waits[0] >= 30_000, "первого ответа ждём, сколько ждали раньше"
    assert box.waits[1] == SILENCE_SECONDS * 1000


def test_a_lane_that_is_always_slow_is_still_read():
    """Не дождались — в следующий раз ждём вдвое дольше, а ответило вовремя — снова как обычно."""
    waits = []
    for _ in range(4):
        box = Box([[ok(0)], []])
        page_post_many(Tab(box), API, "search", [{}, {}], names=["A", "B"])
        waits.append(box.waits[1] / 1000)
    assert waits == [4, 8, 16, 30]

    page_post_many(Tab(Box([[ok(0)], [ok(1)]])), API, "search", [{}, {}], names=["A", "B"])
    box = Box([[ok(0)], []])
    page_post_many(Tab(box), API, "search", [{}, {}], names=["A", "B"])
    assert box.waits[1] == SILENCE_SECONDS * 1000


def test_a_slow_but_answering_lane_keeps_its_longer_wait(monkeypatch):
    """Отвечает через шесть секунд после остальных — и дальше ждём с запасом, а не через раз."""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(uber_tab.time, "monotonic", lambda: clock.now)
    uber_tab.PATIENCE.late("B")

    def six_seconds_later():
        clock.now += 6
        return [ok(1)]

    page_post_many(Tab(Box([[ok(0)], six_seconds_later])), API, "search", [{}, {}], names=["A", "B"])

    assert uber_tab.PATIENCE.of(["B"]) == 9


def test_many_lanes_in_turn_are_not_late():
    """Направлений больше, чем запросов за раз: пока ответы идут, отставших нет."""
    box = Box([[ok(index)] for index in range(12)])

    answers = page_post_many(Tab(box), API, "search", [{}] * 12, names=[str(i) for i in range(12)])

    assert not any(isinstance(answer, Exception) for answer in answers)


def test_a_tab_that_went_away_is_a_failed_request():
    def gone():
        raise RuntimeError("Execution context was destroyed\nболее подробно")

    with pytest.raises(FetchError, match="запрос из вкладки не прошёл"):
        page_post_many(Tab(Box([gone])), API, "search", [{}], names=["A"])


def test_a_tab_on_the_sign_in_page_is_not_asked():
    with pytest.raises(SessionExpired):
        page_post_many(SimpleNamespace(url="https://auth.uber.com/v2"), API, "search", [{}])


NODE = r"""
const started = Date.now();
const aborted = [];
globalThis.fetch = (url, init) => new Promise((resolve, reject) => {
  const delay = JSON.parse(init.body).delay;
  init.signal.addEventListener('abort', () => { aborted.push(delay); reject(new DOMException('x', 'AbortError')); });
  if (delay !== null) setTimeout(() => resolve({status: 200, text: async () => 'через ' + delay}), delay);
});
const open = eval('(' + process.argv[2] + ')');
(async () => {
  const box = open([[0, 150, null, 20].map((delay) => ['/x', {delay}]), 'x', 60000, 2]);
  const took = [];
  for (let i = 0; i < 4; i++) {
    const part = await box.take(400);
    took.push({answers: part.map((answer) => answer.slice(0, 2)), ms: Date.now() - started});
    if (!part.length) break;
  }
  box.stop();
  await new Promise((done) => setTimeout(done, 20));
  console.log(JSON.stringify({took, aborted}));
  process.exit(0);
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="нет Node.js")
def test_the_page_gives_answers_one_by_one(tmp_path):
    script = tmp_path / "stream.js"
    script.write_text(NODE, encoding="utf-8")
    done = subprocess.run(["node", str(script), FETCH_STREAM_JS], capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    out = json.loads(done.stdout.strip().splitlines()[-1])

    order = [answer[0] for part in out["took"] for answer in part["answers"]]
    assert order == [0, 1, 3], "по мере ответов; третий запрос завис, а четвёртый прошёл мимо него"
    assert out["took"][0]["ms"] < 120, "первый ответ не ждёт остальных"
    assert out["took"][-1]["answers"] == [], "молчание дольше срока — пустая порция"
    assert out["aborted"] == [None], "зависший запрос отменён"


# ------------------------------------------------------------ грузы направлений

LANES = (Lane(name="A", url=CITY_TO_CITY), Lane(name="B", url=CITY_TO_STATE))
OK = {"status": "success", "data": {"offers": [OFFER]}}


def streaming(*answers):
    """Вкладка отвечает по одному: (направление, ответ)."""
    def post_many(_method, bodies, *, names=(), on_answer=None):
        assert list(names) == [lane.name for lane in LANES]
        found = [None] * len(bodies)
        for left, (index, answer) in zip(range(len(answers) - 1, -1, -1), answers):
            found[index] = answer
            on_answer(index, answer, left > 0)
        return found

    return post_many


def test_loads_of_a_lane_are_given_while_the_others_are_on_their_way():
    early = []

    loads = fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c",
                             post_many=streaming((1, OK), (0, OK)),
                             on_lane=lambda lane, found: early.append((lane.name, len(found))))

    assert early == [("B", 1)], "последнее направление ждать некому — оно уйдёт общим разбором"
    assert [load.lane for load in loads] == ["A", "B"]


def test_a_lane_that_fell_behind_is_not_an_empty_lane(caplog):
    broken = set()
    with caplog.at_level("INFO"):
        loads = fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c", broken=broken,
                                 post_many=streaming((0, OK), (1, SlowLane("отстало"))),
                                 on_lane=lambda *_a: None)

    assert [load.lane for load in loads] == ["A"] and broken == {"B"}
    assert not [record for record in caplog.records if record.levelname == "ERROR"], \
        "спросим снова через секунду — это не сбой"


def test_a_failure_to_send_early_does_not_spoil_the_reading():
    def fails(_lane, _found):
        raise RuntimeError("Telegram")

    loads = fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c",
                             post_many=streaming((1, OK), (0, OK)), on_lane=fails)

    assert len(loads) == 2


# ------------------------------------------------------------ весь путь до чата

class LiveTab:
    """Вкладка Uber: «быстрое» отвечает сразу, «медленное» — когда разрешит тест."""

    url = Tab.url

    def __init__(self, offers):
        self.offers = offers
        self.slow_may_answer = threading.Event()
        self.sent_first = threading.Event()

    def evaluate(self, _script, args):
        return [200, json.dumps({"status": "success", "data": {"carrierInfo": {"carrierUUID": "c"}}})]

    def evaluate_handle(self, _script, _args):
        def slow():
            assert self.sent_first.wait(5), "груз быстрого направления ждал медленное"
            return [ok(1, self._text("slow"))]

        return Box([[ok(0, self._text("fast"))], slow])

    def _text(self, name):
        return json.dumps({"status": "success", "data": {"offers": self.offers.get(name, [])}})


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


def offer(number, weight):
    """Разный вес: одинаковые по сути грузы бот считает одним, выложенным заново."""
    changed = json.loads(json.dumps(OFFER))
    changed["segments"][0]["jobID"] = number
    changed["segments"][0]["weight"] = {"weight": weight}
    changed["offerUUID"] = "offer-" + number
    return changed


def test_a_new_load_reaches_telegram_before_the_slow_lane_answers(config, monkeypatch):
    monkeypatch.setattr(runner, "EARLY_SEND", True)
    tab = LiveTab({"fast": [offer("J-FAST", 11_000)], "slow": [offer("J-SLOW", 22_000)]})
    sent = []

    class Telegram:
        def send(self, text, **_kwargs):
            sent.append(text)
            tab.sent_first.set()

    @contextmanager
    def session(_config, **_kwargs):
        yield SimpleNamespace(pages=[tab]), [tab]

    monkeypatch.setattr(runner, "open_session", session)
    board = uber_source()
    lanes = (Lane(name="быстрое", url=board.lanes[0].url), Lane(name="медленное", url=board.lanes[0].url))

    result = runner.poll_once(config, Sites(sources=(replace(board, lanes=lanes),)), Telegram())

    assert [("J-FAST" in text, "J-SLOW" in text) for text in sent] == [(True, False), (False, True)], \
        "каждый груз — один раз, быстрый раньше"
    assert result.failed == ()

import pytest

from navisphere.errors import FetchError
from navisphere.loads import Load
from navisphere.fetcher import (_flatten, _record_to_load, _records_from, fetch_loads,
                               lane_from_url, safe_url)
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig


# ----------------------------------------------------------------- вспомогательное

class FakeApiResponse:
    def __init__(self, status=200, payload=None, text="", raise_json=False):
        self.status = status
        self._payload = payload
        self._text = text
        self._raise_json = raise_json

    @property
    def ok(self):
        return self.status < 400

    def json(self):
        if self._raise_json:
            raise ValueError("не json")
        return self._payload

    def text(self):
        return self._text


class FakeRequest:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def fetch(self, url, method=None, headers=None, data=None):
        self.calls.append({"url": url, "method": method, "headers": headers, "data": data})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def get(self, url, headers=None, params=None):
        self.calls.append({"url": url, "method": "GET", "params": params})
        return self.response


class FakeContext:
    def __init__(self, response):
        self.request = FakeRequest(response)


def api_search(**overrides):
    api = ApiSettings(
        url="https://example.com/api/search",
        method="POST",
        records_path="data.results",
        field_map={"load_id": "loadNumber", "origin": "origin.city"},
        **overrides,
    )
    return SearchConfig(
        mode="api",
        find_loads_url="https://example.com/find-loads",
        lanes=(Lane(name="Dallas, TX", filters={"origin": "Dallas"}),),
        api=api,
        dom=DomSettings(),
    )


# ----------------------------------------------------------------- records / params

def test_records_from_extracts_nested_list():
    payload = {"data": {"results": [{"a": 1}, {"a": 2}]}}
    assert len(_records_from(payload, "data.results")) == 2


def test_records_from_wraps_single_object():
    assert len(_records_from({"data": {"results": {"a": 1}}}, "data.results")) == 1


def test_records_from_uses_whole_payload_when_path_is_empty():
    assert len(_records_from([{"a": 1}], "")) == 1


def test_records_from_reports_missing_path():
    with pytest.raises(FetchError, match="records_path"):
        _records_from({"data": {}}, "data.results")


def test_flatten_keeps_scalars():
    assert _flatten({"radius": 150, "origin": "Dallas"}) == {"radius": "150", "origin": "Dallas"}


def test_flatten_refuses_to_silently_drop_list_filters():
    """equipment=["Van","Reefer"] в GET молча выпал бы — и поиск расширился бы на всё."""
    with pytest.raises(FetchError, match="equipment"):
        _flatten({"equipment": ["Van", "Reefer"]})


# ----------------------------------------------------------------- API-режим

def test_api_mode_maps_records_to_loads():
    payload = {"data": {"results": [
        {"loadNumber": "77", "origin": {"city": "Dallas, TX"}},
        {"loadNumber": "78", "origin": {"city": "Fort Worth, TX"}},
    ]}}
    context = FakeContext(FakeApiResponse(payload=payload))

    loads = fetch_loads(page=None, context=context, search=api_search())

    assert [load.load_id for load in loads] == ["77", "78"]
    assert loads[0].lane == "Dallas, TX"


def test_api_mode_merges_lane_filters_into_body():
    context = FakeContext(FakeApiResponse(payload={"data": {"results": []}}))
    search = api_search(body={"page": 1})

    fetch_loads(page=None, context=context, search=search)

    assert context.request.calls[0]["data"] == {"page": 1, "origin": "Dallas"}


def test_api_mode_drops_empty_records():
    payload = {"data": {"results": [{"loadNumber": ""}, {"loadNumber": "5"}]}}
    loads = fetch_loads(None, FakeContext(FakeApiResponse(payload=payload)), api_search())
    assert [load.load_id for load in loads] == ["5"]


@pytest.mark.parametrize("status", [401, 403])
def test_api_mode_reports_expired_session(status):
    context = FakeContext(FakeApiResponse(status=status))
    with pytest.raises(FetchError, match="протухла"):
        fetch_loads(None, context, api_search())


def test_api_mode_reports_server_error():
    context = FakeContext(FakeApiResponse(status=500, text="boom"))
    with pytest.raises(FetchError, match="HTTP 500"):
        fetch_loads(None, context, api_search())


def test_api_mode_reports_non_json_answer():
    context = FakeContext(FakeApiResponse(payload=None, raise_json=True, text="<html>"))
    with pytest.raises(FetchError, match="не JSON"):
        fetch_loads(None, context, api_search())


def test_api_mode_reports_network_failure():
    context = FakeContext(RuntimeError("connection reset"))
    with pytest.raises(FetchError, match="connection reset"):
        fetch_loads(None, context, api_search())


def test_one_broken_lane_does_not_hide_the_other():
    """Сбой одного лейна логируется, но грузы остальных доходят до Telegram."""
    search = api_search()
    good_lane, bad_lane = Lane(name="Dallas"), Lane(name="Ohio")
    search = SearchConfig(
        mode="api", find_loads_url=search.find_loads_url,
        lanes=(bad_lane, good_lane), api=search.api, dom=search.dom,
    )

    class FlakyContext:
        def __init__(self):
            self.request = self
            self.calls = 0

        def fetch(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("таймаут")
            return FakeApiResponse(payload={"data": {"results": [{"loadNumber": "9"}]}})

    loads = fetch_loads(None, FlakyContext(), search)

    assert [load.load_id for load in loads] == ["9"]
    assert loads[0].lane == "Dallas"


# ----------------------------------------------------------------- DOM-режим

def dom_search():
    return SearchConfig(
        mode="dom",
        find_loads_url="https://example.com/find-loads",
        lanes=(Lane(name="Ohio"),),
        api=ApiSettings(),
        dom=DomSettings(
            row_selector='[data-testid="find-loads-result"]',
            link_selector="a",
            field_selectors={"load_id": ".js-load-number", "origin": ".js-load-origin"},
        ),
    )


def test_record_to_load_maps_known_fields():
    record = {
        "load_id": " 567712525 ",
        "origin": "Romeoville, IL, US",
        "destination": "Houston, TX, US",
        "pickup_date": "09/14/2026 10:00 AM",
        "equipment": "Van 48x102x110",
        "weight": "32 152 lbs",
    }

    load = _record_to_load(record, Lane(name="Мой поиск"))

    assert load.load_id == "567712525"
    assert load.origin == "Romeoville, IL, US"
    assert load.weight == "32 152 lbs"
    assert load.lane == "Мой поиск"


def test_record_to_load_ignores_unknown_keys():
    load = _record_to_load({"load_id": "1", "чтото_лишнее": "х"}, Lane(name="L"))
    assert load.load_id == "1"


def test_record_to_load_survives_missing_fields():
    load = _record_to_load({"load_id": "1"}, Lane(name="L"))
    assert load.origin == ""
    assert not load.is_empty()


def test_record_to_load_marks_blank_rows_empty():
    assert _record_to_load({"pickup_date": "09/14"}, Lane(name="L")).is_empty()


def test_safe_url_strips_query_from_error_text():
    """Тексты ошибок уходят в Telegram — query-строка туда попадать не должна."""
    assert safe_url("https://x.com/api/search?token=secret") == "https://x.com/api/search?…"
    assert safe_url("https://x.com/api/search") == "https://x.com/api/search"


def test_error_text_does_not_leak_query_string():
    context = FakeContext(FakeApiResponse(status=500, text="boom"))
    search = api_search()
    search = SearchConfig(
        mode="api", find_loads_url=search.find_loads_url,
        lanes=(Lane(name="Dallas", url="https://x.com/api/search?token=secret"),),
        api=search.api, dom=search.dom,
    )

    with pytest.raises(FetchError) as error:
        fetch_loads(None, context, search)

    assert "token=secret" not in str(error.value)


# ----------------------------------------------------------------- имя лейна из вкладки

def test_lane_name_from_full_filter_url():
    url = ("https://www.navispherecarrier.com/find-loads/single?originCity=Mundelein"
           "&originStateProvinceCode=IL&destinationCity=Dallas"
           "&destinationStateProvinceCode=TX&originRadiusMiles=500")
    assert lane_from_url(url, "запасное").name == "Mundelein, IL → Dallas, TX"


def test_lane_name_when_only_origin_is_set():
    url = "https://x/find-loads/single?originCity=Houston&originStateProvinceCode=TX"
    assert lane_from_url(url, "запасное").name == "Houston, TX → куда угодно"


def test_lane_name_when_only_destination_is_set():
    url = "https://x/find-loads/single?destinationCity=Columbus&destinationStateProvinceCode=OH"
    assert lane_from_url(url, "запасное").name == "куда угодно → Columbus, OH"


def test_lane_name_falls_back_without_filters():
    assert lane_from_url("https://x/find-loads/single", "Вкладка 2").name == "Вкладка 2"


def test_lane_keeps_the_tab_url():
    url = "https://x/find-loads/single?originCity=Dallas"
    assert lane_from_url(url, "з").url == url


# ----------------------------------------------------------------- дорисовка выдачи

class GrowingRows:
    """Локатор, у которого строки появляются постепенно, как в живой выдаче."""

    def __init__(self, counts):
        self.counts = list(counts)
        self.last = self.counts[0]

    def count(self):
        if self.counts:
            self.last = self.counts.pop(0)
        return self.last


class SettlingPage:
    def __init__(self, counts):
        self.rows = GrowingRows(counts)
        self.waits = 0

    def locator(self, _selector):
        return self.rows

    def wait_for_timeout(self, _ms):
        self.waits += 1


def test_reader_waits_until_the_row_count_stops_growing():
    from navisphere.fetcher import _wait_for_stable_rows

    page = SettlingPage([5, 22, 50, 50])

    assert _wait_for_stable_rows(page, "tr") == 50


def test_reader_does_not_wait_when_the_page_is_already_complete():
    from navisphere.fetcher import _wait_for_stable_rows

    page = SettlingPage([50, 50])

    assert _wait_for_stable_rows(page, "tr") == 50
    assert page.waits == 1, "одна пауза на сверку, не больше"


def test_reader_gives_up_on_a_page_that_never_settles(caplog):
    from navisphere.fetcher import _wait_for_stable_rows

    page = SettlingPage(list(range(1, 200)))

    result = _wait_for_stable_rows(page, "tr")

    assert result > 0
    assert any("не устоялась" in record.message for record in caplog.records)


# ----------------------------------------------------------------- отбор по типу

def contact(load_id="1"):
    return Load(load_id=load_id, booking="Contact CHR")


def online(load_id="2"):
    return Load(load_id=load_id, tag="Online only")


def test_contact_mode_keeps_only_contact_loads():
    from navisphere.fetcher import _keep_kinds

    kept = _keep_kinds([contact("1"), online("2"), contact("3")],
                       frozenset({"contact"}), Lane(name="Лейн"))

    assert [load.load_id for load in kept] == ["1", "3"]


def test_online_mode_keeps_only_exchange_loads():
    from navisphere.fetcher import _keep_kinds

    kept = _keep_kinds([contact("1"), online("2")], frozenset({"online"}), Lane(name="Лейн"))

    assert [load.load_id for load in kept] == ["2"]


def test_both_kinds_pass_when_mode_allows_both():
    from navisphere.fetcher import _keep_kinds

    kept = _keep_kinds([contact("1"), online("2")],
                       frozenset({"contact", "online"}), Lane(name="Лейн"))

    assert len(kept) == 2


def test_unknown_kind_is_never_dropped(caplog):
    """Если портал поменяет разметку, лучше прислать без метки, чем потерять груз."""
    from navisphere.fetcher import _keep_kinds

    strange = Load(load_id="9", booking="Book it now")

    with caplog.at_level("WARNING"):
        kept = _keep_kinds([strange], frozenset({"contact"}), Lane(name="Лейн"))

    assert [load.load_id for load in kept] == ["9"]
    assert any("не распознан" in record.message for record in caplog.records)


def test_without_a_mode_everything_passes():
    from navisphere.fetcher import _keep_kinds

    assert len(_keep_kinds([contact(), online()], None, Lane(name="Лейн"))) == 2


def test_skipped_count_is_reported(caplog):
    from navisphere.fetcher import _keep_kinds

    with caplog.at_level("INFO"):
        _keep_kinds([online()], frozenset({"contact"}), Lane(name="Лейн"))

    assert any("отсеяно 1" in record.getMessage() for record in caplog.records)


# ----------------------------------------------------------------- подпись лейна

def test_lane_signature_ignores_extra_parameters():
    from navisphere.fetcher import lane_signature

    base = "https://x/find-loads/single?originCity=Dallas&originStateProvinceCode=TX"
    extended = base + "&pickupStart=2026-09-14T00%3A00%3A00&weightMax=29999"

    assert lane_signature(base) == lane_signature(extended)


def test_lane_signature_separates_opposite_directions():
    from navisphere.fetcher import lane_signature

    there = ("https://x/?originCity=Dallas&originStateProvinceCode=TX"
             "&destinationCity=Mundelein&destinationStateProvinceCode=IL")
    back = ("https://x/?originCity=Mundelein&originStateProvinceCode=IL"
            "&destinationCity=Dallas&destinationStateProvinceCode=TX")

    assert lane_signature(there) != lane_signature(back)


def test_lane_signature_ignores_case():
    from navisphere.fetcher import lane_signature

    assert lane_signature("https://x/?originCity=DALLAS") == \
           lane_signature("https://x/?originCity=dallas")


def test_hash_is_stripped_from_the_load_number():
    """Uber показывает номер как «# 2049670266» — в ключе решётка не нужна."""
    load = _record_to_load({"load_id": "# 2049670266"}, Lane(name="Лейн"))

    assert load.load_id == "2049670266"
    assert load.key.endswith("id:2049670266")


def test_link_loses_its_query_tail():
    from navisphere.fetcher import _trim_link

    url = ("https://www.uber.com/freight/carriers/fleet/offer-details/f4e61ee7"
           "?ep=" + "x" * 900 + "&s=ssl")

    assert _trim_link(url) == (
        "https://www.uber.com/freight/carriers/fleet/offer-details/f4e61ee7")


def test_empty_link_stays_empty():
    from navisphere.fetcher import _trim_link

    assert _trim_link("") == ""


# ------------------------------------------------- счётчик найденного на странице

class CountingPage:
    """Страница со счётчиком «Loads N» и строками, оставшимися от прошлого поиска."""

    def __init__(self, counter_text, row_counts):
        self.counter_text = counter_text
        self.row_counts = list(row_counts)
        self.waits = 0

    def locator(self, _selector):
        page = self

        class Counter:
            @property
            def first(self):
                return self

            def count(self):
                return 1

            def inner_text(self, timeout=None):
                return page.counter_text

        return Counter()

    def evaluate(self, _js, _arg=None):
        return self.row_counts[min(self.waits, len(self.row_counts) - 1)]

    def wait_for_timeout(self, _ms):
        self.waits += 1


def counting_dom(count_selector=".tab-selected"):
    return DomSettings(row_selector="tr", exclude_within=".rec",
                       field_selectors={"a": ".a"}, count_selector=count_selector)


def test_zero_on_the_page_means_zero_loads():
    """Uber оставляет в DOM строки прошлого поиска — доверять надо счётчику."""
    from navisphere.fetcher import _wait_for_expected_rows

    page = CountingPage("Loads 0", [29, 29, 29])

    assert _wait_for_expected_rows(page, counting_dom()) == 0
    assert page.waits == 0, "ждать нечего, когда страница говорит «ноль»"


def test_waits_until_rows_match_the_counter():
    from navisphere.fetcher import _wait_for_expected_rows

    page = CountingPage("Loads 18", [29, 5, 18])

    assert _wait_for_expected_rows(page, counting_dom()) == 18


def test_without_a_counter_falls_back_to_stability():
    from navisphere.fetcher import _wait_for_expected_rows

    page = CountingPage("что-то без числа", [7, 7])

    assert _wait_for_expected_rows(page, counting_dom(count_selector="")) == 7


def test_counter_text_is_parsed_from_any_wording():
    from navisphere.fetcher import _expected_count

    assert _expected_count(CountingPage("Loads 0", [0]), ".t") == 0
    assert _expected_count(CountingPage("Грузы 12", [0]), ".t") == 12
    assert _expected_count(CountingPage("без числа", [0]), ".t") is None


class ButtonPage:
    """Страница с кнопкой поиска заданного состояния."""

    def __init__(self, enabled=True, visible=True):
        self.enabled = enabled
        self.visible = visible
        self.clicked = False
        self.waited = False

    def locator(self, _selector):
        page = self

        class Button:
            @property
            def first(self):
                return self

            def wait_for(self, state=None, timeout=None):
                if not page.visible:
                    raise RuntimeError("кнопки нет")

            def is_enabled(self):
                return page.enabled

            def click(self, timeout=None):
                page.clicked = True

        return Button()

    def wait_for_timeout(self, _ms):
        self.waited = True


def test_search_button_is_clicked_when_active():
    from navisphere.fetcher import _run_search

    page = ButtonPage(enabled=True)
    _run_search(page, DomSettings(search_button="button", search_wait_ms=10))

    assert page.clicked is True


def test_disabled_search_button_is_left_alone():
    """Emerge гасит SEARCH, пока фильтры не трогали — кликать бессмысленно."""
    from navisphere.fetcher import _run_search

    page = ButtonPage(enabled=False)
    _run_search(page, DomSettings(search_button="button", search_wait_ms=10))

    assert page.clicked is False
    assert page.waited is False


def test_missing_search_button_does_not_break_the_read(caplog):
    from navisphere.fetcher import _run_search

    page = ButtonPage(visible=False)
    with caplog.at_level("WARNING"):
        _run_search(page, DomSettings(search_button="button"))

    assert page.clicked is False


def test_source_without_a_search_button_is_untouched():
    from navisphere.fetcher import _run_search

    page = ButtonPage()
    _run_search(page, DomSettings(search_button=""))

    assert page.clicked is False


def test_load_id_is_taken_from_a_row_attribute():
    """Arrive держит номер в атрибуте строки, а не в тексте."""
    load = _record_to_load({"load_id": "load-row-9609154"}, Lane(name="Лейн"))

    assert load.load_id == "9609154"


def test_letter_id_is_left_as_is():
    """Emerge-номер вида Q114290093 трогать нельзя."""
    assert _record_to_load({"load_id": "Q114290093"}, Lane(name="Л")).load_id == "Q114290093"


def test_plain_number_is_left_as_is():
    assert _record_to_load({"load_id": "567243767"}, Lane(name="Л")).load_id == "567243767"


# ------------------------------------------------- карточка груза (Arrive)

def test_caps_label_is_stripped():
    from navisphere.fetcher import _strip_caps_label

    assert _strip_caps_label("DRIVER REQUIREMENTS Autotracking, Seal Required") == \
        "Autotracking, Seal Required"


def test_caps_label_is_stripped_from_every_part():
    """В одном поле склеены два блока карточки — подпись есть у каждого."""
    from navisphere.fetcher import _strip_caps_label

    value = "DRIVER REQUIREMENTS Autotracking · EQUIPMENT REQUIREMENTS Food Grade"

    assert _strip_caps_label(value) == "Autotracking · Food Grade"


def test_short_uppercase_value_survives():
    """«TL» и «V» — это значения, а не подписи."""
    from navisphere.fetcher import _strip_caps_label

    assert _strip_caps_label("TL") == "TL"
    assert _strip_caps_label("V") == "V"


def test_normal_value_is_untouched():
    from navisphere.fetcher import _strip_caps_label

    assert _strip_caps_label("Grocery Items") == "Grocery Items"
    assert _strip_caps_label("60 Pallets") == "60 Pallets"


class CardPage:
    """Страница, у которой раскрытие карточки всегда отдаёт одни и те же поля."""

    def __init__(self):
        self.opened = 0

    def locator(self, _selector):
        page = self

        class Node:
            @property
            def first(self):
                return self

            def locator(self, _sel):
                return self

            def click(self, timeout=None):
                page.opened += 1

        return Node()

    def wait_for_selector(self, _sel, timeout=None, state=None):
        return None

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, _js, _arg=None):
        return {"commodity": "Grocery Items", "pallets": "60 Pallets"}


def expand_settings(**overrides):
    base = {
        "row": '[data-testid="load-row-{load_id}"]',
        "button": '[data-testid="carat"]',
        "panel": '[data-testid="load-details-{load_id}"]',
        "field_selectors": {"commodity": ".c", "pallets": ".p"},
        "wait_ms": 1,
    }
    base.update(overrides)
    return DomSettings(row_selector="tr", field_selectors={"a": ".a"}, expand=base)


def test_card_is_read_only_for_new_loads():
    from navisphere.fetcher import _expand_details

    page = CardPage()
    loads = [Load(load_id="1"), Load(load_id="2"), Load(load_id="3")]

    result = _expand_details(page, expand_settings(), loads,
                             lambda load: load.load_id == "2")

    assert result[0].commodity == "", "старый груз карточкой не трогаем"
    assert result[1].commodity == "Grocery Items"
    assert result[2].commodity == ""


def test_card_limit_protects_the_cycle():
    """Залп новых грузов не должен растянуть цикл на минуты."""
    from navisphere.fetcher import _expand_details

    page = CardPage()
    loads = [Load(load_id=str(i)) for i in range(10)]

    result = _expand_details(page, expand_settings(max_per_cycle=3), loads,
                             lambda _load: True)

    assert sum(1 for load in result if load.commodity) == 3
    assert sum(1 for load in result if not load.commodity) == 7


def test_load_without_number_is_skipped():
    from navisphere.fetcher import _expand_details

    page = CardPage()

    result = _expand_details(page, expand_settings(), [Load(origin="Dallas")],
                             lambda _load: True)

    assert result[0].commodity == ""
    assert page.opened == 0


def test_without_expand_settings_nothing_happens():
    from navisphere.fetcher import _expand_details

    page = CardPage()
    loads = [Load(load_id="1")]

    assert _expand_details(page, DomSettings(), loads, lambda _l: True) == loads


def test_dash_placeholder_counts_as_empty():
    """«- -» на месте ставки — это «цены нет», а не текст."""
    load = _record_to_load({"load_id": "1", "rate": "- -"}, Lane(name="Л"))

    assert load.rate == ""


def test_dashes_do_not_eat_real_values():
    load = _record_to_load({"load_id": "1", "rate": "$2,835.00",
                            "commodity": "Grocery Items"}, Lane(name="Л"))

    assert load.rate == "$2,835.00"
    assert load.commodity == "Grocery Items"

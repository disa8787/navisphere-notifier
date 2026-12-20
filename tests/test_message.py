"""Уведомление о грузе: главное — с одного взгляда, остальное — компактно."""

from datetime import datetime, timezone

from navisphere.loads import Load
from navisphere.message import buttons, format_message

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)

FULL = Load(
    load_id="571619310", origin="Grand Prairie, TX (18 mi)",
    destination="Mooresville, IN (234 mi)", pickup_date="Fri Oct 16, 15:00",
    delivery_date="Mon Oct 19, 19:30", equipment="Van", eq_length="53'", load_type="FTL",
    miles="867", weight="25,200", rate="$2,450", commodity="Paper Rolls",
    pallets="60 Pallets", requirements="Drop Trailer", shipper="Steris",
    booking="Contact CHR", contact="855-222-2931", cargo_value="$100,000",
    posted="2026-10-15T11:55:00+00:00", lane="Dallas, TX → Mundelein, IL",
    source="ch", source_name="C.H. Robinson",
    url="https://www.navispherecarrier.com/find-loads/single?originCity=Dallas",
)


def text_of(load, **kwargs):
    return format_message(load, now=NOW, **kwargs)


# ----------------------------------------------------------- главное сверху

def test_the_board_and_lane_head_the_message():
    first = text_of(FULL).splitlines()[0]

    assert "C.H. Robinson" in first and "Dallas, TX → Mundelein, IL" in first


def test_the_route_is_bold_and_without_deadhead_noise():
    assert "<b>Grand Prairie, TX → Mooresville, IN</b>" in text_of(FULL)


def test_deadheads_get_their_own_line():
    text = text_of(FULL)

    assert "подсыл 18 mi" in text
    assert "234 mi" in text


def test_money_line_has_rate_per_mile_and_miles():
    """Ставка за милю — главное, по чему решают, брать ли груз."""
    line = next(line for line in text_of(FULL).splitlines() if "$2,450" in line)

    assert "$2.83/mi" in line
    assert "867 mi" in line


def test_a_rate_per_mile_from_the_site_wins():
    load = Load(load_id="1", rate="$2,835", rate_per_mile="$3.21 /mi", miles="900")

    assert "$3.21" in text_of(load)


def test_cargo_line_has_commodity_pallets_and_weight():
    line = next(line for line in text_of(FULL).splitlines() if "Paper Rolls" in line)

    assert "60 Pallets" in line and "25,200 lb" in line


def test_how_to_book_is_clear():
    text = text_of(FULL)

    assert "Contact CHR" in text and "855-222-2931" in text


def test_an_online_load_says_so():
    assert "Online only" in text_of(Load(load_id="1", tag="Online only"))


def _local(moment: str) -> str:
    """Время так, как его покажет бот: по часам этого компьютера."""
    from datetime import datetime

    return datetime.fromisoformat(moment.replace("Z", "+00:00")).astimezone().strftime("%H:%M")


def test_posting_time_and_delay_are_shown():
    """«Выложен 14:02 · дошёл за 5 мин» — видно, насколько груз свежий."""
    line = next(line for line in text_of(FULL).splitlines() if line.startswith("⏱"))

    assert f"выложен {_local('2026-10-15T11:55:00+00:00')}" in line
    assert "дошёл за 5 мин" in line


def test_a_fresh_load_says_under_a_minute():
    fresh = Load(load_id="1", posted="2026-10-15T11:59:40+00:00")

    assert "дошёл меньше чем за минуту" in text_of(fresh)


def test_an_old_posting_shows_the_day_and_days():
    old = Load(load_id="1", posted="2026-09-25T20:15:22.91Z")
    line = next(line for line in text_of(old).splitlines() if line.startswith("⏱"))

    assert "дошёл за 19 дн" in line
    assert "Sep 25" in line, "старый груз — с датой, а не только временем"


def test_a_posting_without_a_time_zone_is_not_guessed():
    """Без часового пояса время публикации не знаем — строку не выдумываем."""
    assert "⏱" not in text_of(Load(load_id="1", posted="2026-10-16T00:00:00"))


def test_without_a_posting_time_there_is_no_line():
    """CH и Uber время публикации не сообщают — время прихода видно на самом сообщении."""
    assert "⏱" not in text_of(Load(load_id="1"))


def test_the_load_number_is_easy_to_copy():
    assert "<code>571619310</code>" in text_of(FULL)


def test_a_status_change_is_marked():
    text = text_of(FULL, note="Статус изменился: Online only → Contact CHR")

    assert "♻️" in text and "Статус изменился" in text


def test_empty_fields_leave_no_empty_lines():
    text = text_of(Load(load_id="1", origin="Dallas, TX", destination="Joliet, IL"))

    assert "\n\n\n" not in text
    assert "None" not in text
    assert "$" not in text


def test_html_is_escaped():
    text = text_of(Load(load_id="1", origin="<b>x</b>", commodity="A & B"))

    assert "<b>x</b>" not in text.replace("<b>&lt;b&gt;x", "")
    assert "A &amp; B" in text


# -------------------------------------------------------------------- кнопки

def test_buttons_open_the_load_and_the_route():
    keyboard = buttons(FULL)["inline_keyboard"][0]

    assert keyboard[0]["url"] == FULL.url
    route = keyboard[1]["url"]
    assert route.startswith("https://www.google.com/maps/dir/")
    assert "Grand+Prairie" in route and "Mooresville" in route
    assert "mi" not in route.split("destination=")[1], "подсыл в адрес карты не попадает"


def test_without_a_link_only_the_map_remains():
    keyboard = buttons(Load(load_id="1", origin="Dallas, TX",
                            destination="Joliet, IL"))["inline_keyboard"][0]

    assert len(keyboard) == 1 and "maps" in keyboard[0]["url"]


def test_nothing_to_open_means_no_buttons():
    assert buttons(Load(load_id="1")) is None


# -------------------------------------------------- подсыл и выгодные грузы

def test_the_money_line_counts_the_empty_run_too():
    """$2,450 за 867 mi с подсылом 18 mi → $2.77 за каждую проеханную милю."""
    line = next(line for line in text_of(FULL).splitlines() if "$2,450" in line)

    assert "с подсылом $2.77" in line


def test_a_hot_load_stands_out():
    from dataclasses import replace

    assert text_of(replace(FULL, hot=True)).startswith("🔥")
    assert text_of(FULL).startswith("🆕")

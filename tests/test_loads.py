from navisphere.loads import Load, clean, dig, format_load, from_record


def test_key_prefers_load_id():
    assert Load(load_id="12345", origin="Dallas").key == "id:12345"


def test_key_is_case_insensitive_for_load_id():
    assert Load(load_id="AB12").key == Load(load_id="ab12").key


def test_key_falls_back_to_fingerprint_and_is_stable():
    first = Load(origin="Dallas, TX", destination="Houston, TX", pickup_date="09/12")
    second = Load(origin="Dallas, TX", destination="Houston, TX", pickup_date="09/12")

    assert first.key == second.key
    assert first.key.startswith("fp:")


def test_fingerprint_ignores_fields_that_are_not_identity():
    with_url = Load(origin="Dallas", destination="Houston", url="https://example.com/1")
    without_url = Load(origin="Dallas", destination="Houston")
    assert with_url.key == without_url.key


def test_fingerprint_changes_with_route():
    assert Load(origin="Dallas").key != Load(origin="Houston").key


def test_fingerprint_ignores_whitespace_noise():
    assert Load(origin="  Dallas,   TX ").key == Load(origin="Dallas, TX").key


def test_with_lane_does_not_mutate_original():
    original = Load(load_id="1")
    tagged = original.with_lane("Ohio")

    assert original.lane == ""
    assert tagged.lane == "Ohio"
    assert tagged.load_id == "1"


def test_is_empty_detects_blank_rows():
    assert Load(pickup_date="09/12").is_empty()
    assert not Load(load_id="1").is_empty()


def test_clean_collapses_whitespace():
    assert clean(" Dallas,\n  TX ") == "Dallas, TX"
    assert clean(None) == ""


def test_dig_walks_dicts_and_lists():
    payload = {"data": {"items": [{"city": "Dallas"}]}}
    assert dig(payload, "data.items.0.city") == "Dallas"


def test_dig_returns_none_for_missing_path():
    assert dig({"a": 1}, "a.b.c") is None
    assert dig({"a": [1]}, "a.5") is None


def test_from_record_maps_fields_and_keeps_raw():
    record = {"loadNumber": "998", "origin": {"city": "Dallas, TX"}, "rate": 1850}
    mapping = {"load_id": "loadNumber", "origin": "origin.city", "rate": "rate"}

    load = from_record(record, mapping, lane="Dallas, TX")

    assert load.load_id == "998"
    assert load.origin == "Dallas, TX"
    assert load.rate == "1850"
    assert load.lane == "Dallas, TX"
    assert load.raw == record


def test_from_record_tolerates_missing_paths():
    load = from_record({}, {"load_id": "nope.deep"}, lane="Ohio")
    assert load.load_id == ""
    assert load.is_empty()


def test_format_load_includes_key_facts():
    load = Load(load_id="77", origin="Dallas, TX", destination="Columbus, OH",
                rate="$2,100", lane="Ohio")
    text = format_load(load)

    assert "Ohio" in text
    assert "Dallas, TX → Columbus, OH" in text
    assert "$2,100" in text
    assert "77" in text


def test_format_load_escapes_html():
    text = format_load(Load(origin="<script>alert(1)</script>", load_id="1"))
    assert "<script>" not in text
    assert "&lt;script&gt;" in text


def test_format_load_skips_empty_fields():
    text = format_load(Load(load_id="1", origin="Dallas"))
    assert "Ставка" not in text
    assert "Мили" not in text


def test_fingerprint_ignores_rate_changes():
    """У одного и того же груза ставка гуляет между опросами — это не новый груз."""
    cheap = Load(origin="Dallas", destination="Columbus", pickup_date="09/12", rate="$1,800")
    pricey = Load(origin="Dallas", destination="Columbus", pickup_date="09/12", rate="$2,050")
    assert cheap.key == pricey.key


def test_fingerprint_still_separates_different_pickup_dates():
    assert Load(origin="Dallas", pickup_date="09/12").key != \
           Load(origin="Dallas", pickup_date="09/13").key


def test_commodity_is_shown_in_the_message():
    text = format_load(Load(load_id="1", origin="Dallas", commodity="Стулья офисные"))

    assert "📦 Стулья офисные" in text


def test_message_without_commodity_has_no_empty_line():
    assert "Груз:" not in format_load(Load(load_id="1", origin="Dallas"))


def test_contact_load_is_recognised():
    assert Load(load_id="1", booking="Contact CHR").kind == "contact"


def test_online_load_is_recognised():
    assert Load(load_id="1", tag="Online only").kind == "online"


def test_unknown_markup_gives_no_kind():
    assert Load(load_id="1", booking="Book now").kind == ""
    assert Load(load_id="1").kind == ""


def test_kind_detection_ignores_case_and_spacing():
    assert Load(load_id="1", booking="  contact   chr ").kind == "contact"
    assert Load(load_id="1", tag="ONLINE ONLY").kind == "online"


def test_contact_wins_when_both_markers_are_present():
    """Кнопка «Contact CHR» — более сильный признак, чем биржевой тег."""
    assert Load(load_id="1", booking="Contact CHR", tag="Online only").kind == "contact"


def test_message_carries_the_kind_label():
    assert "Contact CHR" in format_load(Load(load_id="1", booking="Contact CHR"))
    assert "Online only" in format_load(Load(load_id="1", tag="Online only"))


def test_message_without_a_known_kind_has_no_label():
    text = format_load(Load(load_id="1", origin="Dallas"))

    assert "Contact CHR" not in text
    assert "Online only" not in text


def test_kind_is_not_part_of_the_dedup_key():
    """Тип брони — метка для человека, а не признак другого груза."""
    assert Load(load_id="7", booking="Contact CHR").key == Load(load_id="7", tag="Online only").key


def test_rate_shows_price_per_mile_next_to_it():
    text = format_load(Load(load_id="1", rate="$2,835.00", rate_per_mile="$3.21 /mi"))

    money = next(line for line in text.splitlines() if line.startswith("💵"))
    assert "$2,835.00" in money and "$3.21 /mi" in money


def test_rate_alone_is_shown_without_brackets():
    money = next(line for line in format_load(Load(load_id="1", rate="$2,835.00"))
                 .splitlines() if line.startswith("💵"))
    assert "$2,835.00" in money and "(" not in money


def test_price_per_mile_alone_still_shows():
    assert "💵 $3.21 /mi" in format_load(Load(load_id="1", rate_per_mile="$3.21 /mi"))


def test_shipper_is_shown():
    assert "🏭 Del Monte Foods" in format_load(
        Load(load_id="1", shipper="Del Monte Foods"))

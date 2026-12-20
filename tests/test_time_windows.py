"""Время пикапа и доставки целиком: открытое окно — «08:00–15:00», на всех биржах."""

from datetime import datetime

from navisphere.arrive import load_from_record
from navisphere.chapi import load_from_result
from navisphere.search_config import Lane
from navisphere.timewindow import window
from navisphere.uber import _when as uber_when

LANE = Lane(name="Dallas → Mundelein")


def at(text):
    return datetime.fromisoformat(text)


def test_an_open_pickup_shows_the_whole_window():
    assert window(at("2026-11-18T08:00"), at("2026-11-18T15:00")) == "Wed Nov 18, 08:00–15:00"


def test_an_appointment_is_one_time():
    assert window(at("2026-11-18T15:00"), at("2026-11-18T15:00")) == "Wed Nov 18, 15:00"
    assert window(at("2026-11-18T15:00")) == "Wed Nov 18, 15:00"


def test_a_window_past_midnight_names_both_days():
    assert (window(at("2026-11-18T22:00"), at("2026-11-19T06:00"))
            == "Wed Nov 18, 22:00 – Thu Nov 19, 06:00")


def test_a_whole_day_is_just_the_day():
    assert window(at("2026-11-18T00:00"), at("2026-11-18T23:59")) == "Wed Nov 18"
    assert window(at("2026-11-18T00:00")) == "Wed Nov 18"


def test_no_time_is_no_text():
    assert window(None) == ""


def test_ch_open_pickup_is_written_as_a_window():
    load = load_from_result({
        "number": 1,
        "pickupDateRange": {"startDateTime": "2026-11-18T08:00:00",
                            "endDateTime": "2026-11-18T15:00:00"},
        "dropoffDateRange": {"startDateTime": "2026-11-20T09:30:00",
                             "endDateTime": "2026-11-20T09:30:00"},
    }, LANE)

    assert load.pickup_date == "Wed Nov 18, 08:00–15:00"
    assert load.delivery_date == "Fri Nov 20, 09:30"


def test_ch_without_a_window_falls_back_to_the_ready_day():
    load = load_from_result({"number": 1, "readyDateTime": "2026-11-18T00:00:00"}, LANE)

    assert load.pickup_date == "Wed Nov 18"


def test_arrive_window_is_in_the_stop_time_zone():
    load = load_from_record({
        "LoadBoardId": 5,
        "PickupApptEarliest": "2026-11-18T14:00:00Z",      # 08:00 в Чикаго
        "PickupApptLatest": "2026-11-18T21:00:00Z",        # 15:00 в Чикаго
        "PickupLocationIANACode": "America/Chicago",
        "DeliveryApptEarliest": "2026-11-20T15:30:00Z",
        "DeliveryApptLatest": "2026-11-20T15:30:00Z",
        "DeliveryLocationIANACode": "America/Chicago",
    }, LANE)

    assert load.pickup_date == "Wed Nov 18, 08:00–15:00"
    assert load.delivery_date == "Fri Nov 20, 09:30"


def test_uber_window_over_two_days_keeps_its_end():
    start = {"epoch": "2026-11-18T22:00:00-06:00", "timeZone": "America/Chicago"}
    end = {"epoch": "2026-11-19T06:00:00-06:00", "timeZone": "America/Chicago"}

    assert uber_when(start, end) == "Wed Nov 18, 22:00 – Thu Nov 19, 06:00"

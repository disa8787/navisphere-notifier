"""Ранжирование записанных ответов: какой из них — выдача грузов."""

import json

from navisphere.probe import score_payload


def test_load_list_scores_above_zero():
    body = json.dumps({"data": {"results": [
        {"loadNumber": "1", "origin": "Dallas", "destination": "Columbus",
         "pickupDate": "09/12", "equipmentType": "Van"},
        {"loadNumber": "2", "origin": "Houston", "destination": "Memphis",
         "pickupDate": "09/13", "equipmentType": "Reefer"},
    ]}})

    score, path = score_payload(body)

    assert score > 0
    assert path == "data.results"


def test_service_telemetry_scores_zero():
    body = json.dumps({"cards": [{"id": "x", "tp": "short_news", "ar": 1.0}]})
    assert score_payload(body)[0] == 0


def test_non_json_body_is_ignored():
    assert score_payload("<html>не json</html>") == (0, "")


def test_richer_match_wins():
    poor = json.dumps({"items": [{"origin": "Dallas"}]})
    rich = json.dumps({"items": [{"origin": "D", "destination": "C", "rate": 1, "miles": 2}]})

    assert score_payload(rich)[0] > score_payload(poor)[0]


def test_empty_list_is_not_a_candidate():
    assert score_payload(json.dumps({"results": []}))[0] == 0

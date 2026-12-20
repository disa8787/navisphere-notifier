"""Журнал бота: файл, последние ошибки для /log и отчёт о сбое без секретов."""

import logging

import pytest

from navisphere import journal


@pytest.fixture(autouse=True)
def fresh_journal():
    journal.reset()
    yield
    journal.reset()


def test_the_log_goes_to_a_file(tmp_path):
    path = journal.attach(tmp_path / "logs")
    logging.getLogger("navisphere.test").warning("Uber не ответил")

    journal.flush()

    assert path.exists()
    assert "Uber не ответил" in path.read_text(encoding="utf-8")


def test_attaching_twice_does_not_double_lines(tmp_path):
    path = journal.attach(tmp_path / "logs")
    journal.attach(tmp_path / "logs")
    logging.getLogger("navisphere.test").warning("одна строка")

    journal.flush()

    assert path.read_text(encoding="utf-8").count("одна строка") == 1


def test_recent_problems_are_kept_for_the_chat(tmp_path):
    journal.attach(tmp_path / "logs")
    log = logging.getLogger("navisphere.test")
    log.info("обычный цикл")
    log.warning("CH не пускает")
    log.error("Uber упал")

    problems = journal.recent()

    assert [line.split(" ", 1)[1] for line in problems] == ["⚠️ CH не пускает", "❌ Uber упал"]


@pytest.mark.parametrize("secret, hidden", [
    ("7000000001:AAHk3vZ2-zz_secretSECRETsecret12345", "AAHk3vZ2"),
    ("http://127.0.0.1:8765/?key=Zq7xVb2NmR4tLs9wKc1yPa", "Zq7xVb2NmR4tLs9wKc1yPa"),
    ("authorization: Bearer eyJhbGciOiJSUzI1NiJ9.payload.sign", "eyJhbGci"),
    ("{'apikey': 'abc123secret', 'x-membership-code': 'M12345'}", "abc123secret"),
    ("okta-auth=xyz987token", "xyz987token"),
])
def test_secrets_never_reach_the_chat(secret, hidden):
    assert hidden not in journal.redact(secret)


def test_the_tail_of_the_file_is_redacted(tmp_path):
    path = journal.attach(tmp_path / "logs")
    log = logging.getLogger("navisphere.test")
    for number in range(500):
        log.info("строка %s", number)
    log.info("Меню бота: http://127.0.0.1:8765/?key=SECRETKEY1234567")
    journal.flush()

    tail = journal.tail(path, lines=50)

    assert "строка 499" in tail and "строка 100" not in tail
    assert "SECRETKEY1234567" not in tail


def test_a_crash_report_has_the_trace_and_the_state(tmp_path):
    journal.attach(tmp_path / "logs")
    status = tmp_path / "status.json"
    status.write_text('{"total": 300, "failed": ["CH"]}', encoding="utf-8")
    try:
        raise RuntimeError("Playwright отвалился")
    except RuntimeError as exc:
        report = journal.crash_report(exc, status_path=status).decode("utf-8")

    assert "RuntimeError: Playwright отвалился" in report
    assert "Traceback" in report
    assert '"total": 300' in report

from navisphere.alerts import AlertThrottle, send_alert


class FailingNotifier:
    def send(self, _text, **_kwargs):
        raise RuntimeError("telegram лежит")


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)


def throttle_at(tmp_path, minutes=60):
    return AlertThrottle(path=tmp_path / "alert_state.json", cooldown_minutes=minutes)


def test_first_alert_passes(tmp_path):
    assert throttle_at(tmp_path).should_send("relogin", now=1000.0)


def test_repeat_alert_is_suppressed_within_cooldown(tmp_path):
    throttle = throttle_at(tmp_path)
    throttle.mark_sent("relogin", now=1000.0)

    assert not throttle.should_send("relogin", now=1000.0 + 59 * 60)


def test_alert_passes_after_cooldown(tmp_path):
    throttle = throttle_at(tmp_path)
    throttle.mark_sent("relogin", now=1000.0)

    assert throttle.should_send("relogin", now=1000.0 + 61 * 60)


def test_different_kinds_do_not_block_each_other(tmp_path):
    throttle = throttle_at(tmp_path)
    throttle.mark_sent("relogin", now=1000.0)

    assert throttle.should_send("fetch", now=1000.0)


def test_clear_resets_cooldown(tmp_path):
    throttle = throttle_at(tmp_path)
    throttle.mark_sent("fetch", now=1000.0)
    throttle.clear("fetch")

    assert throttle.should_send("fetch", now=1000.0)


def test_state_survives_restart(tmp_path):
    throttle_at(tmp_path).mark_sent("relogin", now=1000.0)
    assert not throttle_at(tmp_path).should_send("relogin", now=1000.0)


def test_corrupt_state_file_does_not_block_alerts(tmp_path):
    path = tmp_path / "alert_state.json"
    path.write_text("не json", encoding="utf-8")

    assert AlertThrottle(path=path, cooldown_minutes=60).should_send("relogin", now=1.0)


def test_send_alert_marks_cooldown(tmp_path):
    throttle = throttle_at(tmp_path)
    notifier = RecordingNotifier()

    assert send_alert(notifier, throttle, "relogin", "Заголовок", "Детали") is True
    assert "Заголовок" in notifier.messages[0]
    assert send_alert(notifier, throttle, "relogin", "Заголовок", "Детали") is False
    assert len(notifier.messages) == 1


def test_send_alert_escapes_html(tmp_path):
    notifier = RecordingNotifier()
    send_alert(notifier, throttle_at(tmp_path), "k", "<b>x</b>", "a & b")

    assert "&lt;b&gt;" in notifier.messages[0]
    assert "a &amp; b" in notifier.messages[0]


def test_failed_send_does_not_consume_cooldown(tmp_path):
    throttle = throttle_at(tmp_path)

    assert send_alert(FailingNotifier(), throttle, "relogin", "t", "d") is False
    assert throttle.should_send("relogin")

import json

import pytest

from navisphere.seen_store import SeenStore


def test_empty_store_has_nothing():
    store = SeenStore.empty()
    assert store.is_empty()
    assert len(store) == 0
    assert "id:1" not in store


def test_remember_returns_new_store_without_mutating_original():
    original = SeenStore.empty()
    updated = original.remember(["id:1", "id:2"], now=1000.0)

    assert original.is_empty(), "исходный стор не должен меняться"
    assert len(updated) == 2
    assert "id:1" in updated


def test_remember_keeps_first_seen_timestamp():
    store = SeenStore.empty().remember(["id:1"], now=1000.0).remember(["id:1"], now=2000.0)
    assert store.seen_at("id:1") == 1000.0


def test_prune_drops_only_expired_entries():
    store = SeenStore.empty().remember(["old"], now=0.0).remember(["new"], now=7 * 86_400)
    pruned = store.prune(ttl_days=3, now=7 * 86_400)

    assert "new" in pruned
    assert "old" not in pruned


def test_prune_is_noop_for_zero_ttl():
    store = SeenStore.empty().remember(["a"], now=0.0)
    assert store.prune(0, now=10**9) is store


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "seen.json"
    SeenStore.empty().remember(["id:1", "id:2"], now=1234.0).save(path)

    restored = SeenStore.load(path)
    assert len(restored) == 2
    assert restored.seen_at("id:1") == 1234.0


def test_save_leaves_no_temp_file(tmp_path):
    path = tmp_path / "seen.json"
    SeenStore.empty().remember(["id:1"]).save(path)
    assert list(tmp_path.iterdir()) == [path]


def test_load_of_corrupt_file_starts_empty(tmp_path, caplog):
    path = tmp_path / "seen.json"
    path.write_text("{ это не json", encoding="utf-8")

    store = SeenStore.load(path)

    assert store.is_empty()
    assert any("Не удалось прочитать" in record.message for record in caplog.records)


def test_load_of_unexpected_structure_starts_empty(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"entries": ["not", "a", "dict"]}), encoding="utf-8")
    assert SeenStore.load(path).is_empty()


def test_load_of_missing_file_starts_empty(tmp_path):
    assert SeenStore.load(tmp_path / "nope.json").is_empty()


@pytest.mark.parametrize("bad_value", ["строка", None, {}])
def test_load_skips_non_numeric_timestamps(tmp_path, bad_value):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"entries": {"id:1": bad_value}}), encoding="utf-8")
    assert SeenStore.load(path).is_empty()


# ----------------------------------------------------------------- тип брони

def test_kind_is_remembered():
    store = SeenStore.empty().remember([("ch:id:1", "online")])

    assert store.kind_of("ch:id:1") == "online"


def test_kind_can_be_updated_without_losing_first_seen():
    """Груз стал Contact CHR — тип меняется, но «когда впервые увидели» остаётся."""
    store = SeenStore.empty().remember([("ch:id:1", "online")], now=1000.0)
    store = store.remember([("ch:id:1", "contact")], now=5000.0)

    assert store.kind_of("ch:id:1") == "contact"
    assert store.seen_at("ch:id:1") == 1000.0


def test_plain_keys_still_work():
    store = SeenStore.empty().remember(["uber:id:7"])

    assert "uber:id:7" in store
    assert store.kind_of("uber:id:7") == ""


def test_old_format_file_is_understood(tmp_path):
    """Файл прошлой версии — просто время показа, без типа."""
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"entries": {"ch:id:1": 1234.0}}), encoding="utf-8")

    store = SeenStore.load(path)

    assert "ch:id:1" in store
    assert store.seen_at("ch:id:1") == 1234.0
    assert store.kind_of("ch:id:1") == ""


def test_new_format_survives_a_restart(tmp_path):
    path = tmp_path / "seen.json"
    SeenStore.empty().remember([("ch:id:1", "contact")], now=99.0).save(path)

    restored = SeenStore.load(path)

    assert restored.kind_of("ch:id:1") == "contact"
    assert restored.seen_at("ch:id:1") == 99.0


def test_broken_record_is_skipped(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"entries": {"a": {"kind": "contact"}, "b": 5.0}}),
                    encoding="utf-8")

    store = SeenStore.load(path)

    assert "a" not in store, "запись без времени бесполезна"
    assert "b" in store


def test_prune_uses_the_first_seen_time():
    store = SeenStore.empty().remember([("old", "contact")], now=0.0)
    store = store.remember([("new", "contact")], now=7 * 86_400)

    pruned = store.prune(ttl_days=3, now=7 * 86_400)

    assert "new" in pruned and "old" not in pruned


def test_a_load_still_on_the_board_is_not_forgotten():
    """Груз висит на борде 8 дней при памяти в 7: пока его видят, он не «новый»."""
    week = 7 * 86_400
    store = SeenStore.empty().remember([("echo:id:1", "")], now=0.0)
    store = store.remember([("echo:id:1", "")], now=6 * 86_400)   # снова увидели на борде

    pruned = store.prune(ttl_days=7, now=8 * 86_400)

    assert "echo:id:1" in pruned and pruned.seen_at("echo:id:1") == 0.0
    assert "echo:id:1" not in pruned.prune(ttl_days=7, now=6 * 86_400 + week + 1)


def test_last_seen_survives_a_restart(tmp_path):
    path = tmp_path / "seen.json"
    SeenStore.empty().remember(["a"], now=10.0).remember(["a"], now=50.0).save(path)

    assert SeenStore.load(path).last_seen("a") == 50.0

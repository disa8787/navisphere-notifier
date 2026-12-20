"""История изменений search.json: перед каждой правкой — снимок, любой можно вернуть.

Настройки теперь меняются из меню, поэтому ошибиться легко: поставили не тот
радиус, убрали не тот лейн. Перед каждым изменением бот кладёт копию файла в
`backups/` и запоминает, что меняли. Откат — тоже изменение: перед ним делается
снимок, так что и откат можно отменить.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import shutil
from pathlib import Path

from .errors import ConfigError

LOG = logging.getLogger(__name__)

FOLDER = "backups"
INDEX = "history.json"
KEEP = 30
ENTRY_ID = re.compile(r"^\d{8}-\d{6}-\d{6}$")


def snapshot(search_path: Path, reason: str) -> dict | None:
    """Копия текущего search.json перед изменением. None — копировать нечего."""
    source = Path(search_path)
    if not source.exists():
        return None
    folder = _folder(source)
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now()
    # Часы Windows идут шагами по миллисекундам — два снимка подряд не должны совпасть.
    taken = {item["id"] for item in _read_index(folder)}
    while (entry_id := now.strftime("%Y%m%d-%H%M%S-%f")) in taken:
        now += datetime.timedelta(microseconds=1)
    shutil.copy2(source, folder / f"search-{entry_id}.json")
    entries = [{"id": entry_id, "at": now.strftime("%d.%m %H:%M"), "reason": str(reason)}]
    entries += _read_index(folder)
    for old in entries[KEEP:]:
        try:
            (folder / f"search-{old['id']}.json").unlink(missing_ok=True)
        except OSError as exc:
            LOG.debug("Старый снимок не удалился: %s", exc)
    _write_index(folder, entries[:KEEP])
    return entries[0]


def entries(search_path: Path, *, limit: int = 15) -> list[dict]:
    """Снимки, свежие сверху."""
    return _read_index(_folder(Path(search_path)))[:limit]


def restore(search_path: Path, entry_id: str) -> dict:
    """Возвращает search.json к снимку. Текущее состояние перед этим тоже сохраняется."""
    target = Path(search_path)
    folder = _folder(target)
    if not ENTRY_ID.match(str(entry_id)):
        raise ConfigError("такого снимка нет")
    entry = next((item for item in _read_index(folder) if item["id"] == entry_id), None)
    copy = folder / f"search-{entry_id}.json"
    if entry is None or not copy.exists():
        raise ConfigError("такого снимка нет — возможно, он уже удалён как старый")
    try:
        json.loads(copy.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"снимок повреждён: {exc}") from exc
    from .editing import EDITS  # noqa: PLC0415

    with EDITS:
        snapshot(target, f"Перед откатом к {entry['at']} ({entry['reason']})")
        temporary = target.with_suffix(target.suffix + ".tmp")
        shutil.copy2(copy, temporary)
        os.replace(temporary, target)
    LOG.info("Настройки возвращены к %s: %s", entry["at"], entry["reason"])
    return entry


def _folder(search_path: Path) -> Path:
    return search_path.parent / FOLDER


def _read_index(folder: Path) -> list[dict]:
    try:
        data = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("id")]


def _write_index(folder: Path, items: list[dict]) -> None:
    temporary = folder / (INDEX + ".tmp")
    temporary.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, folder / INDEX)

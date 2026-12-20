"""Точка входа программы Navisphere: окно или, с флагом --worker, движок бота."""

import sys

from navisphere import guard


def main() -> int:
    if guard.is_worker():
        from navisphere.launcher import main as engine  # noqa: PLC0415

        return engine()
    from navisphere.app.main import run  # noqa: PLC0415

    return run()


if __name__ == "__main__":
    sys.exit(main())

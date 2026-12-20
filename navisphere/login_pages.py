"""Похож ли адрес на страницу входа — общее правило для движка и окна.

2.12 у CH: вход кончился, и вкладки направлений, освежаясь, ушли на `/login`. Движок брал
для запросов вкладку с самым коротким адресом — ей оказалась `/login`, — и после удачного
автовхода ещё 5 минут считал, что CH «ждёт входа». Теперь вкладки входа узнаются по адресу:
движок их обходит, окно возвращает их к поиску, когда биржа снова читается.
"""

from __future__ import annotations

from urllib.parse import urlsplit

LOGIN_PATHS = ("/login", "/signin", "/sign-in", "/u/login", "/oauth2/", "/authorize")


def looks_like_login(url: str, page_match: str = "") -> bool:
    """Адрес страницы входа: сайт входа биржи (`page_match`) или путь вида /login."""
    if not url:
        return False
    if page_match and page_match in url:
        return True
    path = urlsplit(url).path.lower()
    return any(part in path for part in LOGIN_PATHS)

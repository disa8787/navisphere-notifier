"""Страница мини-приложения на Vercel.

Сама страница — один HTML-файл, его Vercel и отдаёт. Данные (направления,
состояние бирж, пауза) страница берёт запросами `/api/...`: правило `rewrites`
в `vercel.json` пересылает их на постоянный адрес Cloudflare, а тот — боту на
этом компьютере. Сам бот на Vercel не живёт и жить не может: ему нужен браузер с
вашими входами.

Нужен токен Vercel (vercel.com/account/tokens) в `.env` как VERCEL_TOKEN. Бот
выкладывает страницу сам и только когда она изменилась.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

from .errors import NotifierError

LOG = logging.getLogger(__name__)

API = "https://api.vercel.com"
TIMEOUT_SECONDS = 30
READY_WAIT_SECONDS = 120
POLL_SECONDS = 2


class VercelError(NotifierError):
    """Vercel не принял выкладку: токен, права или сеть."""


def site_files(page: str, api_origin: str) -> list[dict]:
    """Что выкладывается: страница и правило пересылки `/api/...` к боту."""
    config = {
        "rewrites": [{"source": "/api/:path*",
                      "destination": f"{api_origin.rstrip('/')}/api/:path*"}],
        "headers": [{"source": "/(.*)",
                     "headers": [{"key": "Cache-Control", "value": "no-store"}]}],
    }
    return [{"file": "index.html", "data": page, "encoding": "utf-8"},
            {"file": "vercel.json", "data": json.dumps(config, ensure_ascii=False, indent=2),
             "encoding": "utf-8"}]


@dataclass
class VercelSite:
    """Проект Vercel со страницей меню."""

    token: str
    name: str
    state_path: Path
    session: Any = field(default=None, repr=False)
    pause: Callable[[float], None] = time.sleep

    def publish(self, page: str, api_origin: str) -> str:
        """Выкладывает страницу (если она изменилась) и возвращает её адрес."""
        fingerprint = hashlib.sha256(f"{api_origin}\n{page}".encode("utf-8")).hexdigest()
        known = self._read_state()
        if known.get("fingerprint") == fingerprint and known.get("url"):
            return str(known["url"])

        created = self._call("POST", "/v13/deployments",
                             params={"skipAutoDetectionConfirmation": "1"},
                             json={"name": self.name, "target": "production",
                                   "files": site_files(page, api_origin),
                                   "projectSettings": {"framework": None,
                                                       "buildCommand": None,
                                                       "installCommand": None,
                                                       "outputDirectory": None}})
        ready = self._wait_ready(str(created.get("id") or ""))
        url = "https://" + _production_alias(ready, self.name)
        self._open_to_everyone(url, str(ready.get("projectId") or ""))
        self._write_state({"fingerprint": fingerprint, "url": url})
        LOG.info("Страница меню на Vercel: %s", url)
        return url

    # ------------------------------------------------------------- шаги

    def _wait_ready(self, deployment: str) -> dict:
        deadline = time.monotonic() + READY_WAIT_SECONDS
        while True:
            state = self._call("GET", f"/v13/deployments/{deployment}")
            stage = str(state.get("readyState") or "")
            if stage == "READY":
                return state
            if stage in ("ERROR", "CANCELED"):
                raise VercelError(f"Vercel не собрал страницу: {state.get('errorMessage') or stage}")
            if time.monotonic() > deadline:
                raise VercelError("Vercel слишком долго выкладывает страницу")
            self.pause(POLL_SECONDS)

    def _open_to_everyone(self, url: str, project: str) -> None:
        """Telegram открывает только открытую страницу; вход в Vercel он не пройдёт."""
        getter = getattr(self.session, "get", None) or requests.get
        try:
            answer = getter(url, timeout=TIMEOUT_SECONDS, allow_redirects=False)
        except requests.RequestException as exc:
            LOG.debug("Страницу на Vercel не проверил: %s", exc)
            return
        if answer.status_code not in (401, 403) or not project:
            return
        LOG.info("Vercel закрыл страницу входом — открываю её для Telegram")
        self._call("PATCH", f"/v9/projects/{project}", json={"ssoProtection": None})

    def _call(self, method: str, path: str, **kwargs) -> dict:
        sender = self.session or requests
        try:
            response = sender.request(method, API + path, timeout=TIMEOUT_SECONDS,
                                      headers={"authorization": f"Bearer {self.token}"},
                                      **kwargs)
        except requests.RequestException as exc:
            raise VercelError(f"Vercel не отвечает: {exc}") from exc
        try:
            body = response.json() or {}
        except ValueError:
            body = {}
        if response.status_code in (401, 403):
            raise VercelError("Vercel не принял токен — проверьте VERCEL_TOKEN")
        if not response.ok:
            message = (body.get("error") or {}).get("message") or response.status_code
            raise VercelError(f"Vercel: {message}")
        return body

    def _read_state(self) -> dict:
        try:
            data = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_state(self, data: dict) -> None:
        try:
            Path(self.state_path).write_text(json.dumps(data), encoding="utf-8")
        except OSError as exc:
            LOG.debug("Состояние Vercel не сохранил: %s", exc)


def _production_alias(deployment: dict, name: str) -> str:
    """Короткий адрес проекта: «имя.vercel.app», если Vercel его дал."""
    aliases = [str(item) for item in deployment.get("alias") or [] if item]
    preferred = f"{name}.vercel.app"
    if preferred in aliases:
        return preferred
    if aliases:
        return min(aliases, key=len)
    url = str(deployment.get("url") or "")
    if not url:
        raise VercelError("Vercel не назвал адрес страницы")
    return url

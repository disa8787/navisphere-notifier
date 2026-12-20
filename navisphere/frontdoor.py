"""Постоянный адрес меню на workers.dev — бесплатно, с аккаунтом Cloudflare.

Быстрый туннель Cloudflare даёт новый адрес при каждом запуске, а при частых
запусках и вовсе отвечает «429». Свой домен для постоянного туннеля стоит денег.
Бесплатный путь — маленький Worker на `<имя>.<поддомен>.workers.dev`: адрес у
него постоянный, а сам он лишь пересылает запросы на текущий туннель бота.
Сменился туннель — бот переписывает Worker'у адрес назначения; кнопка меню в
Telegram остаётся прежней. Бот выключен — Worker показывает «бот не в сети».

Нужен только API-токен Cloudflare (шаблон «Edit Cloudflare Workers») в `.env`
как CLOUDFLARE_API_TOKEN. Токен живёт в `.env` и уходит только в api.cloudflare.com.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

import requests

from .errors import NotifierError

LOG = logging.getLogger(__name__)

API = "https://api.cloudflare.com/client/v4"
TIMEOUT_SECONDS = 30
COMPATIBILITY_DATE = "2025-01-01"
MODULE = "worker.js"

WORKER_JS = r"""// Постоянный вход в меню бота: пересылает запросы на текущий туннель.
const OFFLINE = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Грузы</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;
text-align:center;font:17px -apple-system,system-ui,sans-serif;background:#f2f2f7;color:#1c1c1e}
p{color:#8e8e93;font-size:15px;line-height:1.4}
@media(prefers-color-scheme:dark){body{background:#000;color:#f2f2f7}}</style></head>
<body><div><h2>Бот сейчас не в сети</h2><p>Меню откроется, когда бот запустится
на компьютере.<br>Обычно это минута-две — закройте и откройте меню снова.</p></div></body></html>`;

const DROP = ["host", "cf-connecting-ip", "x-forwarded-for", "x-forwarded-proto", "x-real-ip"];
const GONE = [502, 503, 504, 530];

function offline() {
  return new Response(OFFLINE, {status: 503,
    headers: {"content-type": "text/html; charset=utf-8", "cache-control": "no-store"}});
}

export default {
  async fetch(request, env) {
    const origin = String(env.ORIGIN || "").replace(/\/+$/, "");
    if (!origin) return offline();
    const url = new URL(request.url);
    const headers = new Headers(request.headers);
    for (const name of DROP) headers.delete(name);
    const init = {method: request.method, headers, redirect: "manual"};
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = await request.arrayBuffer();
    }
    try {
      const answer = await fetch(origin + url.pathname + url.search, init);
      return GONE.includes(answer.status) ? offline() : answer;
    } catch (error) {
      return offline();
    }
  },
};
"""


class CloudflareError(NotifierError):
    """Cloudflare не принял запрос: токен, права или сеть."""


def script_name(telegram_token: str) -> str:
    """Имя Worker'а: свой бот — свой адрес, даже если аккаунт Cloudflare общий.

    Берётся номер бота — открытая часть токена до двоеточия, секрет туда не идёт.
    """
    bot = str(telegram_token or "").split(":", 1)[0]
    name = re.sub(r"[^a-z0-9-]", "", f"navisphere-{bot}".lower())
    return name[:63].strip("-") or "navisphere-menu"


@dataclass
class FrontDoor:
    """Worker на workers.dev, который ведёт на текущий туннель бота."""

    token: str
    name: str
    session: Any = field(default=None, repr=False)
    account: str = ""
    subdomain: str = ""
    _published: bool = field(default=False, repr=False)

    @property
    def url(self) -> str:
        if not self.subdomain:
            return ""
        return f"https://{self.name}.{self.subdomain}.workers.dev"

    def prepare(self) -> str:
        """Находит аккаунт и поддомен, ставит Worker и включает адрес. Возвращает его."""
        accounts = self._call("GET", "/accounts") or []
        if not accounts:
            raise CloudflareError("Токен Cloudflare не видит ни одного аккаунта — "
                                  "создайте его по шаблону «Edit Cloudflare Workers»")
        self.account = str(accounts[0].get("id") or "")
        self.subdomain = self._subdomain()
        self.point_to("")
        self._call("POST", f"/accounts/{self.account}/workers/scripts/{self.name}/subdomain",
                   json={"enabled": True, "previews_enabled": False})
        LOG.info("Постоянный адрес меню: %s", self.url)
        return self.url

    def point_to(self, origin: str) -> None:
        """Куда пересылать запросы. Пусто — Worker показывает «бот не в сети»."""
        if not self.account:
            raise CloudflareError("Сначала prepare(): аккаунт Cloudflare ещё не найден")
        metadata = {"main_module": MODULE, "compatibility_date": COMPATIBILITY_DATE,
                    "bindings": [{"type": "plain_text", "name": "ORIGIN",
                                  "text": str(origin or "").rstrip("/")}]}
        files = {"metadata": (None, json.dumps(metadata), "application/json"),
                 MODULE: (MODULE, WORKER_JS, "application/javascript+module")}
        self._call("PUT", f"/accounts/{self.account}/workers/scripts/{self.name}", files=files)
        self._published = True
        LOG.info("Постоянный адрес меню ведёт на %s", origin or "заглушку «бот не в сети»")

    def _subdomain(self) -> str:
        """Поддомен аккаунта на workers.dev; у нового аккаунта его заводим сами."""
        path = f"/accounts/{self.account}/workers/subdomain"
        try:
            found = (self._call("GET", path) or {}).get("subdomain")
        except CloudflareError as exc:
            LOG.info("Поддомена workers.dev ещё нет (%s) — заведу", exc)
            found = ""
        if found:
            return str(found)
        wanted = f"navisphere-{secrets.token_hex(3)}"
        made = (self._call("PUT", path, json={"subdomain": wanted}) or {}).get("subdomain")
        return str(made or wanted)

    def _call(self, method: str, path: str, **kwargs) -> Any:
        sender = self.session or requests
        try:
            response = sender.request(method, API + path, timeout=TIMEOUT_SECONDS,
                                      headers={"authorization": f"Bearer {self.token}"},
                                      **kwargs)
        except requests.RequestException as exc:
            raise CloudflareError(f"Cloudflare не отвечает: {exc}") from exc
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        if response.status_code in (401, 403):
            raise CloudflareError("Cloudflare не принял токен — проверьте CLOUDFLARE_API_TOKEN "
                                  "и что он сделан по шаблону «Edit Cloudflare Workers»")
        if not response.ok or not answer.get("success", False):
            errors = "; ".join(str(item.get("message") or item)
                               for item in answer.get("errors") or []) or response.status_code
            raise CloudflareError(f"Cloudflare {method} {path.split('/')[-1]}: {errors}")
        return answer.get("result")


class DoorKeeper:
    """Туннель за постоянным адресом: наружу всегда один и тот же адрес.

    Ведёт себя как `TunnelKeeper` (address / ensure / close), поэтому остальной
    бот разницы не замечает: кнопка меню ставится один раз и больше не меняется.
    """

    def __init__(self, tunnel, door: FrontDoor) -> None:
        self.tunnel = tunnel
        self.door = door
        # prepare() уже направил Worker на заглушку — адрес работает с первой минуты.
        self._target = ""

    @property
    def address(self) -> str:
        return self.door.url

    def ensure(self, **kwargs) -> str:
        """Поднимает туннель, если его нет, и направляет на него постоянный адрес."""
        current = self.tunnel.ensure(**kwargs) or ""
        if current != self._target:
            try:
                self.door.point_to(current)
                self._target = current
            except NotifierError as exc:
                LOG.warning("Постоянный адрес не перенаправлен: %s — попробую позже", exc)
        return self.door.url

    def close(self) -> None:
        """Гасит туннель; постоянный адрес начинает показывать «бот не в сети»."""
        self.tunnel.close()
        try:
            self.door.point_to("")
        except NotifierError as exc:
            LOG.debug("Заглушку не поставили: %s", exc)

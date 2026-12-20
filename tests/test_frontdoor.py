"""Постоянный адрес меню на workers.dev."""

import json
import shutil
import subprocess

import pytest

from navisphere.frontdoor import WORKER_JS, CloudflareError, FrontDoor, script_name


class Response:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.ok = 200 <= status < 300

    def json(self):
        return self._body


class Cloudflare:
    """API Cloudflare: аккаунт, поддомен и загрузка скриптов."""

    def __init__(self, subdomain="dan", token_ok=True):
        self.subdomain = subdomain
        self.token_ok = token_ok
        self.calls = []
        self.scripts = {}

    def request(self, method, url, timeout=0, headers=None, json=None, files=None):
        path = url.split("/client/v4", 1)[1]
        self.calls.append((method, path, headers.get("authorization")))
        if not self.token_ok:
            return Response(403, {"success": False, "errors": [{"message": "auth"}]})
        if path == "/accounts":
            return Response(200, {"success": True, "result": [{"id": "acc1"}]})
        if path.endswith("/workers/subdomain") and method == "GET":
            if not self.subdomain:
                return Response(404, {"success": False,
                                      "errors": [{"code": 10007, "message": "not found"}]})
            return Response(200, {"success": True, "result": {"subdomain": self.subdomain}})
        if path.endswith("/workers/subdomain") and method == "PUT":
            self.subdomain = json["subdomain"]
            return Response(200, {"success": True, "result": {"subdomain": self.subdomain}})
        if "/workers/scripts/" in path and method == "PUT":
            meta = __import__("json").loads(files["metadata"][1])
            self.scripts[path.rsplit("/", 1)[1]] = {
                "meta": meta, "code": files["worker.js"][1], "type": files["worker.js"][2]}
            return Response(200, {"success": True, "result": {}})
        if path.endswith("/subdomain") and method == "POST":
            return Response(200, {"success": True, "result": json})
        return Response(404, {"success": False, "errors": [{"message": path}]})


def origin_of(api, name):
    bindings = api.scripts[name]["meta"]["bindings"]
    return next(item["text"] for item in bindings if item["name"] == "ORIGIN")


def test_the_name_uses_only_the_public_part_of_the_token():
    name = script_name("5550001234:AAHsecretPART")

    assert name == "navisphere-5550001234"
    assert "secret" not in name.lower()


def test_prepare_gives_a_lasting_address():
    api = Cloudflare()
    door = FrontDoor(token="cf-token", name="navisphere-1", session=api)

    url = door.prepare()

    assert url == "https://navisphere-1.dan.workers.dev"
    assert origin_of(api, "navisphere-1") == "", "пока туннеля нет — заглушка"
    assert api.scripts["navisphere-1"]["type"] == "application/javascript+module"
    assert all(auth == "Bearer cf-token" for _m, _p, auth in api.calls)


def test_a_new_account_gets_its_workers_dev_name():
    api = Cloudflare(subdomain="")
    door = FrontDoor(token="t", name="navisphere-1", session=api)

    url = door.prepare()

    assert url.endswith(".workers.dev") and "navisphere-" in api.subdomain


def test_a_new_tunnel_is_pointed_to():
    api = Cloudflare()
    door = FrontDoor(token="t", name="navisphere-1", session=api)
    door.prepare()

    door.point_to("https://brave-mountain.trycloudflare.com/")

    assert origin_of(api, "navisphere-1") == "https://brave-mountain.trycloudflare.com"


def test_a_bad_token_is_explained():
    door = FrontDoor(token="t", name="n", session=Cloudflare(token_ok=False))

    with pytest.raises(CloudflareError, match="CLOUDFLARE_API_TOKEN"):
        door.prepare()


# ------------------------------------------------------------ сам Worker

NODE = shutil.which("node")

NODE_CHECK = r"""
import worker from "./worker.mjs";
const calls = [];
globalThis.fetch = async (url, init) => {
  calls.push([url, init.method, init.headers.get("host"), init.headers.get("x-test")]);
  if (url.includes("dead")) return new Response("gone", {status: 530});
  return new Response("menu:" + url, {status: 200});
};
const ask = (env, path, method = "GET") => worker.fetch(
  new Request("https://navisphere-1.dan.workers.dev" + path,
              {method, headers: {"x-test": "1"}, body: method === "POST" ? "{}" : undefined}),
  env);
const out = {};
let r = await ask({ORIGIN: ""}, "/");
out.empty = [r.status, (await r.text()).includes("не в сети")];
r = await ask({ORIGIN: "https://a.trycloudflare.com"}, "/api/state?key=k");
out.live = [r.status, await r.text()];
r = await ask({ORIGIN: "https://dead.trycloudflare.com"}, "/");
out.dead = [r.status];
r = await ask({ORIGIN: "https://a.trycloudflare.com"}, "/api/pause?key=k", "POST");
out.post = [r.status];
out.calls = calls;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="нет Node.js — Worker проверить нечем")
def test_the_worker_forwards_and_shows_offline(tmp_path):
    (tmp_path / "worker.mjs").write_text(WORKER_JS, encoding="utf-8")
    (tmp_path / "check.mjs").write_text(NODE_CHECK, encoding="utf-8")

    done = subprocess.run([NODE, "check.mjs"], cwd=tmp_path, capture_output=True,
                          text=True, encoding="utf-8", timeout=60)

    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["empty"] == [503, True]
    assert out["live"] == [200, "menu:https://a.trycloudflare.com/api/state?key=k"]
    assert out["dead"] == [503], "туннель умер — показываем «не в сети», а не ошибку 530"
    assert out["post"] == [200]
    first = out["calls"][0]
    assert first[2] is None, "Host от workers.dev дальше не уходит"
    assert first[3] == "1", "остальные заголовки страницы сохраняются"


# --------------------------------------------- туннель за постоянным адресом

class Tunnel:
    def __init__(self, addresses):
        self.addresses = list(addresses)
        self.closed = False

    def ensure(self, **_kwargs):
        return self.addresses.pop(0) if self.addresses else ""

    def close(self):
        self.closed = True


def test_the_button_address_never_changes_while_tunnels_do():
    from navisphere.frontdoor import DoorKeeper

    api = Cloudflare()
    door = FrontDoor(token="t", name="navisphere-1", session=api)
    door.prepare()
    keeper = DoorKeeper(Tunnel(["", "https://a.trycloudflare.com",
                                "https://b.trycloudflare.com"]), door)

    seen = [keeper.ensure() for _ in range(3)]

    assert seen == ["https://navisphere-1.dan.workers.dev"] * 3
    assert origin_of(api, "navisphere-1") == "https://b.trycloudflare.com"


def test_stopping_the_bot_shows_offline():
    from navisphere.frontdoor import DoorKeeper

    api = Cloudflare()
    door = FrontDoor(token="t", name="navisphere-1", session=api)
    door.prepare()
    tunnel = Tunnel(["https://a.trycloudflare.com"])
    keeper = DoorKeeper(tunnel, door)
    keeper.ensure()

    keeper.close()

    assert tunnel.closed
    assert origin_of(api, "navisphere-1") == ""


def test_cloudflare_trouble_does_not_stop_the_bot():
    from navisphere.frontdoor import DoorKeeper

    api = Cloudflare()
    door = FrontDoor(token="t", name="navisphere-1", session=api)
    door.prepare()
    api.token_ok = False
    keeper = DoorKeeper(Tunnel(["https://a.trycloudflare.com"]), door)

    assert keeper.ensure() == "https://navisphere-1.dan.workers.dev"


# ------------------------------------------------------------ внутри бота

class Menu:
    _server = None


def test_with_a_token_the_bot_uses_the_lasting_address(tmp_path, telegram_env, monkeypatch):
    from navisphere import runner
    from navisphere.config import Config
    from navisphere.frontdoor import DoorKeeper

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.setenv("USE_TUNNEL", "1")
    monkeypatch.setattr(runner, "tunnel_available", lambda: True)
    api = Cloudflare()
    monkeypatch.setattr(runner, "FrontDoor",
                        lambda token, name: FrontDoor(token=token, name=name, session=api))

    keeper = runner._tunnel_keeper(Config.load(tmp_path), Menu(), notifier=None)

    assert isinstance(keeper, DoorKeeper)
    assert keeper.address == "https://navisphere-123.dan.workers.dev"


def test_a_broken_token_falls_back_to_the_plain_tunnel(tmp_path, telegram_env, monkeypatch):
    from navisphere import runner
    from navisphere.config import Config
    from navisphere.tunnel import TunnelKeeper

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.setenv("USE_TUNNEL", "1")
    monkeypatch.setattr(runner, "tunnel_available", lambda: True)
    monkeypatch.setattr(runner, "FrontDoor", lambda token, name: FrontDoor(
        token=token, name=name, session=Cloudflare(token_ok=False)))
    said = []

    class Notifier:
        def send(self, text, **_kwargs):
            said.append(text)

    keeper = runner._tunnel_keeper(Config.load(tmp_path), Menu(), notifier=Notifier())

    assert isinstance(keeper, TunnelKeeper)
    assert any("CLOUDFLARE_API_TOKEN" in text for text in said), "человек узнаёт, что не так"


def test_without_a_token_nothing_changes(tmp_path, telegram_env, monkeypatch):
    from navisphere import runner
    from navisphere.config import Config
    from navisphere.tunnel import TunnelKeeper

    monkeypatch.setenv("USE_TUNNEL", "1")
    monkeypatch.setattr(runner, "tunnel_available", lambda: True)
    monkeypatch.setattr(runner, "FrontDoor", lambda *_a: pytest.fail("токена нет"))

    keeper = runner._tunnel_keeper(Config.load(tmp_path), Menu(), notifier=None)

    assert isinstance(keeper, TunnelKeeper)

import json

import pytest

from navisphere.app import recovery, shell_ui

CONFIG = {"sources": [{"name": "Board", "slug": "test", "mode": "dom",
                       "find_loads_url": "https://board.test", "url_match": "board.test",
                       "dom": {"row_selector": "tr", "field_selectors": {"origin": ".city"}},
                       "lanes": [{"name": "Test", "url": "https://board.test/results"}]}]}


def test_restore_missing_config_and_never_replace(tmp_path, monkeypatch):
    monkeypatch.setenv("SEARCH_CONFIG_PATH", "новая папка/my-search.json")
    monkeypatch.setenv("NAVISPHERE_INSTALL_FILE", str(tmp_path / "install.json"))
    target = recovery.search_path(tmp_path)
    assert target == tmp_path / "новая папка/my-search.json"
    source = target.parent / "backups/search-20261201.json"
    source.parent.mkdir(parents=True)
    source.write_text(json.dumps(CONFIG), encoding="utf-8-sig")
    assert recovery.candidate(tmp_path, target) == source
    assert not recovery.recover(source, target)
    assert json.loads(target.read_text(encoding="utf-8")) == CONFIG
    with pytest.raises(FileExistsError):
        recovery.restore(source, target)
    assert not recovery.recover(None, target)


@pytest.mark.parametrize("text", ["{}", "{bad", '{"sources":[]}', '{"lanes":[{"name":"test"}]}'])
def test_no_incomplete_configuration_is_installed(text, tmp_path):
    target = tmp_path / "search.json"
    source = tmp_path / "sample.json"
    source.write_text(text, encoding="utf-8")
    assert recovery.recover(source, target)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == [source]


def test_recovery_and_tab_strip():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as play:
        try:
            browser = play.chromium.launch(channel="chromium")
        except api.Error as exc:
            pytest.skip(str(exc))
        page = browser.new_page(viewport={"width": 960, "height": 680})
        page.evaluate("""() => {window.sent = []; window.chrome = window.chrome || {};
            window.chrome.webview = {postMessage:m=>sent.push(m),addEventListener:(name,f)=>window.receive=f}}""")
        page.set_content(recovery.PAGE)
        assert page.evaluate("sent[0].action") == "ready"
        page.evaluate("receive({data:{found:'backup.json',target:'search.json'}})")
        page.get_by_text("Использовать копию").click()
        assert page.evaluate("sent.at(-1).action") == "restore"
        page.set_content(shell_ui.PAGE)
        data = {"mode": "browser", "type": "state", "bot": {"level": "ok", "text": "OK"},
                "tabs": [{"id": str(i), "title": f"Board {i}", "active": i == 19,
                          "url": "https://board.test", "pinned": True} for i in range(20)]}
        page.evaluate("data=>receive({data})", data)
        assert page.locator("#tabs").evaluate("el=>el.scrollLeft") > 0
        page.locator("#find").fill("board 15")
        assert page.locator(".tab:visible").count() == 1
        page.locator("#find").press("Enter")
        assert page.evaluate("sent.at(-1)") == {"type": "tab.select", "id": "15"}
        browser.close()


def test_local_build_keeps_existing_desktop_copy(monkeypatch):
    from navisphere.app import build
    monkeypatch.setattr(build.sys, "argv", ["build", "--local"])
    monkeypatch.setattr(build, "command", lambda root: ["mock-build"])
    monkeypatch.setattr(build.subprocess, "call", lambda args: 0)
    monkeypatch.setattr(build, "desktop", lambda: pytest.fail("Desktop must stay untouched"))
    assert build.main() == 0


def test_suggest_previous_folder_with_existing_env(tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    (old / ".env").touch()
    (old / "search.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    record = tmp_path / "install.json"
    record.write_text(json.dumps({"app_dir": str(old)}), encoding="utf-8")
    monkeypatch.setenv("NAVISPHERE_INSTALL_FILE", str(record))
    current = tmp_path / "new"
    current.mkdir()
    (current / ".env").touch()
    assert recovery.candidate(current, current / "search.json") == old / "search.json"

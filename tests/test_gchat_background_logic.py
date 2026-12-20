"""Фон расширения без браузера: кто держит вкладку и какие вкладки он трогает.

Настоящая «замёрзшая» вкладка в тесте не получается, поэтому `chrome` здесь подставной, а код
расширения — тот самый, что уходит в папку `gchat-extension`.
"""

import json
import shutil
import subprocess

import pytest

from navisphere.gchat_background import BACKGROUND_JS, CHAT_JS

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="нет node")

BROWSER = r"""
const calls = {attach: [], detach: [], query: 0, reload: [], create: []};
const activated = [];
let tabs = [];
const frozen = new Set();
const never = new Promise(() => {});
globalThis.self = globalThis;
globalThis.NAVISPHERE = {port: 1, key: 'k'};
globalThis.importScripts = () => {};
globalThis.WebSocket = class { static OPEN = 1; readyState = 0; send() {} };
const on = {addListener() {}};
globalThis.chrome = {
  runtime: {getManifest: () => ({version: 't'}), onMessage: on, onStartup: on, onInstalled: on},
  alarms: {create() {}, onAlarm: on},
  debugger: {
    attach: async ({tabId}) => {
      if (calls.attach.length > calls.detach.length) throw new Error('Another debugger is already attached');
      calls.attach.push(tabId);
      await new Promise((resolve) => setTimeout(resolve, 5));
      frozen.delete(tabId);
    },
    detach: async ({tabId}) => { calls.detach.push(tabId); },
    sendCommand: async () => {}, onDetach: on,
  },
  scripting: {executeScript: ({target}) => frozen.has(target.tabId) ? never
    : Promise.resolve([{frameId: 0, result: 100}])},
  tabs: {query: async () => { calls.query++; return tabs; }, get: async (id) => tabs.find((tab) => tab.id === id),
         update: async () => {}, reload: async (id) => { calls.reload.push(id); }, onUpdated: on, onRemoved: on,
         create: async ({url}) => {
           calls.create.push(url);
           const tab = {id: 100 + calls.create.length, url, active: false, status: 'complete'};
           tabs.push(tab);
           return tab;
         },
         onActivated: {addListener: (tell) => activated.push(tell)}},
};
"""
FAST = {"const HOLD_MS = 1500;": "const HOLD_MS = 60;", "const FROZEN_MS = 1500;": "const FROZEN_MS = 40;",
        "const YOURS_MS = 5000;": "const YOURS_MS = 60;"}


def run(scenario):
    """Код расширения и сценарий — в одном файле; сценарий возвращает то, что проверяем."""
    code = BACKGROUND_JS
    for slow, quick in FAST.items():
        assert code.count(slow) == 1, slow
        code = code.replace(slow, quick)
    script = (BROWSER + CHAT_JS + code + "\n(async () => {" + scenario + "\n})().then((found) => {"
              "console.log(JSON.stringify(found)); process.exit(0); },"
              "(error) => { console.error(error); process.exit(1); });")
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout)


def test_a_tab_held_by_two_is_let_go_only_after_both():
    """Проверка «готов ли чат» и отправка сошлись на одной вкладке: вторая не срывается."""
    found = run("""
      await Promise.all([hold(7), hold(7)]);
      const attached = calls.attach.length;
      letGo(7);
      await sleep(150);
      const early = calls.detach.length;
      letGo(7);
      await sleep(150);
      return {attached, early, late: calls.detach.length};
    """)
    assert found == {"attached": 1, "early": 0, "late": 1}


def test_a_failed_hold_can_be_tried_again():
    found = run("""
      calls.attach.push(99);                       // в этой вкладке открыт DevTools
      const first = await hold(7).then(() => 'held', (error) => 'refused');
      calls.attach.length = 0;                     // закрыли
      const second = await hold(7).then(() => 'held', (error) => 'refused');
      return {first, second};
    """)
    assert found == {"first": "refused", "second": "held"}


def test_a_sleeping_tab_of_the_person_is_not_asked_again_and_again():
    found = run("""
      tabs = [{id: 3, url: 'https://chat.google.com/room/SLEEPsleep1', discarded: true, title: ''}];
      calls.query = 0;
      await report();
      await sleep(1700);
      return {asked: calls.query, reloaded: calls.reload};
    """)
    assert found == {"asked": 1, "reloaded": []}


@pytest.mark.parametrize("wanted, attached", [(True, [5]), (False, [])])
def test_only_a_brokers_frozen_tab_is_woken(wanted, attached):
    """Будим отладчиком — браузер при этом показывает полоску: ради чужих чатов незачем."""
    found = run("""
      const url = 'https://chat.google.com/room/FROZENfrozen1';
      tabs = [{id: 5, url, discarded: false, title: 'Mike - Chat', status: 'complete', autoDiscardable: false}];
      frozen.add(5);
      kept = %s ? [{key: 'FROZENfrozen1', url}] : [];
      await report();
      return calls.attach;
    """ % json.dumps(wanted))
    assert found == attached


def test_a_click_in_the_other_window_does_not_cancel_the_twin():
    """Чат брокера на одном мониторе, биржа на другом: щёлкнули там — пара всё равно откроется."""
    found = run("""
      const url = 'https://chat.google.com/room/UBERuber999';
      tabs = [{id: 5, url, active: true, status: 'complete', autoDiscardable: false},
              {id: 6, url: 'https://loads.example/', active: true, status: 'complete'}];
      kept = [{key: 'UBERuber999', url}];
      for (const tabId of [5, 6]) for (const tell of activated) tell({tabId});
      await sleep(300);
      return calls.create;
    """)
    assert found == ["https://chat.google.com/room/UBERuber999"]

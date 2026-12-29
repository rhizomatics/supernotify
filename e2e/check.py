"""Uses Supernotify as a household would, and checks what the phones and the hall screen get.

The phones register as the companion app does, but with their push address in this script."""

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from websockets.sync.client import connect

HA, CONFIG, OUT, VERSION = "http://127.0.0.1:8123", os.environ["CONFIG"], os.environ["OUT"], os.environ["VERSION"]
FLOW, OPTIONS = "/api/config/config_entries/flow", "/api/config/config_entries/options/flow"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
PHONES = {"alex": ("Android", "Google", "Pixel 9"), "sam": ("iOS", "Apple", "iPhone17,1")}
pushes, results, issues, tokens = [], [], {}, {}


class Push(BaseHTTPRequestHandler):
    def reply(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        pushes.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.reply(201, "application/json", b"{}")

    def do_GET(self):
        self.reply(200, "image/png", PNG)

    def log_message(self, *args: object):
        pass


def http(path, body=None, who="alex", form=False):
    data = None if body is None else (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
    headers = {} if form else {"Content-Type": "application/json"}
    if who in tokens:
        headers["Authorization"] = f"Bearer {tokens[who]}"
    try:
        with urllib.request.urlopen(urllib.request.Request(HA + path, data, headers), timeout=30) as reply:
            raw = reply.read()
            return json.loads(raw) if "json" in reply.headers.get("Content-Type", "") else raw
    except urllib.error.HTTPError as err:
        raise AssertionError(f"{path}: {err.code} {err.read()[:300]}") from err


def ws(kind, **fields: object):
    with connect(HA.replace("http", "ws") + "/api/websocket", max_size=None) as sock:
        for message in ({"type": "auth", "access_token": tokens["alex"]}, {"id": 1, "type": kind, **fields}):
            sock.recv(timeout=10)  # auth_required, then auth_ok
            sock.send(json.dumps(message))
        reply = json.loads(sock.recv(timeout=30))
    assert reply["success"], f"{kind}: {reply}"
    return reply["result"]


def call(action, query="", **data: object):
    return http(f"/api/services/{action.replace('.', '/')}{query}", data)


def states():
    return {s["entity_id"]: s["state"] for s in http("/api/states")}


def services(domain):
    return next((s["services"] for s in http("/api/services") if s["domain"] == domain), {})


def entry():
    return next(e for e in http("/api/config/config_entries/entry") if e["domain"] == "supernotify")


def wait(what, condition, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if value := condition():
                return value
        except OSError, AssertionError:
            pass
        time.sleep(0.2)
    raise AssertionError(f"no {what} after {timeout}s")


def check(name, test):
    began, problem = time.time(), ""
    try:
        test()
    except Exception as err:  # carry on, so that every check is reported
        problem = f"\n      {type(err).__name__}: {err}"
    results.append(not problem)
    print(f"{'FAIL' if problem else 'PASS'}  {name}  ({time.time() - began:.1f}s){problem}", flush=True)


def sent(message, do, to=("alex", "sam")):
    """What the phones in `to` get from doing this, after checking that no other does, and none twice"""
    since = len(pushes)

    def got():
        return {who: [p for p in pushes[since:] if (p["push_token"], p["message"]) == (who, message)] for who in PHONES}

    do()
    wait(f"{message!r} on the phone of {' and '.join(to)}", lambda: all(got()[who] for who in to))
    time.sleep(0.5)
    counts = {who: len(found) for who, found in got().items()}
    assert counts == {who: int(who in to) for who in PHONES}, f"{message!r} sent {counts}"
    return [got()[who][0].get("data", {}) for who in to]


def token(who, code):
    data = {"grant_type": "authorization_code", "code": code, "client_id": HA + "/"}
    tokens[who] = http("/auth/token", data, who=None, form=True)["access_token"]


def onboard():
    wait("Home Assistant", lambda: http("/api/onboarding"), 120)
    client = {"client_id": HA + "/", "redirect_uri": HA + "/"}
    user = {"client_id": HA + "/", "name": "Alex", "username": "alex", "password": "made-up-1", "language": "en"}
    token("alex", http("/api/onboarding/users", user)["auth_code"])
    for step in ("core_config", "analytics", "integration"):
        http(f"/api/onboarding/{step}", client if step == "integration" else {})
    sam, login = (
        ws("config/auth/create", name="Sam", group_ids=["system-users"])["user"]["id"],
        {"username": "sam", "password": "made-up-2"},
    )
    ws("config/auth_provider/homeassistant/create", user_id=sam, **login)
    ws("person/create", name="Sam", user_id=sam, device_trackers=[])
    flow = http("/auth/login_flow", client | {"handler": ["homeassistant", None]}, who=None)["flow_id"]
    token("sam", http(f"/auth/login_flow/{flow}", login | {"client_id": HA + "/"}, who=None)["result"])
    for who, (os_name, maker, model) in PHONES.items():
        http(
            "/api/mobile_app/registrations",
            {
                "app_id": f"e2e.{who}",
                "app_name": "Home Assistant",
                "app_version": "2026.11.1",
                "device_id": who,
                "device_name": f"{who} phone",
                "manufacturer": maker,
                "model": model,
                "os_name": os_name,
                "os_version": "18",
                "supports_encryption": False,
                "app_data": {"push_token": who, "push_url": "http://127.0.0.1:9999/push"},
            },
            who=who,
        )
        wait(f"{who}'s phone", lambda who=who: f"mobile_app_{who}_phone" in services("notify"))


def submit(url, form, **changes: object):
    """Accept a form's defaults, as the UI does, other than these changes"""

    def defaults(schema):
        return {
            f["name"]: defaults(f["schema"]) if f.get("type") == "expandable" else f["default"]
            for f in schema
            if "default" in f or f.get("type") == "expandable"
        }

    done = http(f"{url}/{form['flow_id']}", defaults(form["data_schema"]) | changes)
    assert done["type"] == "create_entry", done
    loaded()


def switch_on_archive():
    menu = http(OPTIONS, {"handler": entry()["entry_id"]})
    submit(OPTIONS, http(f"{OPTIONS}/{menu['flow_id']}", {"next_step_id": "archive"}), enabled=True)


def loaded():
    wait("loaded entry", lambda: entry()["state"] == "loaded" and "notify" in services("supernotify"))
    with open(f"{CONFIG}/custom_components/supernotify/manifest.json", encoding="utf-8") as manifest:
        assert (found := json.load(manifest)["version"]) == VERSION.removeprefix("v"), f"the zip holds {found}"


def add_yaml():
    with (
        open(f"{CONFIG}/configuration.yaml", "a", encoding="utf-8") as config,
        open("supernotify.yaml", encoding="utf-8") as ours,
    ):
        config.write(ours.read())
    result = http("/api/config/core/check_config", {})
    assert result["result"] == "valid" and not result.get("warnings"), result


def restart():
    def up():
        try:
            return http("/api/config")["state"] == "RUNNING"
        except OSError:
            return False

    collect_issues()
    call("homeassistant.restart")
    wait("shutdown", lambda: not up(), 60)
    wait("restart", up, 90)
    loaded()


def restart_notifies(to):
    sent("Home Assistant has started up.", restart, to)


def everyone(message="Something went off in the basement"):
    sent(message, lambda: call("supernotify.notify", message=message))


def turn_on(name):
    return lambda: call("input_boolean.turn_on", entity_id=f"input_boolean.{name}")


def picture():
    for data in sent("Someone is at the front door", turn_on("front_doorbell")):
        assert data.get("image") and http(data["image"]).startswith(b"\x89PNG"), data


def garage():
    for data in sent("Garage door is on", turn_on("garage_door")):
        assert [a["action"] for a in data.get("actions", [])] == ["CLOSE_GARAGE_DOOR"], data
    wait("message on the hall screen", lambda: states()["input_text.hall_screen"] == "Garage door is on")


def rain():
    android, apple = sent("Its raining again", turn_on("rain"))
    assert (
        android.get("notification_icon") == "mdi:weather-pouring" and apple["push"]["interruption-level"] == "passive"
    ), (android, apple)


def smoke():
    android, apple = sent("Smoke in the kitchen", lambda: call("script.smoke_alarm"))
    assert android.get("channel") == "alarm_stream" and apple["push"]["interruption-level"] == "critical", (
        android,
        apple,
    )


def entities():
    now, registry = states(), ws("config/entity_registry/list")
    ours = {
        e["entity_id"]: now.get(e["entity_id"])
        for e in registry
        if e["platform"] == "supernotify" and not e["disabled_by"]
    }
    assert ours and not {None, "unavailable"} & set(ours.values()), ours


def daily_use(when):
    call("input_boolean.turn_off", entity_id="all")
    for name, test in {
        "automation notifies one person, on their phone only": lambda: sent(
            "Something is moving in the hallway", turn_on("hallway_motion"), ["sam"]
        ),
        "automation sends a picture that opens": picture,
        "scenario adds a button and the hall screen": garage,
        "alert notifies by a scenario's notify action": rain,
        "script sends a critical alert by notify.supernotify": smoke,
        "script notifies a recipient's notify entity": lambda: sent(
            "Your bin needs to go out", lambda: call("script.bin_day"), ["alex"]
        ),
        "a message repeated is sent once": lambda: sent(
            "Dinner is ready", lambda: [call("supernotify.notify", message="Dinner is ready") for _ in range(2)]
        ),
        "all its entities are available": entities,
    }.items():
        check(f"{when}: {name}", test)


def archive_kept():
    found = call("supernotify.enquire_archive", "?return_response", limit=100)["service_response"]["notifications"]
    assert "Smoke in the kitchen" in [n["message"] for n in found], f"{len(found)} archived, without the smoke alarm"


def collect_issues():
    issues.update({(i["domain"], i["issue_id"]): i for i in ws("repairs/list_issues")["issues"]})


def no_repairs():
    collect_issues()  # those of homeassistant_alerts are news from the Home Assistant project
    ours = [
        i
        for i in issues.values()
        if i["domain"] != "homeassistant_alerts"
        and re.search("supernotify|automation|script|alert|template", json.dumps(i))
    ]
    assert not ours, json.dumps(ours, indent=1)


def clean_log():
    log = subprocess.run(
        ["docker", "logs", "ha"], check=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ).stdout
    records = re.split(r"\n(?=\d{4}-\d\d-\d\d |\[\d\d:)", re.sub(r"\x1b\[[\d;]*m", "", log))
    ours = [
        r
        for r in records
        if re.match(r"\S+ \S+ (WARNING|ERROR|CRITICAL)", r)
        and re.search(r"supernotify|components\.(automation|script|alert|template|notify|mobile_app)", r)
        and "custom integration supernotify which has not been tested" not in r  # said of every custom one
        and "Failed to call notify.its_raining_again" not in r
    ]  # as rain_alert.md says, if raining at a restart
    assert not ours, "\n".join(ours)


started = time.time()
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 9999), Push).serve_forever, daemon=True).start()
onboard()
print(f"Onboarded, with two phones, after {time.time() - started:.0f}s", flush=True)
check("set up from the UI, accepting the defaults", lambda: submit(FLOW, http(FLOW, {"handler": "supernotify"})))
check("new install notifies everyone, with no YAML", everyone)
check("archive switched on in the options", switch_on_archive)
check("YAML from the docs is valid", add_yaml)
check("restart with the YAML, and be told of it", lambda: restart_notifies(["alex", "sam"]))
daily_use("with YAML")
check("switch a recipient off", lambda: call("switch.turn_off", entity_id="switch.supernotify_recipient_sam"))
check("restart again, telling only who is still on", lambda: restart_notifies(["alex"]))
check("switch the recipient on again", lambda: call("switch.turn_on", entity_id="switch.supernotify_recipient_sam"))
check("archive is kept over a restart", archive_kept)
daily_use("after restart")
check("reload, then notify everyone", lambda: [call("supernotify.reload"), loaded(), everyone()])
check("diagnostics download", lambda: http(f"/api/diagnostics/config_entry/{entry()['entry_id']}")["data"])
check("no repair issues", no_repairs)
check("no warnings or errors in the log", clean_log)
print(f"{results.count(True)} passed, {results.count(False)} failed in {time.time() - started:.0f}s")
sys.exit(0 if all(results) else 1)

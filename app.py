import os
import re
import time
import json
import copy
import logging
import threading
from datetime import datetime
import requests
import urllib3
from flask import Flask, render_template, request, jsonify

# Suppress insecure request warnings for local network devices with self-signed certs
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from display_driver import LCDDisplayDriver

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("NetMonitorWeb")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

app = Flask(__name__, template_folder=os.path.join(BASE_DIR, "templates"))

config_lock = threading.Lock()
state_lock = threading.Lock()
lcd_lock = threading.Lock()
control_lock = threading.Lock()
wake = threading.Event()

_config_cache = {"mtime": None, "data": None}

ITEM_DEFAULTS = {
    "id": "",
    "name": "Screen",
    "enabled": True,
    "url": "",
    "http_method": "GET",
    "json_path": "",
    "auth_header": "",
    "verify_ssl": False,
    "interval_sec": 15,
    "format_line1": "Monitor",
    "format_line2": "{val}",
    "threshold_type": "number",
    "operator": "less_is_good",
    "good_val": "",
    "warn_val": "",
    "good_color": "green",
    "warn_color": "yellow",
    "bad_color": "red",
}

DEFAULT_CONFIG = {
    "rotate_sec": 8,
    "lcdwrite_path": "",
    "items": [],
}

OPERATORS = {
    "not_empty",
    "less_is_good",
    "greater_is_good",
    "range_is_good",
    "exact_match",
    "contains",
}

PRESETS = {
    "home_assistant": {
        "name": "Home Assistant Entity (Temperature)",
        "url": "http://homeassistant.local:8123/api/states/sensor.living_room_temperature",
        "json_path": "state",
        "auth_header": "Bearer YOUR_LONG_LIVED_ACCESS_TOKEN",
        "format_line1": "Living Room",
        "format_line2": "{val} deg F",
        "threshold_type": "number",
        "operator": "less_is_good",
        "good_val": "74",
        "warn_val": "78",
        "interval_sec": 30,
        "verify_ssl": False,
    },
    "pihole": {
        "name": "Pi-hole Ads Blocked %",
        "url": "http://pi.hole/admin/api.php?summary",
        "json_path": "ads_percentage_today",
        "auth_header": "",
        "format_line1": "Pi-hole Block %",
        "format_line2": "Blocked: {val}%",
        "threshold_type": "number",
        "operator": "greater_is_good",
        "good_val": "15",
        "warn_val": "5",
        "interval_sec": 60,
        "verify_ssl": False,
    },
    "ping_gateway": {
        "name": "HTTP Gateway Ping / Health",
        "url": "http://<gateway-ip>",
        "json_path": "",
        "auth_header": "",
        "format_line1": "Router Online",
        "format_line2": "HTTP Code: {val}",
        "threshold_type": "number",
        "operator": "less_is_good",
        "good_val": "299",
        "warn_val": "499",
        "interval_sec": 10,
        "verify_ssl": False,
    },
    "crypto_bitcoin": {
        "name": "Bitcoin USD Price",
        "url": "https://api.coincap.io/v2/assets/bitcoin",
        "json_path": "data.priceUsd",
        "auth_header": "",
        "format_line1": "Bitcoin USD",
        "format_line2": "${val}",
        "threshold_type": "number",
        "operator": "greater_is_good",
        "good_val": "50000",
        "warn_val": "30000",
        "interval_sec": 60,
        "verify_ssl": True,
    },
    "birdnet_go": {
        "name": "BirdNET-Go (Last Bird)",
        "url": "http://<BIRDNET_IP>:8080/api/v2/detections/recent?limit=1",
        "json_path": "[0].commonName",
        "auth_header": "",
        "format_line1": "Last Bird:",
        "format_line2": "{val}",
        "threshold_type": "string",
        "operator": "not_empty",
        "good_val": "",
        "warn_val": "",
        "interval_sec": 15,
        "verify_ssl": False,
    },
}

current_state = {
    "last_polled": None,
    "last_value": "--",
    "evaluated_color": "green",
    "display_line1": "Initializing...",
    "display_line2": "Starting up",
    "status": "idle",
    "error_message": None,
    "active_id": None,
    "active_name": "",
    "active_pos": 0,
    "active_total": 0,
    "items": {},
}

runtime = {
    "current_id": None,
    "next_rotate": 0.0,
    "rotate_armed": False,
    "enabled_count": -1,
}

control = {
    "reset": False,
    "force_poll": False,
    "pause_until": 0.0,
}

item_cache = {}
last_pushed = None

MAX_ITEMS = 24
MAX_TEMPLATES = 40
TEMPLATE_FIELDS = (
    "id",
    "name",
    "url",
    "http_method",
    "json_path",
    "auth_header",
    "verify_ssl",
    "interval_sec",
    "format_line1",
    "format_line2",
    "threshold_type",
    "operator",
    "good_val",
    "warn_val",
    "good_color",
    "warn_color",
    "bad_color",
)


def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def normalize_item(raw, index):
    if not isinstance(raw, dict):
        raw = {}
    item = dict(ITEM_DEFAULTS)
    item.update(raw)
    item_id = re.sub(r"[^A-Za-z0-9_-]", "", str(item.get("id") or "").strip())
    item["id"] = item_id or "screen-%d" % (index + 1)
    item["name"] = str(item.get("name") or ("Screen %d" % (index + 1)))[:48]
    item["enabled"] = _as_bool(item.get("enabled"), True)
    item["url"] = str(item.get("url") or "").strip()
    item["http_method"] = "POST" if str(item.get("http_method") or "GET").upper() == "POST" else "GET"
    item["json_path"] = str(item.get("json_path") or "").strip()
    item["auth_header"] = str(item.get("auth_header") or "")
    item["verify_ssl"] = _as_bool(item.get("verify_ssl"), False)
    item["format_line1"] = str(item.get("format_line1") if item.get("format_line1") is not None else "Monitor")[:32]
    item["format_line2"] = str(item.get("format_line2") if item.get("format_line2") is not None else "{val}")[:32]
    operator = str(item.get("operator") or "not_empty")
    if operator not in OPERATORS:
        operator = "not_empty"
    item["operator"] = operator
    item["threshold_type"] = "string" if operator in ("exact_match", "contains", "not_empty") else "number"
    item["good_val"] = "" if item.get("good_val") is None else str(item.get("good_val"))
    item["warn_val"] = "" if item.get("warn_val") is None else str(item.get("warn_val"))
    item["good_color"] = str(item.get("good_color") or "green")
    item["warn_color"] = str(item.get("warn_color") or "yellow")
    item["bad_color"] = str(item.get("bad_color") or "red")
    try:
        item["interval_sec"] = max(5, int(item.get("interval_sec") or 15))
    except (TypeError, ValueError):
        item["interval_sec"] = 15
    return item


def normalize_template(raw, index):
    item = normalize_item(raw if isinstance(raw, dict) else {}, index)
    supplied_id = ""
    if isinstance(raw, dict):
        supplied_id = re.sub(r"[^A-Za-z0-9_-]", "", str(raw.get("id") or "").strip())
    if supplied_id:
        item["id"] = supplied_id
    elif not str(item.get("id") or "").startswith("tpl-"):
        item["id"] = "tpl-%d" % (index + 1)
    return {key: item[key] for key in TEMPLATE_FIELDS}


def legacy_item(data):
    raw = {}
    for key in ITEM_DEFAULTS:
        if key in data:
            raw[key] = data[key]
    raw["id"] = "screen-1"
    raw["enabled"] = True
    raw["name"] = data.get("name") or "Screen 1"
    raw["interval_sec"] = data.get("interval_sec") or 15
    return normalize_item(raw, 0)


def normalize_config(data):
    if not isinstance(data, dict):
        data = {}
    try:
        rotate_sec = max(3, int(data.get("rotate_sec") or 8))
    except (TypeError, ValueError):
        rotate_sec = 8

    if "items" not in data:
        raw_items = [legacy_item(data)] if data.get("url") else []
    else:
        raw_items = data.get("items") or []
        if not isinstance(raw_items, list):
            raw_items = []

    items = []
    seen = set()
    for index, raw in enumerate(raw_items[:MAX_ITEMS]):
        item = normalize_item(raw, index)
        if item["id"] in seen:
            item["id"] = "%s-%d" % (item["id"], index + 1)
        seen.add(item["id"])
        items.append(item)

    raw_templates = data.get("templates") or []
    if not isinstance(raw_templates, list):
        raw_templates = []
    templates = []
    seen_templates = set()
    for index, raw in enumerate(raw_templates[:MAX_TEMPLATES]):
        if not isinstance(raw, dict):
            continue
        template = normalize_template(raw, index)
        if template["id"] in seen_templates:
            template["id"] = "%s-%d" % (template["id"], index + 1)
        seen_templates.add(template["id"])
        templates.append(template)

    return {
        "rotate_sec": rotate_sec,
        "lcdwrite_path": str(data.get("lcdwrite_path") or ""),
        "items": items,
        "templates": templates,
    }


def load_config():
    with config_lock:
        mtime = None
        if os.path.exists(CONFIG_FILE):
            try:
                mtime = os.path.getmtime(CONFIG_FILE)
            except OSError:
                mtime = None
        if _config_cache["data"] is not None and _config_cache["mtime"] == mtime:
            return copy.deepcopy(_config_cache["data"])

        data = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as handle:
                    data = json.load(handle)
            except Exception as exc:
                logger.error("Error loading %s: %s", CONFIG_FILE, exc)
                data = {}
        normalized = normalize_config(data)
        _config_cache["mtime"] = mtime
        _config_cache["data"] = normalized
        return copy.deepcopy(normalized)


def save_config(incoming):
    with config_lock:
        try:
            base = {}
            if os.path.exists(CONFIG_FILE):
                try:
                    with open(CONFIG_FILE, "r") as handle:
                        loaded = json.load(handle)
                        if isinstance(loaded, dict):
                            base = loaded
                except Exception:
                    base = {}
            if isinstance(incoming, dict):
                merged = dict(base)
                merged.update(incoming)
            else:
                merged = base
            normalized = normalize_config(merged)
            with open(CONFIG_FILE, "w") as handle:
                json.dump(normalized, handle, indent=2)
            try:
                _config_cache["mtime"] = os.path.getmtime(CONFIG_FILE)
            except OSError:
                _config_cache["mtime"] = None
            _config_cache["data"] = normalized
            return True
        except Exception as exc:
            logger.error("Error saving %s: %s", CONFIG_FILE, exc)
            return False


def request_refresh(reset_rotation):
    with control_lock:
        control["force_poll"] = True
        if reset_rotation:
            control["reset"] = True
    wake.set()


current_cfg = load_config()
lcd = LCDDisplayDriver(binary_path=current_cfg.get("lcdwrite_path") or None)


def ensure_lcd(cfg):
    global lcd
    path = cfg.get("lcdwrite_path") or None
    if path and path != lcd.binary_path:
        with lcd_lock:
            lcd = LCDDisplayDriver(binary_path=path)


def extract_json_value(data, path):
    """
    Parses dot-notation and array indices like:
    '[0].commonName', '0.commonName', 'commonName', or 'data[0].metric.val'
    """
    path = (path or "").strip()
    if not path:
        return data

    if isinstance(data, (list, tuple)) and len(data) > 0 and not (path.startswith("[") or path.split(".")[0].isdigit()):
        data = data[0]

    parts = re.split(r"\.|\b(?=\[)", path)
    current = data
    for part in parts:
        if not part:
            continue
        if part.startswith("[") and part.endswith("]"):
            idx = int(part[1:-1])
            current = current[idx]
        elif part.isdigit() and isinstance(current, (list, tuple)):
            current = current[int(part)]
        else:
            current = current[part]
    return current


def evaluate_threshold(val, cfg):
    t_type = cfg.get("threshold_type", "number")
    operator = cfg.get("operator", "less_is_good")
    good_color = cfg.get("good_color", "green")
    warn_color = cfg.get("warn_color", "yellow")
    bad_color = cfg.get("bad_color", "red")

    if operator == "not_empty":
        str_val = str(val).strip().lower()
        if str_val and str_val not in ["", "none", "null", "err", "--", "undefined", "unknown"]:
            return good_color
        return bad_color

    if t_type == "number":
        try:
            val_cleaned = str(val).replace("$", "").replace("%", "").replace(",", "").strip()
            num = float(val_cleaned)
            good_val = float(cfg.get("good_val", 0))
            warn_val = float(cfg.get("warn_val", 0))

            if operator == "less_is_good":
                if num <= good_val:
                    return good_color
                if num <= warn_val:
                    return warn_color
                return bad_color

            if operator == "greater_is_good":
                if num >= good_val:
                    return good_color
                if num >= warn_val:
                    return warn_color
                return bad_color

            if operator == "range_is_good":
                low = min(good_val, warn_val)
                high = max(good_val, warn_val)
                if low <= num <= high:
                    return good_color
                return bad_color
        except Exception as exc:
            logger.warning("Failed numeric comparison: %s", exc)
            return bad_color

    else:
        str_val = str(val).strip().lower()
        good_str = str(cfg.get("good_val", "")).strip().lower()
        warn_str = str(cfg.get("warn_val", "")).strip().lower()

        if operator == "exact_match":
            if str_val == good_str:
                return good_color
            if warn_str and str_val == warn_str:
                return warn_color
            return bad_color

        if operator == "contains":
            if good_str and good_str in str_val:
                return good_color
            if warn_str and warn_str in str_val:
                return warn_color
            return bad_color

    return bad_color


def apply_template(line1, line2, raw_val):
    if isinstance(raw_val, dict):
        primary_val = (
            raw_val.get("commonName")
            or raw_val.get("name")
            or raw_val.get("species")
            or raw_val.get("value")
            or raw_val.get("state")
            or str(raw_val)
        )
        formatted_val = str(primary_val)
        line1_rendered = line1.replace("{val}", formatted_val)
        line2_rendered = line2.replace("{val}", formatted_val)
        for key, value in raw_val.items():
            value_str = ("%.2f" % value) if isinstance(value, float) else str(value)
            token = "{%s}" % key
            line1_rendered = line1_rendered.replace(token, value_str)
            line2_rendered = line2_rendered.replace(token, value_str)
        return formatted_val, line1_rendered, line2_rendered

    if isinstance(raw_val, float):
        formatted_val = "%.2f" % raw_val
    else:
        formatted_val = str(raw_val)
    return formatted_val, line1.replace("{val}", formatted_val), line2.replace("{val}", formatted_val)


def with_page_marker(line, pos, total):
    clean = "".join(ch for ch in str(line or "") if 32 <= ord(ch) <= 126)
    if total <= 1:
        return clean[:16]
    marker = "%d/%d" % (pos, total)
    room = 16 - len(marker) - 1
    if room < 1:
        return marker[:16]
    return "%s %s" % (clean[:room].ljust(room), marker)


def result_record(line1, line2, color, value, error=None):
    return {
        "line1": line1,
        "line2": line2,
        "color": color,
        "value": value,
        "error": error,
        "polled": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_mono": time.monotonic(),
    }


def fetch_item(item):
    """Fetch one screen and return the lines to show, without talking to the LCD."""
    line1 = item.get("format_line1") or item.get("name") or "Screen"
    line2 = item.get("format_line2") or "{val}"
    bad = item.get("bad_color", "red")

    if not item.get("url"):
        return result_record(line1, "Set a URL", "yellow", "--", "No URL")

    try:
        headers = {}
        if item.get("auth_header"):
            headers["Authorization"] = item.get("auth_header")

        method = item.get("http_method", "GET").upper()
        verify_ssl = bool(item.get("verify_ssl", False))
        if method == "POST":
            resp = requests.post(item["url"], headers=headers, timeout=6, verify=verify_ssl)
        else:
            resp = requests.get(item["url"], headers=headers, timeout=6, verify=verify_ssl)

        json_path = item.get("json_path", "").strip()
        if json_path:
            raw_val = extract_json_value(resp.json(), json_path)
        else:
            content_type = resp.headers.get("Content-Type", "")
            if "application/json" in content_type:
                json_data = resp.json()
                if isinstance(json_data, (list, tuple)) and len(json_data) > 0:
                    raw_val = json_data[0]
                elif isinstance(json_data, (int, float, str, bool, dict)):
                    raw_val = json_data
                else:
                    raw_val = resp.status_code
            else:
                text = resp.text.strip()
                if len(text) <= 32 and "\n" not in text:
                    raw_val = text
                else:
                    raw_val = resp.status_code

        formatted_val, line1_rendered, line2_rendered = apply_template(line1, line2, raw_val)
        color = evaluate_threshold(formatted_val, item)
        return result_record(line1_rendered, line2_rendered, color, formatted_val, None)

    except requests.exceptions.SSLError as ssl_err:
        logger.warning("SSL error for %s: %s", item.get("name"), ssl_err)
        return result_record("SSL Cert Error", "SelfSigned Cert", bad, "SSL ERR", "SSL Error")
    except requests.exceptions.Timeout:
        return result_record("Timeout Error", "Host Unreachable", bad, "TIMEOUT", "Timeout")
    except requests.exceptions.ConnectionError:
        return result_record("Conn Error", "Check Target IP", bad, "CONN ERR", "Connection error")
    except requests.exceptions.RequestException as req_err:
        logger.warning("Request error for %s: %s", item.get("name"), req_err)
        return result_record("Fetch Error", "HTTP Request Fail", bad, "ERR", "Request failed")
    except Exception as exc:
        logger.warning("Parse error for %s: %s", item.get("name"), exc)
        return result_record("Parse Error", str(exc), bad, "ERR", "Parse error")


def item_is_due(item, now_mono):
    rec = item_cache.get(item["id"])
    if not rec:
        return True
    return (now_mono - rec.get("fetched_mono", 0)) >= int(item.get("interval_sec") or 15)


def loading_record(item):
    return {
        "line1": item.get("format_line1") or item.get("name") or "Screen",
        "line2": "Loading...",
        "color": "cyan",
        "value": "...",
        "error": None,
        "polled": None,
        "fetched_mono": 0,
    }


def publish_item_status():
    summary = {}
    for item_id, rec in item_cache.items():
        summary[item_id] = {
            "value": rec.get("value"),
            "color": rec.get("color"),
            "error": rec.get("error"),
            "polled": rec.get("polled"),
        }
    with state_lock:
        current_state["items"] = summary


def push_display(line1, line2, color, value, polled, error, active_id, active_name, pos, total):
    global last_pushed
    with control_lock:
        if time.time() < control["pause_until"]:
            return False

    signature = (line1, line2, color, active_id)
    if signature == last_pushed:
        with state_lock:
            current_state["last_value"] = value
            current_state["last_polled"] = polled
            current_state["error_message"] = error
            current_state["status"] = "ok" if not error else "error"
        return True

    with lcd_lock:
        lcd.set_display(line1, line2, color)
    last_pushed = signature
    with state_lock:
        current_state["display_line1"] = line1
        current_state["display_line2"] = line2
        current_state["evaluated_color"] = color
        current_state["last_value"] = value
        current_state["last_polled"] = polled
        current_state["error_message"] = error
        current_state["status"] = "ok" if not error else "error"
        current_state["active_id"] = active_id
        current_state["active_name"] = active_name
        current_state["active_pos"] = pos
        current_state["active_total"] = total
    return True


def show_screen(item, pos, total):
    rec = item_cache.get(item["id"]) or loading_record(item)
    line1 = with_page_marker(rec.get("line1"), pos, total)
    line2 = rec.get("line2") or ""
    push_display(
        line1,
        line2,
        rec.get("color") or "green",
        rec.get("value"),
        rec.get("polled"),
        rec.get("error"),
        item["id"],
        item.get("name") or "",
        pos,
        total,
    )


def poller_thread_worker():
    logger.info("Background polling worker started.")
    time.sleep(1)
    while True:
        try:
            cfg = load_config()
            ensure_lcd(cfg)
            items = cfg.get("items") or []
            enabled = [item for item in items if item.get("enabled")]
            enabled_ids = [item["id"] for item in enabled]
            known_ids = set(item["id"] for item in items)

            with control_lock:
                reset = control["reset"]
                force = control["force_poll"]
                control["reset"] = False
                control["force_poll"] = False

            if reset:
                runtime["current_id"] = enabled_ids[0] if enabled_ids else None
                runtime["rotate_armed"] = False

            if force:
                for item_id in enabled_ids:
                    item_cache.pop(item_id, None)

            for stale_id in list(item_cache.keys()):
                if stale_id not in known_ids:
                    item_cache.pop(stale_id, None)

            now_mono = time.monotonic()
            current = None
            if runtime["current_id"] in enabled_ids:
                current = enabled[enabled_ids.index(runtime["current_id"])]
            elif enabled:
                runtime["current_id"] = enabled[0]["id"]
                current = enabled[0]
                runtime["rotate_armed"] = False

            target = None
            if current and item_is_due(current, now_mono):
                target = current
            else:
                for item in enabled:
                    if item_is_due(item, now_mono):
                        target = item
                        break

            if target:
                logger.info("Polling %s", target.get("name") or target.get("url"))
                item_cache[target["id"]] = fetch_item(target)

            publish_item_status()

            rotate_sec = int(cfg.get("rotate_sec") or 8)
            if len(enabled) != runtime["enabled_count"]:
                runtime["enabled_count"] = len(enabled)
                runtime["rotate_armed"] = False

            if not enabled:
                runtime["current_id"] = None
                push_display("No screens on", "Enable an item", "yellow", "--", None, None, None, "", 0, 0)
            else:
                if runtime["current_id"] not in enabled_ids:
                    runtime["current_id"] = enabled_ids[0]
                    runtime["rotate_armed"] = False

                if len(enabled) == 1:
                    runtime["next_rotate"] = time.monotonic() + rotate_sec
                    runtime["rotate_armed"] = True
                elif runtime["rotate_armed"] and time.monotonic() >= runtime["next_rotate"]:
                    index = enabled_ids.index(runtime["current_id"])
                    runtime["current_id"] = enabled_ids[(index + 1) % len(enabled_ids)]
                    runtime["next_rotate"] = time.monotonic() + rotate_sec
                    logger.info(
                        "Showing screen %s (%d/%d)",
                        runtime["current_id"],
                        enabled_ids.index(runtime["current_id"]) + 1,
                        len(enabled_ids),
                    )
                elif not runtime["rotate_armed"]:
                    runtime["next_rotate"] = time.monotonic() + rotate_sec
                    runtime["rotate_armed"] = True

                pos = enabled_ids.index(runtime["current_id"]) + 1
                show_screen(enabled[pos - 1], pos, len(enabled))
        except Exception as exc:
            logger.error("Unexpected error in polling loop: %s", exc)

        wake.wait(0.35)
        wake.clear()


@app.route("/")
def index():
    cfg = load_config()
    return render_template("index.html", config=cfg, presets=PRESETS)


@app.route("/api/status", methods=["GET"])
def api_status():
    with state_lock:
        return jsonify(copy.deepcopy(current_state))


@app.route("/api/config", methods=["GET"])
def api_get_config():
    return jsonify(load_config())


@app.route("/api/config", methods=["POST"])
def api_save_config():
    data = request.json or {}
    success = save_config(data)
    if success:
        request_refresh(reset_rotation=True)
        return jsonify({"status": "saved", "message": "Screens saved. Rotation updated.", "config": load_config()})
    return jsonify({"status": "error", "message": "Failed to save configuration."}), 500


@app.route("/api/test", methods=["POST"])
def api_test_display():
    """Sends immediate test text and color to the LCD, then pauses rotation briefly."""
    global last_pushed
    data = request.json or {}
    line1 = data.get("line1", "Test Mode")
    line2 = data.get("line2", "Status OK")
    color = data.get("color", "green")

    with control_lock:
        control["pause_until"] = time.time() + 12
    with lcd_lock:
        success = lcd.set_display(line1, line2, color)
    last_pushed = None
    with state_lock:
        current_state["display_line1"] = line1
        current_state["display_line2"] = line2
        current_state["evaluated_color"] = color
        current_state["active_name"] = "Backlight test"
        current_state["error_message"] = None
    return jsonify({"status": "success" if success else "failed", "color": color})


@app.route("/api/poll_now", methods=["POST"])
def api_poll_now():
    request_refresh(reset_rotation=False)
    return jsonify({"status": "polling_started"})


@app.route("/api/presets", methods=["GET"])
def api_presets():
    return jsonify(PRESETS)


@app.route("/api/templates", methods=["POST"])
def api_save_templates():
    """Stores user-made templates without restarting the screen rotation."""
    incoming = request.json or {}
    current = load_config()
    current["templates"] = incoming.get("templates") or []
    if save_config(current):
        return jsonify({"status": "saved", "templates": load_config().get("templates") or []})
    return jsonify({"status": "error", "message": "Failed to save templates."}), 500


if __name__ == "__main__":
    worker = threading.Thread(target=poller_thread_worker, daemon=True)
    worker.start()

    port = int(os.environ.get("PORT", 5000))
    logger.info("Starting NetMonitor Web Dashboard on port %s...", port)
    app.run(host="0.0.0.0", port=port, debug=False)

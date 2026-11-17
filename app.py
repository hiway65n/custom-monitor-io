import os
import re
import time
import json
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

# Global State
config_lock = threading.Lock()
state_lock = threading.Lock()

current_state = {
    "last_polled": None,
    "last_value": "--",
    "evaluated_color": "green",
    "display_line1": "Initializing...",
    "display_line2": "Starting up",
    "status": "idle",
    "error_message": None
}

DEFAULT_CONFIG = {
    "mode": "api",
    "name": "Custom Metric Monitor",
    "url": "https://api.github.com",
    "http_method": "GET",
    "json_path": "",
    "auth_header": "",
    "verify_ssl": False,
    "interval_sec": 15,
    "format_line1": "API Status",
    "format_line2": "Resp: {val}",
    "threshold_type": "number",
    "operator": "less_is_good",
    "good_val": "299",
    "warn_val": "499",
    "good_color": "green",
    "warn_color": "yellow",
    "bad_color": "red",
    "lcdwrite_path": ""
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
        "interval_sec": 30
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
        "interval_sec": 60
    },
    "ping_gateway": {
        "name": "HTTP Gateway Ping / Health",
        "url": "http://192.168.1.1",
        "json_path": "",
        "auth_header": "",
        "format_line1": "Router Online",
        "format_line2": "HTTP Code: {val}",
        "threshold_type": "number",
        "operator": "less_is_good",
        "good_val": "299",
        "warn_val": "499",
        "interval_sec": 10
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
        "interval_sec": 60
    },
    "birdnet_go": {
        "name": "🐦 BirdNET-Go (Last Bird Identified)",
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
        "verify_ssl": False
    }
}

def load_config():
    with config_lock:
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    data = json.load(f)
                    return {**DEFAULT_CONFIG, **data}
            except Exception as e:
                logger.error(f"Error loading {CONFIG_FILE}: {e}")
        return DEFAULT_CONFIG.copy()

def save_config(new_config):
    with config_lock:
        try:
            merged = {**DEFAULT_CONFIG, **new_config}
            with open(CONFIG_FILE, "w") as f:
                json.dump(merged, f, indent=2)
            return True
        except Exception as e:
            logger.error(f"Error saving {CONFIG_FILE}: {e}")
            return False

# Initialize display driver
current_cfg = load_config()
lcd = LCDDisplayDriver(binary_path=current_cfg.get("lcdwrite_path") or None)

def extract_json_value(data, path):
    """
    Parses dot-notation and array indices like:
    '[0].commonName', '0.commonName', 'commonName', or 'data[0].metric.val'
    """
    path = (path or "").strip()
    if not path:
        return data

    # If root is a list and path doesn't start with an array index, default to first item
    if isinstance(data, (list, tuple)) and len(data) > 0 and not (path.startswith('[') or path.split('.')[0].isdigit()):
        data = data[0]

    parts = re.split(r'\.|\b(?=\[)', path)
    current = data
    for part in parts:
        if not part:
            continue
        if part.startswith('[') and part.endswith(']'):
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
            # Clean non-numeric characters if string
            val_cleaned = str(val).replace("$", "").replace("%", "").replace(",", "").strip()
            num = float(val_cleaned)
            good_val = float(cfg.get("good_val", 0))
            warn_val = float(cfg.get("warn_val", 0))

            if operator == "less_is_good":
                if num <= good_val:
                    return good_color
                elif num <= warn_val:
                    return warn_color
                else:
                    return bad_color

            elif operator == "greater_is_good":
                if num >= good_val:
                    return good_color
                elif num >= warn_val:
                    return warn_color
                else:
                    return bad_color

            elif operator == "range_is_good":
                # good if between good_val and warn_val
                low = min(good_val, warn_val)
                high = max(good_val, warn_val)
                if low <= num <= high:
                    return good_color
                return bad_color

        except Exception as e:
            logger.warning(f"Failed numeric comparison: {e}")
            return bad_color

    else:
        # String comparison
        str_val = str(val).strip().lower()
        good_str = str(cfg.get("good_val", "")).strip().lower()
        warn_str = str(cfg.get("warn_val", "")).strip().lower()

        if operator == "exact_match":
            if str_val == good_str:
                return good_color
            elif warn_str and str_val == warn_str:
                return warn_color
            return bad_color

        elif operator == "contains":
            if good_str in str_val:
                return good_color
            elif warn_str and warn_str in str_val:
                return warn_color
            return bad_color

    return bad_color

def perform_poll():
    global lcd
    cfg = load_config()

    # Re-init LCD driver if binary path changed
    if cfg.get("lcdwrite_path") and cfg.get("lcdwrite_path") != lcd.binary_path:
        lcd = LCDDisplayDriver(binary_path=cfg.get("lcdwrite_path"))

    url = cfg.get("url")
    if not url:
        return

    logger.info(f"Polling endpoint: {url}")
    line1 = cfg.get("format_line1", "Monitor")
    line2 = cfg.get("format_line2", "{val}")
    color = cfg.get("bad_color", "red")
    raw_val = "--"
    error = None

    start_time = time.time()
    try:
        headers = {}
        if cfg.get("auth_header"):
            headers["Authorization"] = cfg.get("auth_header")

        method = cfg.get("http_method", "GET").upper()
        verify_ssl = bool(cfg.get("verify_ssl", False))
        if method == "POST":
            resp = requests.post(url, headers=headers, timeout=8, verify=verify_ssl)
        else:
            resp = requests.get(url, headers=headers, timeout=8, verify=verify_ssl)

        # Check if user specified a json path
        json_path = cfg.get("json_path", "").strip()
        if json_path:
            json_data = resp.json()
            raw_val = extract_json_value(json_data, json_path)
        else:
            # If no json path, check content type
            content_type = resp.headers.get("Content-Type", "")
            if "application/json" in content_type:
                # Attempt to extract root, first item of list, or dict
                json_data = resp.json()
                if isinstance(json_data, (list, tuple)) and len(json_data) > 0:
                    raw_val = json_data[0]
                elif isinstance(json_data, (int, float, str, bool, dict)):
                    raw_val = json_data
                else:
                    raw_val = resp.status_code
            else:
                # Plain text or fallback to status code if html
                text = resp.text.strip()
                if len(text) <= 32 and "\n" not in text:
                    raw_val = text
                else:
                    raw_val = resp.status_code

        # Handle dict or scalar response
        if isinstance(raw_val, dict):
            primary_val = raw_val.get("commonName") or raw_val.get("name") or raw_val.get("species") or raw_val.get("value") or raw_val.get("state") or str(raw_val)
            formatted_val = str(primary_val)
            line1_rendered = line1.replace("{val}", formatted_val)
            line2_rendered = line2.replace("{val}", formatted_val)
            for k, v in raw_val.items():
                v_str = f"{v:.2f}" if isinstance(v, float) else str(v)
                line1_rendered = line1_rendered.replace(f"{{{k}}}", v_str)
                line2_rendered = line2_rendered.replace(f"{{{k}}}", v_str)
        else:
            if isinstance(raw_val, float):
                formatted_val = f"{raw_val:.2f}"
            else:
                formatted_val = str(raw_val)
            line1_rendered = line1.replace("{val}", formatted_val)
            line2_rendered = line2.replace("{val}", formatted_val)

        color = evaluate_threshold(formatted_val, cfg)

    except requests.exceptions.SSLError as ssl_err:
        error = f"SSL Error: {ssl_err}"
        raw_val = "SSL ERR"
        color = cfg.get("bad_color", "red")
        line1_rendered = "SSL Cert Error"
        line2_rendered = "SelfSigned Cert"
    except requests.exceptions.Timeout as to_err:
        error = f"Timeout: {to_err}"
        raw_val = "TIMEOUT"
        color = cfg.get("bad_color", "red")
        line1_rendered = "Timeout Error"
        line2_rendered = "Host Unreachable"
    except requests.exceptions.ConnectionError as conn_err:
        error = f"Connection: {conn_err}"
        raw_val = "CONN ERR"
        color = cfg.get("bad_color", "red")
        line1_rendered = "Conn Error"
        line2_rendered = "Check Target IP"
    except requests.exceptions.RequestException as req_err:
        error = f"Network: {str(req_err)}"
        raw_val = "ERR"
        color = cfg.get("bad_color", "red")
        line1_rendered = "Fetch Error"
        line2_rendered = "HTTP Request Fail"
    except Exception as exc:
        error = f"Parse: {str(exc)}"
        raw_val = "ERR"
        color = cfg.get("bad_color", "red")
        line1_rendered = "Parse Error"
        line2_rendered = str(exc)[:16]

    # Push to physical display
    lcd.set_display(line1_rendered, line2_rendered, color)

    with state_lock:
        current_state["last_polled"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        current_state["last_value"] = formatted_val if error is None else "Error"
        current_state["evaluated_color"] = color
        current_state["display_line1"] = line1_rendered
        current_state["display_line2"] = line2_rendered
        current_state["status"] = "ok" if error is None else "error"
        current_state["error_message"] = error

def poller_thread_worker():
    """Background daemon loop that fetches values according to config interval."""
    logger.info("Background polling worker started.")
    # Allow system to finish initialization
    time.sleep(2)
    while True:
        try:
            cfg = load_config()
            interval = max(5, int(cfg.get("interval_sec", 15)))
            perform_poll()
        except Exception as e:
            logger.error(f"Unexpected error in polling loop: {e}")
            interval = 10
        time.sleep(interval)

# --- Routes ---

@app.route("/")
def index():
    cfg = load_config()
    with state_lock:
        state = current_state.copy()
    return render_template("index.html", config=cfg, state=state, presets=PRESETS)

@app.route("/api/status", methods=["GET"])
def api_status():
    with state_lock:
        return jsonify(current_state)

@app.route("/api/config", methods=["GET"])
def api_get_config():
    return jsonify(load_config())

@app.route("/api/config", methods=["POST"])
def api_save_config():
    data = request.json or {}
    success = save_config(data)
    if success:
        # Trigger an immediate background poll
        threading.Thread(target=perform_poll, daemon=True).start()
        return jsonify({"status": "saved", "message": "Configuration saved and updated."})
    return jsonify({"status": "error", "message": "Failed to save configuration."}), 500

@app.route("/api/test", methods=["POST"])
def api_test_display():
    """Sends immediate test text and color to the LCD display."""
    data = request.json or {}
    l1 = data.get("line1", "Test Mode")
    l2 = data.get("line2", "Status OK")
    color = data.get("color", "green")
    
    success = lcd.set_display(l1, l2, color)
    with state_lock:
        current_state["display_line1"] = l1
        current_state["display_line2"] = l2
        current_state["evaluated_color"] = color
    return jsonify({"status": "success" if success else "failed", "color": color})

@app.route("/api/poll_now", methods=["POST"])
def api_poll_now():
    threading.Thread(target=perform_poll, daemon=True).start()
    return jsonify({"status": "polling_started"})

@app.route("/api/presets", methods=["GET"])
def api_presets():
    return jsonify(PRESETS)

if __name__ == "__main__":
    # Start poller thread
    t = threading.Thread(target=poller_thread_worker, daemon=True)
    t.start()

    port = int(os.environ.get("PORT", 5000))
    logger.info(f"Starting NetMonitor Web Dashboard on port {port}...")
    app.run(host="0.0.0.0", port=port, debug=False)


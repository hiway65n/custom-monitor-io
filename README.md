# 📟 Custom Monitor-IO Controller & Web Dashboard

> ⚡ **Vibe coded in Google Antigravity with Gemini.**

Turn your old **Monitor-io** hardware unit (Orange Pi One + 16x2 RGB LCD Display) into a versatile, real-time desktop glance display for **any metric, service, or API you want**!

---

## 🔍 Hardware & Default Credentials

* **Device:** Monitor-io standalone hardware unit (originally created for internet/ISP connection monitoring, later made standalone via [poshsecurity/monitor-io](https://github.com/poshsecurity/monitor-io)).
* **Single-Board Computer:** Orange Pi One (Allwinner H3 Quad-Core ARM Cortex-A7, 512MB DDR3 RAM, 10/100 Mbps Ethernet).
* **Operating System:** Armbian / Ubuntu / Debian Linux.
* **Display:** 16x2 character LCD with multi-color RGB backlight driven by the SUID binary `/usr/local/bin/lcdwrite`.
* **Default Hardware Credentials:**
  * **Default Username:** `system`
  * **Default Password:** `n3tm0n1t0r`

---

## ✨ Features

- **Self-Hosted Web Dashboard:** Hosted directly on the Orange Pi device (e.g., `http://<your-device-ip>:5000`). No cloud dependencies or third-party servers required.
- **Universal API Support:** Polls any HTTP/HTTPS REST endpoint (JSON, plain text, or HTTP status codes) using GET or POST.
- **Top-Level & Nested JSON Parsing:** Supports root arrays (e.g., `[0].commonName`), nested keys (`data.stats[0].val`), or direct keys.
- **Self-Signed SSL Support:** Built-in toggle to bypass strict SSL verification for local routers, Proxmox, and IoT web portals with self-signed certificates.
- **Dynamic Color Alerts:** Automatically shifts the physical LCD screen backlight color:
  - 🟢 **Green (Good):** Metric within normal range, condition satisfied, or bird identified.
  - 🟡 **Yellow (Warning):** Metric approaching threshold limit.
  - 🔴 **Red (Alert):** Metric in error, out of bounds, or endpoint unreachable.
- **Live Screen Mirror:** The web UI displays an interactive 16x2 LCD preview that glows with the actual color currently displayed on the hardware.
- **Quick Preset Templates:** Built-in templates for:
  - 🐦 **BirdNET-Go** (live stream of latest bird detected)
  - 🏠 **Home Assistant** (temperature, humidity, entity state)
  - 🛡️ **Pi-hole** (ads blocked percentage)
  - 🌐 **Gateway / Router Ping** (HTTP uptime monitor)
  - 🪙 **Bitcoin USD Price** (CoinCap live market price)
- **Instant Backlight Testing:** Web buttons to immediately test and verify all RGB backlight states (Green, Yellow, Red, Blue, Cyan, Purple, Off).
- **Persistent Service:** Managed via `systemd` to start automatically when the device boots.

---

## 📁 Repository Structure

```
custom-monitor-io/
├── app.py                  # Core Flask server and asynchronous polling daemon
├── display_driver.py       # Hardware abstraction driver (calls /usr/local/bin/lcdwrite)
├── config.json             # Persistent configuration file (survives reboots)
├── templates/
│   └── index.html          # Responsive dark-mode web controller & simulated LCD
├── netmonitor-web.service  # Systemd service unit definition
├── install.sh              # On-device installation & migration script
├── deploy.ps1              # One-click Windows PowerShell deployment script
├── deploy.sh               # One-click Linux/macOS Bash deployment script
├── .gitignore              # Ignored files
└── README.md               # Documentation
```

---

## 🚀 Quick Deployment (One-Click)

### Option A: From Windows PowerShell (Recommended)

From your computer, deploy the entire stack to your device in one step:

```powershell
cd custom-monitor-io
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -DeviceIp "<your-device-ip>" -Username "system" -Password "n3tm0n1t0r"
```

### Option B: From Linux / macOS / WSL

```bash
cd custom-monitor-io
chmod +x deploy.sh
./deploy.sh <your-device-ip> system
```

---

## 🛠️ Manual Installation (Via SSH)

If you prefer to install manually by SSHing into the device:

1. **Connect via SSH:**
   ```bash
   ssh system@<your-device-ip>
   # Default password: n3tm0n1t0r
   ```

2. **Copy files to the device:**
   ```bash
   scp -r custom-monitor-io system@<your-device-ip>:/tmp/monitor_io_setup
   ```

3. **Run the installer:**
   ```bash
   cd /tmp/monitor_io_setup
   chmod +x install.sh
   echo "n3tm0n1t0r" | sudo -S ./install.sh
   ```

4. **Verify the service:**
   ```bash
   systemctl status netmonitor-web.service
   ```

---

## 🌐 Web Dashboard Guide

Open your browser and navigate to:
👉 **`http://<your-device-ip>:5000`**

### Configuration Fields:
| Setting | Description | Example |
| :--- | :--- | :--- |
| **Service Endpoint** | Target HTTP/HTTPS URL | `http://<birdnet-ip>:8080/api/v2/detections/recent?limit=1` |
| **JSON Path** | Array index or dot notation key | `[0].commonName` or `state` |
| **Auth Header** | Optional token | `Bearer your_token_here` |
| **Strict SSL** | Check to enforce SSL certs; uncheck for self-signed | `Unchecked` (Recommended for LAN) |
| **Line 1 Template** | First row on LCD (max 16 chars) | `Last Bird:` |
| **Line 2 Template** | Second row (`{val}` is replaced) | `{val}` |
| **Evaluation Rule** | Comparison logic | `Any Value is Good`, `Lower is Good`, `Higher is Good`, `Exact Match` |
| **Good Threshold** | Value for Green status | `75` or `online` |
| **Warn Threshold** | Value for Yellow status | `80` or `degraded` |
| **Refresh Interval** | Polling frequency in seconds | `15` |

---

## 💡 Real-World Examples

### 1. 🐦 BirdNET-Go (Last Bird Identified)
* **URL:** `http://<birdnet-ip>:8080/api/v2/detections/recent?limit=1`
* **JSON Path:** `[0].commonName` *(or `[0]` to format both `{commonName}` and `{confidence}`)*
* **Line 1:** `Last Bird:`
* **Line 2:** `{val}`
* **Rule:** `Any Value is Good (Not Empty)` -> Backlight turns **Green** whenever any bird is detected!

### 2. 🏠 Home Assistant Entity (Temperature)
* **URL:** `http://homeassistant.local:8123/api/states/sensor.living_room_temperature`
* **JSON Path:** `state`
* **Auth Header:** `Bearer <Long-Lived-Access-Token>`
* **Line 1:** `Living Room`
* **Line 2:** `Temp: {val} F`
* **Rule:** `Lower is Good` (Good: `74`, Warn: `78`) -> Under 74° = Green, 74-78° = Yellow, >78° = Red.

### 3. 🛡️ Pi-hole Ad Blocking Metric
* **URL:** `http://pi.hole/admin/api.php?summary`
* **JSON Path:** `ads_percentage_today`
* **Line 1:** `Pi-hole Block`
* **Line 2:** `Blocked: {val}%`
* **Rule:** `Higher is Good` (Good: `15`, Warn: `5`) -> >15% = Green, 5-15% = Yellow, <5% = Red.

### 4. 🌐 Gateway / Router Uptime Monitor
* **URL:** `http://192.168.1.1`
* **JSON Path:** *(leave blank for HTTP status)*
* **Strict SSL:** *Unchecked* (allows self-signed HTTPS router redirects)
* **Line 1:** `Router Online`
* **Line 2:** `HTTP Code: {val}`
* **Rule:** `Lower is Good` (Good: `299`, Warn: `499`) -> 200 OK = Green, 500 = Red.

### 5. 🪙 Bitcoin USD Price
* **URL:** `https://api.coincap.io/v2/assets/bitcoin`
* **JSON Path:** `data.priceUsd`
* **Line 1:** `Bitcoin USD`
* **Line 2:** `${val}`
* **Rule:** `Higher is Good` (Good: `60000`, Warn: `40000`).

---

## 🔧 Troubleshooting

### Check Live Service Logs
```bash
journalctl -u netmonitor-web.service -f
```

### Restart Service
```bash
sudo systemctl restart netmonitor-web.service
```

### Test LCD Directly via Command Line
```bash
/usr/local/bin/lcdwrite -f -c g -1 "Terminal Test" -2 "Status: OK"
/usr/local/bin/lcdwrite -f -c r -1 "Alert Test" -2 "Status: FAULT"
```
*(Colors: `0`=off, `r`=red, `g`=green, `b`=blue, `y`=yellow, `c`=cyan, `m`=magenta, `w`=white).*

---

## 📜 License & Credits

* Originally inspired by the Monitor-IO hardware and standalone resources by [poshsecurity/monitor-io](https://github.com/poshsecurity/monitor-io).
* Created & vibe coded in **Google Antigravity with Gemini**.
* Released under the MIT License.

#!/bin/bash
# ==============================================================================
# NetMonitor Device Installer & Custom Stat Dashboard Setup
# Compatible with Monitor-io (Orange Pi One running Armbian / Debian)
# ==============================================================================

set -e

echo "=========================================================="
echo "  NetMonitor Custom Stat Controller Setup"
echo "=========================================================="

# 1. Ensure Root Privileges
if [ "$EUID" -ne 0 ]; then
  echo "[-] Please run as root: sudo ./install.sh"
  exit 1
fi

# Remount read-write just in case the filesystem is mounted ro
mount -o remount,rw / 2>/dev/null || true

# 2. Stop and Disable Legacy Monitor-io Scripts
echo "[+] Disabling legacy netmonitor services..."
systemctl stop netmonitor.service 2>/dev/null || true
systemctl disable netmonitor.service 2>/dev/null || true

# Kill any lingering netmonitor.sh or fping loops
pkill -f "netmonitor.sh" 2>/dev/null || true
pkill -f "fping" 2>/dev/null || true

# Disable netmonitor.sh in /etc/rc.local so it doesn't restart on reboot
if [ -f /etc/rc.local ]; then
  sed -i 's|^.*netmonitor\.sh.*|# &  # Disabled by NetMonitor Web Controller|' /etc/rc.local
fi

# Clean up crontab entries calling netmonitor.sh
crontab -l 2>/dev/null | grep -v "netmonitor.sh" | crontab - 2>/dev/null || true

# 3. Locate lcdwrite binary and create standard symlink
echo "[+] Locating LCD control utility (lcdwrite)..."
LCD_BIN=""
SEARCH_PATHS=("/root/lcdwrite" "/usr/local/bin/lcdwrite" "/usr/bin/lcdwrite" "/opt/monitor-io/lcdwrite" "$(pwd)/lcdwrite")

for p in "${SEARCH_PATHS[@]}"; do
  if [ -f "$p" ] && [ -x "$p" ]; then
    LCD_BIN="$p"
    break
  fi
done

if [ -z "$LCD_BIN" ]; then
  # Deep search if not in default paths
  LCD_BIN=$(find / -name "lcdwrite" -type f -perm /111 2>/dev/null | head -n 1 || true)
fi

if [ -n "$LCD_BIN" ]; then
  echo "[+] Found lcdwrite at: $LCD_BIN"
  chmod +x "$LCD_BIN"
  if [ "$LCD_BIN" != "/usr/local/bin/lcdwrite" ]; then
    ln -sf "$LCD_BIN" /usr/local/bin/lcdwrite
  fi
else
  echo "[!] Warning: lcdwrite binary not found on standard paths."
  echo "    Driver will run in simulation mode until lcdwrite is installed or located."
fi

# 4. Install Dependencies
echo "[+] Installing system dependencies (Python3, Flask, Requests)..."
apt-get update -y
apt-get install -y python3 python3-pip python3-flask python3-requests curl

# 5. Create Target Directory and Copy Files
INSTALL_DIR="/opt/custom-monitor"
echo "[+] Deploying files to $INSTALL_DIR..."
mkdir -p "$INSTALL_DIR/templates"

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cp "$SRC_DIR/app.py" "$INSTALL_DIR/"
cp "$SRC_DIR/display_driver.py" "$INSTALL_DIR/"
cp "$SRC_DIR/templates/index.html" "$INSTALL_DIR/templates/"

# Preserve existing config if present, otherwise copy default
if [ ! -f "$INSTALL_DIR/config.json" ]; then
  cp "$SRC_DIR/config.json" "$INSTALL_DIR/"
fi

chmod +x "$INSTALL_DIR/app.py"
chmod +x "$INSTALL_DIR/display_driver.py"

# 6. Install Systemd Service
echo "[+] Configuring systemd service..."
cp "$SRC_DIR/netmonitor-web.service" /etc/systemd/system/netmonitor-web.service
systemctl daemon-reload
systemctl enable netmonitor-web.service
systemctl restart netmonitor-web.service

# 7. Verification
sleep 2
if systemctl is-active --quiet netmonitor-web.service; then
  DEVICE_IP=$(hostname -I | awk '{print $1}')
  echo "=========================================================="
  echo " [SUCCESS] NetMonitor Custom Controller is Active!"
  echo " Access the Web Dashboard at:"
  echo "   👉 http://$DEVICE_IP:5000"
  echo "=========================================================="
else
  echo "[-] Service failed to start. Checking journal logs:"
  journalctl -u netmonitor-web.service -n 20 --no-pager
  exit 1
fi


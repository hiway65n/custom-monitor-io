#!/bin/bash
# ==============================================================================
# Remote Deployment Script for NetMonitor Device
# Deploys monitor_io_device files from local machine to the Orange Pi One
# ==============================================================================

DEVICE_IP="${1:-192.168.1.100}"
USERNAME="${2:-system}"

echo "=========================================================="
echo "  Deploying NetMonitor Controller to $USERNAME@$DEVICE_IP"
echo "=========================================================="

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 1. Test port 22
nc -z -w 3 "$DEVICE_IP" 22 2>/dev/null || timeout 3 bash -c "</dev/tcp/$DEVICE_IP/22" 2>/dev/null
if [ $? -ne 0 ]; then
  echo "[-] Warning: Port 22 might not be responding on $DEVICE_IP."
fi

# 2. SCP transfer
echo "[+] Uploading files to $DEVICE_IP:/tmp/monitor_io_setup..."
scp -r -o StrictHostKeyChecking=no "$SCRIPT_DIR" "$USERNAME@$DEVICE_IP:/tmp/monitor_io_setup"

# 3. Remote execution
echo "[+] Executing installation script on $DEVICE_IP..."
ssh -o StrictHostKeyChecking=no "$USERNAME@$DEVICE_IP" "chmod +x /tmp/monitor_io_setup/install.sh && /tmp/monitor_io_setup/install.sh"

echo "=========================================================="
echo " [SUCCESS] Deployment complete!"
echo " Web UI: http://$DEVICE_IP:5000"
echo "=========================================================="


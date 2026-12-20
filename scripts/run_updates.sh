#!/bin/bash
# Deandos Updates: system updates for this machine (kernel, graphics libraries, and apps).
# Runs in a terminal so your password is typed here, never into the browser or the apps.
LOG=~/Documents/Deandos/overnight/updates-$(date +%Y%m%d-%H%M%S).log
mkdir -p "$(dirname "$LOG")"
echo "Deandos Updates: $(date -Is)" | tee -a "$LOG"
echo "Current kernel: $(uname -r)  NVIDIA driver: $(cat /proc/driver/nvidia/version 2>/dev/null | head -1 | awk '{print $NF}')" | tee -a "$LOG"
echo "Updates needing a reboot: kernel, NVIDIA module, graphics libraries." | tee -a "$LOG"
echo "" | tee -a "$LOG"
sudo dnf upgrade --refresh -y 2>&1 | tee -a "$LOG"
STATUS=${PIPESTATUS[0]}
echo "" | tee -a "$LOG"
if [ "$STATUS" -eq 0 ]; then
  echo "Updates installed. Please reboot to load the new kernel and drivers." | tee -a "$LOG"
  echo "After reboot, tell DEANDOS: the GPU check and the Intel generation test will be rerun." | tee -a "$LOG"
else
  echo "Update reported an error (exit $STATUS). Read the messages above; the log is at $LOG" | tee -a "$LOG"
fi
echo ""
read -r -p "Press Enter to close this window…" _

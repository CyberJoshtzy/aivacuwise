#!/usr/bin/env bash
# AiVacuwise: one-step start-up check for the laptop server.
#
#   ./start_aivacuwise.sh            keep the current network
#   ./start_aivacuwise.sh offline    switch to the laptop hotspot (AiVacuwise-Offline) first
#   ./start_aivacuwise.sh home       switch to the home Wi-Fi first
#
# It starts anything that is stopped, waits for the Raspberry Pi cameras and the SMS sender,
# prints a checklist with the fix for anything that is not ready, and opens the website.
# Nothing here needs to be edited for normal use.

cd "$(dirname "$0")" || exit 1

# Arguments: "home" or "offline" (optional), and "--wait" (used by the desktop icons so the
# window stays open until Enter is pressed).
MODE_ARG=""; WAIT=no
for a in "$@"; do
  case "$a" in
    --wait) WAIT=yes ;;
    home|offline) MODE_ARG="$a" ;;
  esac
done
set -- $MODE_ARG

PI_IP="${PI_IP:-192.168.100.41}"
PI_USER="${PI_USER:-ai-vacuwise}"
HOTSPOT="${HOTSPOT_CON:-AiVacuwise-Offline}"
HOME_WIFI="${HOME_CON:-Converge_2.4GHz_Xp96}"
BASE="http://127.0.0.1:8000"

ok()   { printf '  \033[32m[ OK ]\033[0m %s\n' "$1"; }
bad()  { printf '  \033[31m[FIX ]\033[0m %s\n' "$1"; [ -n "$2" ] && printf '         %s\n' "$2"; }
info() { printf '  \033[33m[INFO]\033[0m %s\n' "$1"; }
step() { printf '\n\033[1m%s\033[0m\n' "$1"; }

echo "=============================================="
echo "   AiVacuwise start-up check  ($(date '+%b %d, %I:%M %p'))"
echo "=============================================="

# 1. Network ---------------------------------------------------------------
step "1. Network"
case "$1" in
  offline) nmcli connection up "$HOTSPOT" >/dev/null 2>&1 && ok "Switched to offline mode (hotspot $HOTSPOT)" \
             || bad "Could not start the hotspot" "Run: nmcli connection up $HOTSPOT" ;;
  home)    nmcli connection up "$HOME_WIFI" >/dev/null 2>&1 && ok "Switched to home Wi-Fi ($HOME_WIFI)" \
             || bad "Could not join the home Wi-Fi" "Run: nmcli connection up \"$HOME_WIFI\"" ;;
esac
ACTIVE=$(nmcli -t -f NAME,DEVICE connection show --active 2>/dev/null | grep ':wlp3s0' | cut -d: -f1)
if [ "$ACTIVE" = "$HOTSPOT" ]; then MODE=offline; else MODE=home; fi
info "Wi-Fi: ${ACTIVE:-none} (${MODE} mode)"

# 2. Database --------------------------------------------------------------
step "2. Database"
docker start bilislikas_postgres bilislikas_redis >/dev/null 2>&1
if docker ps --format '{{.Names}}' 2>/dev/null | grep -q bilislikas_postgres; then
  ok "PostgreSQL is running"
else
  bad "PostgreSQL is not running" "Run: cd ~/aivacuwise && docker compose up -d"
fi

# 3. Laptop services -------------------------------------------------------
step "3. Laptop server"
for svc in aivacuwise aivacuwise-sync; do
  if ! systemctl is-active --quiet "$svc"; then
    info "Starting $svc (your password may be asked)"
    sudo systemctl restart "$svc"
  fi
done
for i in $(seq 1 20); do curl -s -o /dev/null "$BASE/static/app/index.html" && break; sleep 1; done
if curl -s -o /dev/null "$BASE/static/app/index.html"; then ok "Website server is running"; else
  bad "Website server is not answering" "Run: journalctl -u aivacuwise -n 30 --no-pager"; fi
systemctl is-active --quiet aivacuwise-sync && ok "Cloud sync service is running" \
  || bad "Cloud sync is stopped" "Run: sudo systemctl restart aivacuwise-sync"

# 4. Raspberry Pi ----------------------------------------------------------
step "4. Raspberry Pi 5 (cameras)"
printf '  Waiting for the Pi'
PI_UP=no
# Restarts one Pi camera service when the one-time key from install_start_icon.sh is set up.
pi_restart() { ssh -o BatchMode=yes -o ConnectTimeout=5 "$PI_USER@$PI_IP" "sudo -n systemctl restart $1" >/dev/null 2>&1; }
for i in $(seq 1 45); do
  if ping -c 1 -W 1 "$PI_IP" >/dev/null 2>&1; then PI_UP=yes; break; fi
  printf '.'; sleep 2
done
echo
if [ "$PI_UP" = yes ]; then
  ok "Pi is on the network ($PI_IP)"
  if curl -s --max-time 4 "http://$PI_IP:8080/health" | grep -q '"ok": *true'; then
    ok "Pre-registration camera (Camera Module 3) is ready"
  elif pi_restart aivacuwise-prereg-camera && sleep 8 && curl -s --max-time 4 "http://$PI_IP:8080/health" | grep -q '"ok": *true'; then
    ok "Pre-registration camera was restarted and is ready"
  else
    bad "Pre-registration camera is not answering" \
        "Run: ssh $PI_USER@$PI_IP 'sudo systemctl restart aivacuwise-prereg-camera'"
  fi
else
  bad "Pi not found at $PI_IP" "Check its power lights, wait 1 minute, or unplug its power for 10 seconds and run this again"
fi

# 5. Entrance camera and SMS sender (from their heartbeats) -----------------
step "5. Entrance webcam and SMS sender"
printf '  Waiting for heartbeats'
CAM=no; SMS=no; H=""
for i in $(seq 1 30); do
  H=$(curl -s --max-time 3 "$BASE/health/devices")
  echo "$H" | grep -q '"kind":"entrance","online":true' && CAM=yes
  echo "$H" | grep -q '"sms_device_online":true' && SMS=yes
  [ "$CAM" = yes ] && [ "$SMS" = yes ] && break
  # After about 20 s with no webcam heartbeat, restart the entrance camera once (if allowed).
  if [ "$i" = 10 ] && [ "$CAM" = no ] && [ "$PI_UP" = yes ] && pi_restart aivacuwise-entrance-camera; then
    printf ' (restarted the entrance camera) '
  fi
  printf '.'; sleep 2
done
echo
if [ "$CAM" = yes ]; then ok "Entrance webcam is recognizing faces"; else
  bad "Entrance webcam has not reported in" \
      "Run: ssh $PI_USER@$PI_IP 'sudo systemctl restart aivacuwise-entrance-camera'  (then wait 30 s)"
fi
if [ "$SMS" = yes ]; then ok "SMS sender (ESP32 + A7670E) is online"; else
  bad "SMS sender has not reported in" \
      "Plug in the ESP32 and the 5V 2A supply; it must be on the same Wi-Fi as this laptop (${ACTIVE:-?})"
fi

# 6. Internet and cloud ----------------------------------------------------
step "6. Internet and online website"
if echo "$H" | grep -q '"internet":true'; then
  ok "Internet is available; records go to the online website every 30 s"
  WAIT=$(echo "$H" | sed -n 's/.*"sync_waiting":\([0-9]*\).*/\1/p')
  [ -n "$WAIT" ] && info "Records waiting to be sent: $WAIT"
else
  info "No internet: the system works offline; records will be sent when the internet returns"
fi

# 7. GPS trackers ----------------------------------------------------------
step "7. GPS trackers"
info "Nothing to set up on the laptop. Trackers appear on the GPS Trackers page when they send a location."

# 8. Open the website ------------------------------------------------------
step "Opening the website"
xdg-open "$BASE/static/app/live.html" >/dev/null 2>&1 &
sleep 1
xdg-open "$BASE/static/app/tv.html" >/dev/null 2>&1 &
ok "Live Evacuation and TV Mode opened in the browser"
echo
echo "Other devices on the same Wi-Fi: http://192.168.100.200:8000/static/app/index.html"
echo
if [ "$WAIT" = yes ]; then read -rp "Press Enter to close this window."; fi

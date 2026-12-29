#!/usr/bin/env bash
# AiVacuwise: one-time setup of the start-up icons. Run once on the laptop:
#   cd ~/aivacuwise && bash install_start_icon.sh
#
# Adds three icons to the app menu and the desktop:
#   "AiVacuwise Start"           (keeps the current Wi-Fi)
#   "AiVacuwise Start (Offline)" (switches to the laptop hotspot first)
#   "AiVacuwise Start (Home)"    (switches to the home Wi-Fi first)
# It can also set up a key so the laptop can restart the Pi cameras without a password.

DIR="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$DIR/start_aivacuwise.sh"
APPS="$HOME/.local/share/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
mkdir -p "$APPS" "$DESK"

make_icon() {  # file, name, argument
  cat > "$APPS/$1" <<EOF
[Desktop Entry]
Type=Application
Name=$2
Comment=Check and start the AiVacuwise server, cameras and SMS sender
Exec=gnome-terminal --title="$2" -- "$DIR/start_aivacuwise.sh" $3 --wait
Icon=$DIR/static/logo.png
Terminal=false
Categories=Utility;
EOF
  cp "$APPS/$1" "$DESK/$1"
  chmod +x "$DESK/$1"
  gio set "$DESK/$1" metadata::trusted true 2>/dev/null
  desktop-file-validate "$APPS/$1" 2>/dev/null | grep -i error
}

make_icon aivacuwise-start.desktop "AiVacuwise Start" ""
make_icon aivacuwise-start-offline.desktop "AiVacuwise Start (Offline)" "offline"
make_icon aivacuwise-start-home.desktop "AiVacuwise Start (Home)" "home"
echo "Icons added to the app menu and the desktop."

# Optional: a key so the laptop can reach the Pi without typing a password.
PI_IP="${PI_IP:-192.168.100.41}"
PI_USER="${PI_USER:-ai-vacuwise}"
if ssh -o BatchMode=yes -o ConnectTimeout=5 "$PI_USER@$PI_IP" true 2>/dev/null; then
  echo "The laptop can already reach the Pi without a password."
elif ping -c 1 -W 2 "$PI_IP" >/dev/null 2>&1 && command -v sshpass >/dev/null; then
  read -rp "Pi password (shown as you type, needed once): " PW
  [ -f "$HOME/.ssh/id_ed25519" ] || ssh-keygen -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519" >/dev/null
  SSHPASS="$PW" sshpass -e ssh-copy-id -o StrictHostKeyChecking=accept-new "$PI_USER@$PI_IP" >/dev/null 2>&1 \
    && echo "Done: the laptop can now reach the Pi without a password." \
    || echo "Could not copy the key. You can run this script again later."
  # Let the start-up check restart the two Pi camera services without a password (only these two).
  RULE="$PI_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart aivacuwise-entrance-camera, /usr/bin/systemctl restart aivacuwise-prereg-camera"
  printf '%s\n%s\n' "$PW" "$RULE" | ssh -o BatchMode=yes "$PI_USER@$PI_IP" \
    "sudo -S -p '' sh -c 'head -n 1 >/dev/null; cat > /etc/sudoers.d/aivacuwise-cameras; chmod 440 /etc/sudoers.d/aivacuwise-cameras; visudo -cf /etc/sudoers.d/aivacuwise-cameras >/dev/null || rm -f /etc/sudoers.d/aivacuwise-cameras'" \
    && echo "Done: the start-up check can restart the Pi cameras by itself."
else
  echo "Pi not reachable right now (or sshpass missing). Run this script again when the Pi is on."
fi

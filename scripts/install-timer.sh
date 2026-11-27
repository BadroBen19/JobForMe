#!/usr/bin/env bash
# Installs the JobForMe timer for the current user (no root needed).
#   scripts/install-timer.sh            install / update and start
#   scripts/install-timer.sh --remove   stop and uninstall
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
dest="$HOME/.config/systemd/user"
if [[ "${1:-}" == "--remove" ]]; then
  systemctl --user disable --now jobforme.timer 2>/dev/null || true
  rm -f "$dest/jobforme.service" "$dest/jobforme.timer"
  systemctl --user daemon-reload
  echo "Minuteur JobForMe supprimé."
  exit 0
fi
mkdir -p "$dest"
cp scripts/systemd/jobforme.service scripts/systemd/jobforme.timer "$dest/"
systemctl --user daemon-reload
systemctl --user enable jobforme.timer
systemctl --user restart jobforme.timer  # apply a changed schedule
# Run even when nobody is logged in (e.g. after an automatic reboot).
loginctl enable-linger "$USER" 2>/dev/null || echo "(linger non activé : le minuteur tournera dès l'ouverture de session)"
systemctl --user list-timers jobforme.timer --no-pager

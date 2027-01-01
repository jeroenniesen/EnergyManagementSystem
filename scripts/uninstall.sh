#!/usr/bin/env bash
# Stop + remove the auto-start service. Leaves your data (ems/data) and the checkout intact.
set -euo pipefail

# The managed agent owns the Core lifecycle until the original service is restored.
if [ "$(uname -s)" = Darwin ] && grep -q 'supervisor[.]pyz' \
  "$HOME/Library/LaunchAgents/com.jeroenniesen.ems.plist" 2>/dev/null; then
  echo "Managed by EMS Supervisor. See docs/supervisor.md before changing this service." >&2
  exit 1
fi
LABEL="com.jeroenniesen.ems"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
WD_PLIST="$HOME/Library/LaunchAgents/com.jeroenniesen.ems.watchdog.plist"
OS="$(uname -s)"
# External watchdog (#478) — removed on its own, even if the main service is already gone, so it
# never keeps probing a dead port and alerting.
if [ "$OS" = "Darwin" ] && [ -f "$WD_PLIST" ]; then
  launchctl unload "$WD_PLIST" 2>/dev/null || true
  rm -f "$WD_PLIST"
  echo "✓ Removed the EMS watchdog LaunchAgent."
fi
if [ "$OS" = "Darwin" ] && [ -f "$PLIST" ]; then
  launchctl unload "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "✓ Stopped and removed the LaunchAgent. Your data in ems/data is untouched."
elif [ "$OS" = "Linux" ] && command -v systemctl >/dev/null 2>&1; then
  SERVICE_NAME="smart-energy-manager.service"
  # shellcheck source=scripts/systemd-user.sh
  . "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/systemd-user.sh"
  if ! ems_systemd_user_ready; then
    # Removing the unit files without stopping it would leave the app running unmanaged.
    ems_systemd_user_help
    exit 1
  fi
  systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/$SERVICE_NAME"
  systemctl --user disable --now smart-energy-manager-watchdog.timer 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/smart-energy-manager-watchdog."{service,timer}
  systemctl --user daemon-reload 2>/dev/null || true
  echo "✓ Stopped and removed the systemd user service. Your data in ems/data is untouched."
else
  echo "No auto-start service installed (nothing to remove)."
fi

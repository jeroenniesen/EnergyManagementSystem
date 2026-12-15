# shellcheck shell=bash
#
# Shared helper for the Linux scripts (install.sh, restart.sh, uninstall.sh): make
# `systemctl --user` reachable, or explain why it is not.
#
# `systemctl --user` talks to the per-user systemd manager over $XDG_RUNTIME_DIR/bus. A normal
# desktop or SSH login sets that up (pam_systemd), but `su`/`sudo -u`, cron, some web consoles and
# minimal containers leave XDG_RUNTIME_DIR and DBUS_SESSION_BUS_ADDRESS unset, and systemctl then
# fails with "Failed to connect to user scope bus via local transport". When the user manager is
# running (/run/user/<uid> exists) we can simply point at it; otherwise the user needs lingering.
#
# Source it, then call:
#   ems_systemd_user_ready   → 0 when `systemctl --user` works (exports the env it needed)
#   ems_systemd_user_help    → prints how to fix it (stderr)
#   ems_systemd_linger_hint  → warns when lingering is off (service stops at logout / no boot start)
#
# EMS_RUNTIME_DIR_ROOT overrides /run/user (tests only).

ems_systemd_user_ok() {
  systemctl --user show-environment >/dev/null 2>&1
}

ems_systemd_user_ready() {
  if ems_systemd_user_ok; then
    return 0
  fi
  local uid run_dir
  uid="$(id -u)"
  run_dir="${EMS_RUNTIME_DIR_ROOT:-/run/user}/$uid"
  if [ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "$run_dir" ]; then
    export XDG_RUNTIME_DIR="$run_dir"
  fi
  if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
  fi
  ems_systemd_user_ok
}

ems_systemd_user_help() {
  local user uid
  user="$(id -un)"
  uid="$(id -u)"
  {
    printf '\n'
    if [ "$uid" = "0" ]; then
      printf '  You are running this as root (sudo?). The app installs as a *user* service:\n'
      printf '  run it again as your normal user, without sudo.\n\n'
      return 0
    fi
    printf '  Cannot reach your systemd user manager ("systemctl --user").\n'
    printf '  This happens when the shell has no login session (su / sudo -u / cron / some consoles).\n\n'
    printf '  Fix it once (keeps the app running after logout and starts it at boot):\n'
    printf '      sudo loginctl enable-linger %s\n' "$user"
    printf '  then run the command again. If it still fails, log in directly as %s\n' "$user"
    printf '  (ssh %s@<host>) instead of switching user, or run:\n' "$user"
    printf '      export XDG_RUNTIME_DIR=/run/user/%s\n' "$uid"
    printf '  To run without a service instead: ./scripts/install.sh --foreground\n\n'
  } >&2
}

ems_systemd_linger_hint() {
  command -v loginctl >/dev/null 2>&1 || return 0
  local user linger
  user="$(id -un)"
  linger="$(loginctl show-user "$user" -p Linger --value 2>/dev/null || true)"
  if [ "$linger" = "no" ]; then
    printf '\033[1;33m! Lingering is off for %s: the app stops when you log out and will not start at boot.\033[0m\n' "$user" >&2
    printf '  Turn it on once with:  sudo loginctl enable-linger %s\n' "$user" >&2
  fi
}

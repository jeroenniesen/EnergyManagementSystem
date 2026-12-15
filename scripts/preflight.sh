# shellcheck shell=bash
#
# Shared pre-flight checks for install.sh / upgrade.sh: never run as root, and stop early, with
# the exact fix, when files in the checkout (or the npm cache) belong to another user.
#
# Why: one `sudo make install` / `sudo ./scripts/upgrade.sh` leaves root-owned files behind
# (node_modules, .venv, .git objects, ems/data/*.sqlite). Every later run as the normal user then
# fails deep inside npm / uv / git with EACCES, and the service itself cannot write its database.
#
# Source it, then call:
#   ems_refuse_root                 → exits when run as root (EMS_ALLOW_ROOT=1 overrides, e.g. a
#                                     container where root is the only user)
#   ems_check_ownership DIR [DIR…]  → exits listing files not owned by the current user
#
# Uses only `id` and `find`, so it works before uv/node exist.

_ems_pf_die() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

ems_refuse_root() {
  [ "$(id -u)" = "0" ] || return 0
  [ "${EMS_ALLOW_ROOT:-0}" = "1" ] && return 0
  local who="${SUDO_USER:-}"
  {
    printf '\n  Do not run this with sudo or as root.\n'
    printf '  The app installs and runs as your normal user; running it as root leaves files that\n'
    printf '  your user can no longer change (npm/uv/git then fail with "permission denied").\n\n'
    if [ -n "$who" ] && [ "$who" != "root" ]; then
      printf '  Run it again as %s, without sudo.\n' "$who"
    else
      printf '  Log in as the user that should run the app and run it again, without sudo.\n'
    fi
    printf '  (In a container where root is the only user: EMS_ALLOW_ROOT=1)\n\n'
  } >&2
  _ems_pf_die "Refusing to run as root"
}

ems_check_ownership() {
  local uid user group dir found=""
  uid="$(id -u)"
  user="$(id -un)"
  group="$(id -gn)"
  for dir in "$@"; do
    [ -e "$dir" ] || continue
    # First few offenders only: a root-owned node_modules can hold thousands of files.
    found="$found$(find "$dir" ! -user "$uid" -print 2>/dev/null | head -n 5)"$'\n'
  done
  found="$(printf '%s' "$found" | sed '/^$/d')"
  [ -n "$found" ] || return 0
  {
    printf '\n  Some files are owned by another user (usually root, after an earlier run with sudo):\n'
    printf '%s\n' "$found" | sed 's/^/      /'
    printf '\n  Give them back to %s once, then run the command again (without sudo):\n' "$user"
    for dir in "$@"; do
      [ -e "$dir" ] || continue
      if [ -n "$(find "$dir" ! -user "$uid" -print -quit 2>/dev/null)" ]; then
        printf '      sudo chown -R %s:%s %q\n' "$user" "$group" "$dir"
      fi
    done
    printf '\n'
  } >&2
  _ems_pf_die "Files in the way are not owned by $user"
}

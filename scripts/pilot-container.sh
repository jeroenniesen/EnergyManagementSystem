#!/usr/bin/env bash
# Run only against the dedicated isolated test project. The named volume dies with the test.
set -euo pipefail
cd "$(dirname "$0")/.."
git diff --quiet HEAD -- config.yaml || { echo "Use a clean starter config.yaml." >&2; exit 1; }
project="ems74-pilot-$(date +%s)-$$"
pilot_compose() { docker compose -p "$project" -f docker-compose.pilot.yml "$@"; }
trap 'pilot_compose down --volumes --rmi local' EXIT
pilot_compose up --build --wait --wait-timeout 90
pilot_compose exec -T core python - <<'PY'
import os
from pathlib import Path
from ems.supervisor.protocol import claim
database = Path(os.environ["EMS_DB_PATH"])
assert database.is_file()
try:
    fd = claim(database)
except BlockingIOError:
    pass
else:
    os.close(fd)
    raise SystemExit("Core did not hold the database owner lock")
database.with_name("probe").write_text("first boot")
PY
pilot_compose up --force-recreate --no-build --wait --wait-timeout 90
pilot_compose exec -T core python - <<'PY'
import os
from pathlib import Path
assert Path(os.environ["EMS_DB_PATH"]).with_name("probe").read_text() == "first boot"
print("Core ready after recreation. Private volume retained.")
PY

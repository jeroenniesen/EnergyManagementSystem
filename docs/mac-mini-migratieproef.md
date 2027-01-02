# Opdracht voor de Mini-agent · alleen de migratieproef

Voer uitsluitend de onderstaande test uit in een nieuwe tijdelijke map. Gebruik fictieve gegevens. Laat de productiecheckout, LaunchAgents, bestaande Docker-resources, EMS-configuratie, accuregeling en telefoons ongemoeid. Gebruik geen productiegegevens of geheimen. Start geen echte overdracht. Schakel niets in of uit op de installatie. Tibber en Elke nacht vol blijven zoals ze zijn.

Gebruik voor deze proef de gepubliceerde v0.51.2. Controleer vooraf of de release beschikbaar is en vergelijk de commit met de commit van de geslaagde Release-workflow op GitHub. De bouw vereist toegang tot GitHub, de dependencybronnen en de basisimages. De testcontainers hebben geen netwerk en publiceren geen poorten.

Open een nieuwe shell. Gebruik de bestaande lokale Docker Desktop, uv, Git en Python 3.12. Gebruik geen sudo. Stop bij de eerste fout.

```sh
set -eu
umask 077
test "$(uname -s)" = Darwin
test "$(id -u)" -ne 0
test -x /usr/local/bin/docker
test -S "$HOME/.docker/run/docker.sock"
if env | grep -q '^EMS_'; then
  echo "Gebruik een schone shell zonder EMS-variabelen."
  exit 1
fi
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH PYTHONPATH PYTHONHOME PYTHONOPTIMIZE VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
export PATH="/usr/local/bin:$PATH"
export UV_PYTHON_DOWNLOADS=never
engine="unix://$HOME/.docker/run/docker.sock"
docker --host "$engine" version --format '{{.Server.Os}} API {{.Server.APIVersion}}'
proef="$(mktemp -d "$HOME/ems-migratieproef.XXXXXXXX")"
git -C "$proef" init -q
cd "$proef"
git remote add origin https://github.com/jeroenniesen/EnergyManagementSystem.git
git fetch --depth 1 origin refs/tags/v0.51.2
git checkout --detach FETCH_HEAD
git rev-parse HEAD
test -z "$(git status --porcelain)"
```

Ga uitsluitend verder als de commit overeenkomt met de gepubliceerde versie. De patch van de eerdere v0.50.0-proef is hier al verwerkt.

```sh
uv sync --frozen --extra dev --python 3.12
.venv/bin/ruff check ems
image="$(docker --host "$engine" build --build-arg EMS_REVISION="$(git rev-parse HEAD)" -q .)"
test -n "$image"
EMS_TEST_MINI_IMAGE="$image" .venv/bin/python -B -m pytest -o addopts= -q ems/tests/test_migrate_mini.py ems/tests/test_supervisor*.py ems/tests/test_software_panel.py
```

De oefening controleert onder meer een verkeerde versie, geweigerde overdracht bij een onbevestigde accumodus, geweigerde terugkeer bij gewijzigde toegangsrechten, een afgebroken overdracht, het behoud van de laadinstellingen en telefoonrechten, een start met de Supervisor tot `healthy`, normaal stoppen en terugkeer naar de oorspronkelijke proefinstallatie. De test verwijdert de eigen proefcontainer en het eigen tijdelijke volume. Laat de werkmap, het gebouwde image en de bouwcache staan. Gebruik geen algemene Docker-opruimactie.

Rapporteer alleen de bronversie, het resultaat van de controle op de releasecommit, de aantallen geslaagde, overgeslagen en gefaalde tests, eventuele foutcategorieën en welke proefresources achterblijven. Geef geen paden, sleutels, namen, tokens of logregels door. Stop na het rapport, ook als alles slaagt.

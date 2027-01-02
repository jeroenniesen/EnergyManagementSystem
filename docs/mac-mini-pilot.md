# EMS op de Mac mini testen naast een draaiende installatie

De volgende stap na deel A is de [afzonderlijke migratieproef voor bestaande installaties](mac-mini-migratie.md).

Gebruik **deel A** om EMS Core, de Supervisor, de updates en het herstel op dezelfde Mac mini te testen. De scripts bouwen tijdelijke containers en ruimen die na afloop op. De huidige energieregeling blijft draaien. Met **deel B** kun je daarna desgewenst een aparte proefinstallatie bewaren.

De proef gebruikt fictieve gegevens. De containers draaien zonder netwerk, gepubliceerde poorten of toegang tot de relay en apparaten. Voor het ophalen van de code, afhankelijkheden en basisimages is wel internet nodig.

## A · Tijdelijke installatie en praktijktest

### 1. Controleer de uitgangssituatie

- Gebruik een gewone macOS-gebruiker. Laat de bestaande checkout, LaunchAgents, configuratie, database, sleutels en koppelingen ongemoeid. Laat Tibber Slim laden en Elke nacht vol zoals ze staan. Voor deze proef zijn geen sudo, herstart of wijzigingen aan Docker-instellingen nodig.
- Kies een commit waarvan de vereiste GitHub-controles zijn geslaagd. Noteer de volledige SHA van 40 tekens. Gebruik bij een open PR de laatste commit van de PR. Gebruik na de merge de gewenste commit op `main`, ook als de merge een nieuwe SHA opleverde.
- Gebruik Git, uv, Python 3.12 en Docker Desktop met een draaiende lokale Linux-engine die API 1.45 ondersteunt. De herstelcode verwacht de CLI op `/usr/local/bin/docker`. Controleer de beschikbare schijfruimte op de host en in Docker Desktop voor de builds en tijdelijke databasekopieën. Meld ontbrekende vereisten voordat je verdergaat.
- Controleer de HTTP-status van de twee healthroutes van de huidige EMS-service op poort 8080. Beide moeten 200 geven. Herhaal de controle tussen de proeven en bij afsluiten. Stop bij de eerste fout en controleer de bestaande service opnieuw vanuit een aparte terminal.
- Voer de blokken van deel A in dezelfde nieuwe Bash-sessie uit, zonder omgevingsvariabelen van de live-installatie. Gebruik uitsluitend de standaardconfiguratie uit de nieuwe checkout.

```bash
set -euo pipefail
umask 077
test "$(uname -s)" = Darwin
test "$(id -u)" -ne 0
for tool in git uv curl docker; do command -v "$tool"; done
test -x /usr/local/bin/docker
test -S "$HOME/.docker/run/docker.sock"
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH PYTHONPATH PYTHONHOME PYTHONOPTIMIZE
export PATH="/usr/local/bin:$PATH"
engine="unix://$HOME/.docker/run/docker.sock"
docker --host "$engine" version --format '{{.Server.Os}} API {{.Server.APIVersion}}'
test "$(docker --host "$engine" info --format '{{.OSType}}')" = linux
test "$(curl --noproxy '*' -fsS --max-time 5 --unix-socket "$HOME/.docker/run/docker.sock" http://localhost/v1.45/_ping)" = OK
df -h "$HOME"
docker --host "$engine" system df
check_ems_live() {
  for endpoint in live ready; do
    code="$(curl --noproxy '*' -sS --max-time 8 -o /dev/null -w '%{http_code}' "http://127.0.0.1:8080/health/$endpoint")"
    printf '%s %s\n' "$endpoint" "$code"
    test "$code" = 200
  done
}
check_ems_live
```

### 2. Haal de gecontroleerde versie op

Stel in de Bash-sessie `EMS_PILOT_SHA` in op de volledige gecontroleerde SHA. Voor een open pull request stel je ook `EMS_PILOT_PR` in op het nummer, bijvoorbeeld `export EMS_PILOT_PR=674`. Voor een commit op `main` gebruik je `unset EMS_PILOT_PR`. Gebruik de bestaande GitHub-toegang.

De opdrachten maken een nieuwe testmap. Is de PR intussen gewijzigd, dan stopt de controle vóór het uitvoeren van de opgehaalde code. Controleer dan eerst de nieuwe commit en de bijbehorende testresultaten.

```bash
revision="${EMS_PILOT_SHA:?Vul de gecontroleerde commit in}"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
pilot="$(mktemp -d "$HOME/EMS-pilot.XXXXXXXX")"
cd "$pilot"
git init -q core
cd core
git remote add origin https://github.com/jeroenniesen/EnergyManagementSystem.git
if [[ -n "${EMS_PILOT_PR:-}" ]]; then
  [[ "$EMS_PILOT_PR" =~ ^[1-9][0-9]*$ ]]
  git fetch --no-tags origin "refs/pull/$EMS_PILOT_PR/head"
  test "$(git rev-parse FETCH_HEAD)" = "$revision"
else
  git fetch --no-tags origin refs/heads/main
  git merge-base --is-ancestor "$revision" FETCH_HEAD
fi
git checkout -q --detach "$revision"
test -z "$(git status --porcelain)"
test ! -e ems/data/ems.sqlite
UV_PYTHON_DOWNLOADS=never uv venv --python 3.12 "$pilot/verifier"
py="$pilot/verifier/bin/python"
uv pip install --python "$py" --require-hashes -r tools/updates/requirements.txt
"$py" -m unittest discover -s tools/updates
check_ems_live
```

Alle tests van de ondertekende catalogus moeten slagen. De testomgeving staat buiten de Docker-buildcontext.

### 3. Test achtereenvolgens installatie, update en herstel

Start elk script afzonderlijk. Wacht tot het klaar is en controleer de uitkomst voordat je verdergaat. Gebruik geen `--local`, geen `scripts/install.sh` of `scripts/upgrade.sh` en geen native `ems.supervisor prepare`.

```bash
"$py" -u scripts/pilot-managed-container.py
check_ems_live
"$py" -u scripts/pilot-updates.py
check_ems_live
"$py" -u scripts/pilot-recovery.py
check_ems_live
```

| Proef | Verwacht resultaat |
|---|---|
| Container | Core bereikt de status `healthy`. Na gesimuleerd socketverlies wordt hetzelfde proces teruggevonden. Herstart en heraanmaak behouden het volume. |
| Update | Incompatibele versie en fout bij opstarten op een bestaande database worden vóór de wissel tegengehouden. De werkende update bereikt de status `healthy`. |
| Fout na de wissel | De proef veroorzaakt bewust een fout. `start_limit` en `recovery_required` horen bij dit scenario. Controleer dat de uitvoer daarna een geslaagde terugkeer naar testvolgnummer 2 bevestigt en dat nummer 4 geblokkeerd blijft. |
| Herstel | Versleutelde export en terugzetten op een ander volume slagen. Het fictieve account en voorkeuren blijven behouden. Oude sessies zijn ongeldig. |

De scripts verwijderen hun eigen tijdelijke Docker-resources. Controleer na afloop of er onverwachte proefresources over zijn. Geen `docker system prune`, geen verwijdering op naam alleen. Laat bij twijfel alles staan en rapporteer. Laat de afzonderlijke testmap beschikbaar voor onderzoek.

**Bij een vroege startfout in de eerste containerproef** stopt de Supervisor na drie pogingen. Het script meldt bij `start_limit` zo mogelijk de exitcode en een foutcategorie voordat het opruimt. `image_permissions` wijst op een leesfout in de code of scripts in het image. `out_of_memory` betekent dat Docker een geheugentekort meldt. Geef alleen de korte foutmelding door. Het verwachte `start_limit` bij de opzettelijke fout in de updateproef staat hier los van.

Houd `umask 077` aan. Het Dockerfile maakt de programmabestanden binnen het image leesbaar voor de groep van Core en controleert dit tijdens de build als gebruiker 65532. De rechten op de Mac en het datavolume blijven ongewijzigd. Gebruik voor een herhaling een nieuwe testmap met de gecontroleerde commit.

### 4. Rapporteer de uitkomst

Meld de korte commit, status van de GitHub-checks, Docker- en Python-versie, de healthcodes vóór, tussen en na de proeven, per proef geslaagd of geblokkeerd, eventuele achtergebleven proefresources en of de bestaande installatie ongemoeid is gebleven. Geef bij fouten de stap en een korte opgeschoonde foutmelding. Deel geen sleutels, tokens, adressen, volledige logs of database-inhoud.

**Na deel A draait er geen blijvende tweede EMS-installatie.** De actieve energieregeling en de instellingen voor automatische updates blijven ongewijzigd.

## B · Optioneel een aparte proefinstallatie behouden

Gebruik na een groene proef de gecontroleerde testcheckout en dezelfde lokale Docker-engine. Controleer dat `~/Library/Application Support/EMS/Container` nog niet bestaat. Stop als er al een inschrijving of eerdere proef is. Bewaar de testmap en de Python-interpreter zolang deze installatie bestaat.

Voer dit in terminal 1 uit vanuit de testcheckout met de variabelen uit deel A. Noteer de map die `pwd` toont voor terminal 2.

```bash
pwd
test ! -e "$HOME/Library/Application Support/EMS/Container"
test "$(git rev-parse HEAD)" = "$revision"
test -z "$(git status --porcelain)"
image_id="$(docker --host "$engine" build -q .)"
"$py" -m ems.supervisor container prepare --image "$image_id" --profile isolated
"$py" -m ems.supervisor container run
```

Ga in terminal 2 naar exact dezelfde `core`-map. Vraag starten aan en controleer de status opnieuw tot `last_event` de waarde `healthy` heeft en `last_check_unix` recent is.

```bash
../verifier/bin/python -m ems.supervisor container start
../verifier/bin/python -m ems.supervisor container status
```

Deze netwerkloze installatie heeft geen browseradres. Installeer geen LaunchAgent en configureer geen updatebron. Stop na controle de proef-Core via onderstaande opdrachten. Herhaal de statuscontrole tot `stopped`. Beëindig pas daarna de Supervisor in terminal 1 met Ctrl+C. De inschrijving en het testvolume blijven dan bewaard.

```bash
../verifier/bin/python -m ems.supervisor container stop
../verifier/bin/python -m ems.supervisor container status
```

## Technische naslag in de gecontroleerde checkout

- [managed-container.md](managed-container.md) beschrijft de twee containerprofielen en het procesbeheer.
- [container-updates.md](container-updates.md) beschrijft de tijdelijke catalogus en de updateproeven.
- [container-recovery.md](container-recovery.md) beschrijft de herstelpagina en de gevolgen van het terugzetten.
- [supervisor.md](supervisor.md) beschrijft ook de aparte native overdracht. Die valt buiten deze proef.

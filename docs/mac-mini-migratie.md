# Van een bestaande Mac mini naar beheerde EMS Core

Lees voor softwarebeheer na de migratie ook [Updates en herstel](updates-en-herstel.md).

**Status: proefversie.** De migratie staat los van de gewone Mac-update. Gebruik minimaal v0.51.2 voor de watchdog, de overdracht van de pushteller en een consistente databasekopie tijdens de repetitie. Gebruik voor een overdracht een uitgebrachte en beoordeelde versie die deze handleiding, het overdrachtsprogramma en de opstartblokkade in de oorspronkelijke installatie bevat. Een gewone update zet geen installatie over.

## Wat verandert er?

De lokale Supervisor beheert één Core met een eigen Docker-volume. De bestaande webpoort 8080 blijft bereikbaar op het lokale netwerk. De relay gebruikt de bestaande uitgaande verbinding. De interne relaypoort 8081 wordt niet gepubliceerd. Gebruik een vertrouwde lokale Docker-engine, een afgeschermd thuisnetwerk en een Mac met versleutelde opslag. Geef poort 8080 geen toegang vanaf internet.

De eerste start na de overdracht is **Alleen meekijken**. De thuisaccuregeling door EMS wordt onderbroken. Reken op minimaal 24 uur nieuwe waarnemingen totdat de installatiecontroles actieve regeling kunnen toestaan. Houd rekening met de zelfstandige werking van de omvormer tijdens deze periode. Plan een venster zonder lopend laadcommando of kritieke energievraag.

| Onderdeel | Na de overstap |
| --- | --- |
| Metingen, historie, gebruikers, meetpunten, installatiegrenzen en proefvergelijkingen | Gekopieerd uit een consistente SQLite-back-up |
| Instellingensleutel, automatisch Tibber-autopercentage, APNs en relay | Standaardbestanden onder `ems/data/secrets` worden overgezet. De proef controleert lokale leesbaarheid van versleutelde instellingen en de aanwezige autokoppeling. Controleer levering en versheid na de start. |
| Telefoons | Koppeling en per telefoon verleende rechten blijven bewaard. Open koppelcodes en websessies vervallen. |
| Auto en thuisaccu | De voorkeuren voor Tibber Slim laden en Elke nacht vol blijven bewaard. Het nachtplan kan pas weer worden uitgevoerd na het inschakelen van de thuisaccuregeling. |
| Tijdelijke opdrachten, leidende meetbronnen, stekkers | Tijdelijke batterijopdrachten en eerdere vrijgave vervallen. Controleer de meetbronnen en geef schakelen per stekker opnieuw vrij indien gewenst. |
| Bestaande bestanden | De oude installatie, het logboek en eerdere back-ups blijven op de host. Er komt een extra privékopie in `~/Library/Application Support/EMS/BeforeContainer`. Behandel deze als gevoelig. |

## 1. Eerst een oefening naast de normale installatie

Rond [de tijdelijke proef van deel A](mac-mini-pilot.md) af. De optionele permanente proef van deel B gebruikt dezelfde beheerlocatie. Stop als er al een map `Container` of `BeforeContainer` staat. Bewaar bestaande gegevens en onderzoek eerst van wie die zijn.

Gebruik een standaardinstallatie met de twee oorspronkelijke LaunchAgents, een lokale beheerder, een draaiende Docker Desktop met de lokale Unix-socket, Python 3.12 en voldoende vrije ruimte op de Mac én in Docker. Reken op meerdere keren de omvang van de database. Afwijkende paden, sleutels uit de omgeving, eigen configuratie, een ontbrekende beheerder of een klaargezet herstel vragen om afzonderlijk onderzoek.

Bouw het image op de Mini uit een **schone checkout van dezelfde beoordeelde versie** met de openbare standaardconfiguratie. Gebruik de productiecheckout uitsluitend als bron van de overdracht. Neem de echte paden naar beide mappen over in de volgende opdrachten. Voer de blokken afzonderlijk uit en stop bij elke fout.

```sh
bron="$HOME/EnergyManagementSystem"
bouw="$HOME/ems-schone-release"
engine="unix://$HOME/.docker/run/docker.sock"
cd "$bouw"
git status --short
git rev-parse HEAD
git -C "$bron" rev-parse HEAD
```

De bouwmap moet schoon zijn en de commits moeten exact overeenkomen. Controleer dat de tag en de herkomst vertrouwd zijn. Als de twee installaties afwijken, eerst de juiste versie klaarzetten.

```sh
image="$(docker --host "$engine" build --build-arg EMS_REVISION="$(git rev-parse HEAD)" -q .)"
cd "$bron"
.venv/bin/python -B -m ems.migrate_mini check --image "$image"
.venv/bin/python -B -m ems.migrate_mini rehearse --image "$image"
```

De oefening maakt een tijdelijke privékopie. De overdracht verloopt via een lokale pipe naar een tijdelijke container zonder netwerk. Alleen de benoemde bestanden gaan mee. Het programma controleert de inhoud, de versie, de Python-broncode van Core, de project- en afhankelijkheidsbestanden, het databaseschema en de lokale sleutels. Een tweede kopie start met proefbronnen en zonder voertuigbestanden. Twee opeenvolgende gereedheidscontroles moeten bij dezelfde start horen. De proef laat het oorspronkelijke proces draaien. Bij normale afloop ruimt ze het tijdelijke volume op. Een afgebroken proef kan gevoelige kopieën achterlaten. Controleer die op eigendom en gebruik geen algemene Docker-opruimactie.

### Als de controle van de LaunchAgents stopt

De standaardwatchdog van v0.51.0 bevatte ongeldig XML-commentaar. Bij een upgrade met het installatiescript van v0.51.1 krijgt de watchdog geldig XML. De bijgewerkte migratiecontrole herkent ook het exacte oude commentaar in het geheugen. Beide startopdrachten en de omgevingsvariabelen worden nog steeds gecontroleerd. De controle schrijft geen LaunchAgents terug.

Bij `invalid_service_plist` (EMS) of `invalid_watchdog_plist` (watchdog) kon EMS het betreffende bestand niet lezen als een geldige property list. Laat beide diensten draaien. Controleer lokaal de herkomst en eventuele eigen aanpassingen. Gebruik bij een standaardinstallatie de reguliere upgrade naar v0.51.1 of nieuwer en bouw een nieuw image van dezelfde commit. Herhaal `check` en `rehearse` voordat je een overdracht plant. Stop bij een aanhoudende fout. Deel geen plist-inhoud.

### Als de controle van de bestanden of kopie stopt

De nieuwe migratiecontrole neemt ook de teller voor relaymeldingen mee. Gewone `.DS_Store`-bestanden van Finder gaan niet mee. De controle blijft onbekende bestanden en symbolische koppelingen weigeren. De databasekopie en de tellingen gebruiken hetzelfde SQLite-leesmoment, ook als EMS intussen een nieuwe meting opslaat.

| Melding | Wat te doen |
| --- | --- |
| `source_unexpected_file`, `source_invalid_file_size` | Controleer lokaal welke extra, lege of te grote bestanden er zijn. Verwijder niets om de controle te passeren. |
| `source_invalid_push_counter` | Laat de teller staan. Onderzoek de lokale relayregistratie en de laatste geldige back-up. |
| `source_unsafe_entry`, `source_unsafe_code`, `snapshot_symlink`, `snapshot_secrets_path` | Controleer lokaal op afwijkende bestandstypen, paden of koppelingen. |
| `snapshot_database_missing_or_restore_pending` | Controleer de database en of er een herstel klaarstaat. |
| `snapshot_integrity`, `snapshot_count_mismatch` | De databasekopie is niet goedgekeurd. Controleer de bestaande back-up en onderzoek de oorzaak voor een nieuwe poging. |

Stop bij elke fout. Deel alleen de foutcategorie. Stuur geen bestanden, bestandsnamen of waarden door.

Bij een fout geeft de proef alleen de fase terug. Bij `transfer_permission_denied` controleer je de leesrechten in het gebouwde image. Houd de private umask aan. Bij `transfer_source_mismatch` of `transfer_version_mismatch` vergelijk je de schone bouwmap en bronversie. Bij `transfer_insufficient_space` controleer je de vrije ruimte in Docker. Bij `transfer_integrity` controleer je de kopie. Bij `configuration_identity_or_keys` controleer je de standaardconfiguratie, beheerder en sleutelbestanden lokaal. Bij `observation_mode_setup` of `offline_startup_check` laat je de huidige dienst draaien en onderzoek je eerst de proefkopie. Stuur geen gevoelige bestanden mee.

**Stop hier voor de beslissing over de echte omschakeling.** Meld alleen versies, controles, aantallen en foutcategorieën. Deel geen logregels, namen, sleutels, tokens of exports.

## 2. Overdragen in een goedgekeurd onderhoudsvenster

1. Controleer een onafhankelijke, beveiligde back-up met de database, configuratie en sleutels. Controleer in EMS dat er geen actieve opdrachten zijn. Zet de installatie eerst bewust op Alleen meekijken, schakel operationele accubediening uit en laat EMS de wijziging toepassen. Controleer de actieve status. Dit zorgt ook voor een veilige terugval.
2. Sluit de oude diensten na toestemming af. Gebruik de normale beheerder van de LaunchAgents en zo nodig een lokale Terminal. Voer dit pas uit als je de onderbreking hebt ingepland.

```sh
domein="gui/$(id -u)"
label=com.jeroenniesen.ems
launchctl disable "$domein/$label.watchdog"
launchctl disable "$domein/$label"
launchctl bootout "$domein/$label.watchdog"
launchctl bootout "$domein/$label"
```

3. Wacht tot de dienst volledig is gestopt en poort 8080 vrij is. Stop bij twijfel. Het programma controleert beide uitgeschakelde diensten, de afwezigheid van de containerdienst en het exclusieve schrijversslot. Gebruik in dezelfde shell het eerder gecontroleerde image.

```sh
cd "$bron"
.venv/bin/python -B -m ems.migrate_mini transfer --image "$image"
```

4. Controleer na het stoppen de werkelijke modus op de thuisaccu. Bevestig alleen bij autonome modus zonder actieve opdracht met `AUTO` en daarna met `OVERDRAGEN`. Bij twijfel afbreken. EMS eist daarnaast dat de laatste opgeslagen opdracht bevestigd op `auto` staat. Dat is een historische controle en geen actuele uitlezing. Bij `require_confirmed_auto` de overdracht staken. Pas de database nooit handmatig aan. De definitieve kopie wordt opnieuw gemaakt en getest. De container blijft gestopt. Een overdrachtsmarkering blokkeert de oude Core. Laat de oorspronkelijke checkout op zijn plaats. Verwijder de markering nooit handmatig.
5. Start eerst de Supervisor op de voorgrond. Open een tweede venster in de productiecheckout voor de tweede groep opdrachten.

```sh
.venv/bin/python -B -m ems.supervisor container run
```

```sh
.venv/bin/python -B -m ems.supervisor container start
.venv/bin/python -B -m ems.supervisor container status
curl -fsS --noproxy '*' http://127.0.0.1:8080/health/live
curl -fsS --noproxy '*' http://127.0.0.1:8080/health/ready
```

Controleer een recente `last_check_unix`, `last_event=healthy`, één Core en twee keer HTTP 200. Controleer daarna vanuit EMS de werkelijke modus, de P1-, auto-, zon- en accumetingen, de stroomlimieten, het actuele autopercentage, de Tibber-rol, de nachtvoorkeur en de iPhone zowel thuis als via mobiel internet. Controleer na toestemming de meldingendienst. Verifieer de verbindingen opnieuw na een normale herstart. Laat actieve aansturing uit bij ontbrekende of verouderde metingen. De host-watchdog blijft uitgeschakeld. Controleer afzonderlijk de bewaking van de nieuwe dienst.

## 3. Opstarten en bijwerken

De Supervisor schrijft een voorstel voor een LaunchAgent in `~/Library/Application Support/EMS/Container`. Controleer het interpreterpad en de Docker-socket. Sluit na de voorgrondproef uitsluitend de voorgrond-Supervisor af met Ctrl-C. Dat laat de container draaien. Plan de dienst na goedkeuring voor dezelfde gebruiker. Overschrijf geen bestaande agent.

```sh
domein="gui/$(id -u)"
beheer="$HOME/Library/Application Support/EMS/Container"
dienst=com.jeroenniesen.ems.container.plist
doel="$HOME/Library/LaunchAgents/$dienst"
plutil -lint "$beheer/$dienst"
test ! -e "$doel" && install -m 600 "$beheer/$dienst" "$doel" && launchctl bootstrap "$domein" "$doel"
```

Controleer de status opnieuw. Test een volledige herstart onder toezicht. Docker Desktop en de LaunchAgent zijn in deze opzet afhankelijk van de gebruikerssessie. Onbeheerd herstel na stroomuitval vóór inloggen is nog niet aangetoond. Gebruik de installatie pas permanent als deze beperking acceptabel is en de opstartproef slaagt.

[Ondertekende updates](container-updates.md) vereisen afzonderlijke registratie van een vertrouwde catalogus en goedkeuring per versie. Gebruik de testcatalogus uitsluitend met proefgegevens. De nieuwe Mini accepteert een update alleen als de draaiende Core meekijkt en de opgeslagen instellingen ook op meekijken staan met operationele bediening uit. Een actieve batterijregeling kan de update dus tegenhouden. Controleer na iedere update de actuele metingen en voorwaarden voor hervatting, inclusief de observatieperiode als die opnieuw vereist is. De update schakelt de accuregeling nooit zelf in. Laat de oude native upgradeprocedure na de overdracht buiten gebruik.

## 4. Terug naar de oorspronkelijke installatie

Deze terugweg geldt alleen vóór de eerste wissel van containergeneratie. Het oorspronkelijke systeem wordt hervat vanaf het moment van overdracht. Latere wijzigingen, metingen en vernieuwde autorisaties blijven op het bewaarde Docker-volume. De terugkeer vergelijkt de opgeslagen accounts, duurzame toegangstokens, telefoonrechten, web- en relayinstellingen en overgedragen sleutels met het gestopte volume. Een wijziging, ook van een vernieuwde Tibber-koppeling, kan automatische terugkeer blokkeren. Bij `return_requires_manual_reconciliation` of een onduidelijke status beide installaties gestopt laten en de actuele rechten en sleutels onder beheer herstellen. De controle weigert ook een eerdere vrijgave voor actieve regeling op het volume en een onbevestigde of geforceerde laatste batterijopdracht. Na een zuivere meekijkproef kan de opdrachthistorie leeg zijn. Bestaande websessies, open koppelcodes, tijdelijke opdrachten, leidende meetbronnen en schakelrechten voor stekkers vervallen ook op de oorspronkelijke installatie bij terugkeer. Controleer de voertuigkoppeling opnieuw na terugkeer.

1. Gebruik in de oorspronkelijke checkout opnieuw `domein="gui/$(id -u)"` en `label=com.jeroenniesen.ems`. Zet de container eerst op Alleen meekijken met operationele bediening uit. Controleer de autonome stand op de thuisaccu. Vraag de nog draaiende Supervisor om `container stop` en wacht op `desired=stopped` én `last_event=stopped`. Sluit de voorgrond-Supervisor af of meld de geïnstalleerde containerdienst af met `launchctl bootout "$domein/com.jeroenniesen.ems.container"`. Verplaats de bijbehorende container-plist buiten LaunchAgents. Laat de oorspronkelijke diensten uit.
2. Voer vanuit de oorspronkelijke checkout `.venv/bin/python -B -m ems.migrate_mini rollback` uit. Bevestig eerst de actuele autonome accustand met `AUTO` en vervolgens de terugkeer naar de momentopname. De controle weigert bij een actieve container, een andere Docker-engine, een lopende update of een afwijkende generatie. Alleen de gestopte container wordt verwijderd. Het volume en de back-up blijven bewaard.
3. Na een geslaagde terugkeer kun je de oorspronkelijke LaunchAgents laden. Controleer opnieuw de actieve modus, gezondheid, rechten en metingen.

```sh
launchctl enable "$domein/$label"
launchctl enable "$domein/$label.watchdog"
launchctl bootstrap "$domein" "$HOME/Library/LaunchAgents/$label.plist"
launchctl bootstrap "$domein" "$HOME/Library/LaunchAgents/$label.watchdog.plist"
```

### Afgebroken overdracht vóór de markering

Bij een fout vóór de overdrachtsmarkering moet eerst vaststaan dat er geen tweede Core kan starten. Controleer dat de oorspronkelijke markering en de verwijzing `Container/native-marker` beide ontbreken, dat beide beheerdiensten uit staan en dat de Docker-engine dezelfde is. Bij een achtergebleven tijdelijke worker of een container met onduidelijke eigenaar eerst stoppen en de herkomst onderzoeken. Als er aantoonbaar nog geen container is aangemaakt en de gegevens uitsluitend van deze afgebroken proef zijn, kan de lokale beheerder de proefmappen onder een nieuwe private naam bewaren en de oude diensten hervatten met stap 3. Bewaar ook het afgezonderde volume en noteer de herkomst. Controleer vóór een nieuwe poging de vrije ruimte en oefen opnieuw. Verwijder geen markering of Docker-volume om de controle te omzeilen.

Bij een onduidelijke Docker-status, een gedeeltelijke overdracht of een mislukte terugkeer beide diensten gestopt laten en de beheerstatus onderzoeken. Na een update geldt het afzonderlijke [herstelproces voor containers](container-recovery.md).

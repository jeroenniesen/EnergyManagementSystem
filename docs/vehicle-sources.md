# Eén auto en één laadpaal

## De auto instellen

Kies in de webinterface **Auto → Auto en weekschema** of in iOS **Instellingen → Auto en laden** het merk en de uitvoering. Controleer ook de [laadgroep en hoofdzekering](car-profiles.md). Controleer de bruikbare accucapaciteit voor jouw uitvoering. Vul die zelf in als je auto ontbreekt. Bij een bekend model gebruikt EMS het laagste van de ingestelde laadsnelheid en de AC-limiet van de auto. De modelkeuze geeft EMS geen toegang tot de auto.

Kies onder **Instellingen → Auto** op web of iOS één bron voor het percentage. Zelf invullen is de standaard. Voor automatisch uitlezen zijn laadadvies, de live omgeving en een eenmalige koppeling nodig. Bij een wijziging van omgevingsvariabelen moet je de EMS-service herstarten.

## Home Assistant

Kies één sensor voor de tractiebatterij van de auto, bijvoorbeeld `EMS_EV_HA_ENTITY=sensor.auto_accupercentage`. Controleer in Home Assistant dat het percentage en de tijd kloppen. EMS gebruikt de opgeslagen Home Assistant-verbinding van de verbruikers. Je kunt ook beide variabelen `EMS_EV_HA_URL` en `EMS_EV_HA_TOKEN` instellen voor een aparte verbinding. EMS leest alleen de gekozen [sensor via de REST API](https://developers.home-assistant.io/docs/api/rest/). De tijd is die van de laatste rapportage of wijziging in Home Assistant.

## Tibber

Controleer of de auto via de Tibber Data API een percentage rapporteert. Voor deze koppeling is een eigen [OAuth-client](https://data-api.tibber.com/docs/auth/) met [leestoegang voor voertuigen](https://data-api.tibber.com/docs/scopes/) nodig. Het prijstoken volstaat hiervoor niet.

### Koppelen vanuit EMS

1. Open EMS thuis als beheerder. Kies bij **Instellingen → Auto en laden** je auto, zet laadadvies aan en kies **Tibber** als bron voor de accustand. Sla op en kies **Verbind met Tibber**. Een telefoon met alleen apparaatmachtiging verwijst je naar de lokale beheerpagina.
2. Kies **Ik heb al een client-ID** of **Help me aan een client-ID**. Neem het terugkeeradres van EMS exact over bij [Tibber](https://data-api.tibber.com/clients/manage/). Geef leestoegang voor je account, profiel, e-mailadres, woningen en voertuigen en sta offline toegang toe (`openid profile email offline_access data-api-user-read data-api-homes-read data-api-vehicles-read`). Vul de **Client ID** in. Heb je van Tibber ook een **Client Secret** gekregen? Vul dat in het aparte wachtwoordveld van de webinterface in. Gebruik bij voorkeur HTTPS of open [EMS op de Mac mini zelf](http://localhost:8080/#manage/settings/ev). Deel het geheim niet en plak het nooit in de Client ID. De Mini gebruikt het rechtstreeks bij Tibber en bewaart het na bevestiging versleuteld voor toekomstige metingen.
3. Bij een Mini met actieve EMS-relay verschijnt `https://relay.smart-energy-manager.com/v1/tibber/return`. Gebruik dit adres [precies zoals het er staat](https://data-api.tibber.com/docs/managing-clients/). Kies **Ga verder** en **Controleer de code**. Ga alleen door als je zelf deze koppeling hebt gestart en beide schermen dezelfde zes cijfers tonen. Geef bij Tibber toestemming. Ga terug naar het open EMS-scherm. Je hoeft geen terugkeeradres te plakken.
4. Kies je auto en controleer de stand en het tijdstip van het laatste contact. EMS bewaart de nieuwe koppeling pas na ontvangst van een geldige stand. Een mislukte poging laat de eerdere koppeling intact. Via **Bekijk mijn auto** ga je naar het laadadvies. Onder **Verbinding beheren** kun je opnieuw verbinden of ontkoppelen. **Controleer verbinding** doet een nieuwe controle, hooguit eens per vijftien seconden.

**Je opent EMS vanaf een ander apparaat via HTTP.** Als lokale beheerder kun je via het privé-IP-adres of de lokale naam van de Mini (bijvoorbeeld `mini.local`) beide velden invullen. De waarschuwing en de knop **Toch via HTTP versturen** verschijnen bij elke poging. Via HTTP kan iemand die het netwerkverkeer onderschept het geheim lezen of de pagina aanpassen. Gebruik deze optie alleen op je vertrouwde thuisnetwerk. De versleutelde opslag op de Mini beschermt het transport niet.

**Je ziet alleen een Client ID of geen invoervelden.** Open de webinterface met HTTPS of ga op de Mac mini zelf in Safari naar `http://localhost:8080/#manage/settings/ev`. Dat kan ook via Schermdeling. Op een andere computer of telefoon verwijst localhost naar dat apparaat. Laat het terugkeeradres van de relay bij Tibber staan. Annuleer een eventuele oude poging en begin een nieuwe met zowel de Client ID als het Client Secret. Kies **Mijn client werkt zonder geheim** alleen als je zeker weet dat jouw registratie dit ondersteunt.

**Je hebt het scherm opnieuw geopend.** Open binnen tien minuten dezelfde beheersessie. De webinterface haalt de autolijst automatisch op zodra de toestemming is bevestigd. Kies zo nodig **Verder met koppelen**. Houd bij gebruik van de relay het oorspronkelijke Tibber-scherm open tot je toestemming hebt gegeven. Is dat scherm weg voordat je toestemming hebt gegeven, kies dan **Poging annuleren** en start opnieuw.

**Je hebt al toestemming gegeven, maar ziet geen auto.** Het terugkeerscherm bevestigt alleen dat Tibber heeft geantwoord. Zie je nog de zes cijfers, kies dan **Al toestemming gegeven? Zoek mijn auto**. Weigert Tibber de clientgegevens, controleer of ID en geheim van dezelfde client zijn en geef opnieuw toestemming. Is alleen de autolijst niet geladen, kies dan **Opnieuw zoeken**. Als Tibber tijdelijk geen lijst kan geven, blijft je toestemming beschikbaar tot tien minuten na de start. Controleer bij een lege lijst of je in Tibber met het juiste account bent ingelogd en de auto onder Power-ups staat. Is de koppelpoging verlopen, geef dan opnieuw toestemming.

**Je gebruikt de lokale route.** Zonder actieve relay of met **Andere koppelmethode → Mijn Tibber-client gebruikt localhost** blijft `http://localhost:8080/tibber-return.html` beschikbaar. Op de Mini via `http://localhost:8080` en in de lokale iOS-beheersessie volgt de volgende stap vanzelf. Op een ander apparaat verwijst localhost naar dat apparaat. Als de pagina daar niet opent, kopieer dan het hele adres na toestemming, inclusief `code` en `state`, en plak het alleen in het wachtende EMS-scherm. Verschijnt de terugkeerpagina wel, gebruik dan zo nodig **Kopieer terugkeeradres** op die pagina. Deel het adres nooit.

**Voor beheerders.** Werk eerst de relay en daarna de Mini en de app bij. De relay bewaart de koppelpoging alleen in het geheugen van één proces. Herstarten beëindigt de poging. De browser bevestigt de koppeling met een eenmalig formulier en een beveiligde cookie. De eenmalige code is maximaal twee minuten beschikbaar voor de startende Mini via ondertekende verzoeken, binnen de totale tien minuten. Ook als het tabblad gesloten is, haalt de Mini de code zelf op. Bij een weggevallen antwoord kan alleen dezelfde Mini met hetzelfde ontvangstkenmerk de code opnieuw ophalen tot de ontvangst bevestigd is. De Mini wisselt de code rechtstreeks bij Tibber in met [PKCE](https://data-api.tibber.com/docs/auth/). De relay ontvangt geen toegangstoken, vernieuwingstoken of PKCE-verificatiesleutel. Houd toegangslogs voor deze routes uit en verwijder URL’s en headers uit eventuele extra proxylogs.

Slim laden kan aan blijven bij Tibber. EMS leest alleen uit. Er is geen terminalopdracht of herstart nodig. De toestemming staat versleuteld in `secrets/tibber-vehicle.json` naast de database. Bewaar bij een upgrade de datamap met bijbehorende sleutel. De koppeling is gebonden aan de gekozen auto. Bij een modelwijziging controleer je de selectie opnieuw. **Ontkoppel** stopt het uitlezen in EMS. Trek voor volledige intrekking ook de toestemming bij Tibber in.

### Bestaande serverkoppelingen

Bij een ingestelde `EMS_EV_TIBBER_GRANT` blijft de server het bestand beheren. Alleen voor deze alternatieve route gelden de volgende stappen.

1. Registreer `http://localhost:8769/callback` als terugkeeradres. Gebruik op de EMS-server een privémap van het account waarmee EMS draait.
2. Start vanuit de Python-omgeving van EMS de opdracht `python -m ems.link_vehicle /absoluut/pad/naar/privémap/auto.json`. Gebruik een nieuw bestand.
3. Volg de link op diezelfde computer, geef toestemming en kies de woning en de auto. De koppeling bewaart toestemming en clientgegevens in een bestand dat alleen de eigenaar mag lezen en schrijven.
4. Stel `EMS_EV_TIBBER_GRANT` in op het absolute pad van het bestand. De service moet dit kunnen vervangen bij het vernieuwen van toestemming.

EMS verwacht `storage.stateOfCharge` als percentage en gebruikt de laatste contacttijd van het apparaat. Controleer bij de eerste rit of de bron bij de juiste auto hoort. Een recent contact met een dienst garandeert geen recente meting in de auto.

## Tijdens het laden

EMS vraagt de gekozen bron ongeveer elke vijf minuten uit. Na vijftien minuten toont EMS de stand als laatst bekend en gebruikt deze niet meer voor nieuwe berekeningen. Een slapende auto hoeft geen storing te zijn. Bij een aanhoudende verbindingsfout krijg je na een halfuur maximaal één melding per dag. Als de Peblar sinds een recent Tibber-contact in dezelfde laadsessie energie heeft gemeten, kan EMS daarnaast een schatting tonen op basis van de ingestelde capaciteit en het laadrendement. Die schatting telt nooit mee in het plan. Een nieuwere handmatige invoer krijgt voorrang tot een nieuw bericht van de auto. Bij een handmatige stand kan EMS gemeten laadsessies meetellen. Bij een automatisch percentage zou dat de energie dubbel tellen.

De [lokale Peblar-interface](https://developer.peblar.com/local-rest-api/openapi.bundled.yaml) geeft de stekkerstatus, het vermogen en geladen energie door. Het huidige accupercentage ontbreekt. Bij een geplande laadperiode binnen drie uur en een recente bevestiging dat de kabel los is, kan EMS via de bestaande meldingsinstellingen vragen de auto aan te sluiten. Bij een aangesloten auto, een storing of een verouderde meting blijft die herinnering uit. Zonder laadpaalkoppeling kan EMS alleen vragen de kabel te controleren.

De melding hoort bij het huidige laadadvies. De [meerdaagse proef](joint-shadow.md) draait apart en stuurt geen opdrachten naar de paal.

## De eerste rit controleren

- Kijk na het koppelen of de naam van de auto klopt. Vergelijk het percentage met de Tesla-app en bekijk ook de contacttijd. Een waarde van 0% is een geldige stand.
- Laat de auto een keer slapen. Als Tibber geen nieuw contact meldt, hoort de oude stand als **Laatst bekend** zichtbaar te blijven. Controleer bij het volgende contact of de stand weer actueel wordt. Je hoeft hiervoor geen percentage in te vullen.
- Laat Tibber een normale laadsessie plannen. Controleer in EMS of het verbruik zichtbaar is. Een eventuele Peblar-schatting hoort apart te staan en verdwijnt bij een nieuwe stand of een andere laadsessie.
- Controleer na de eerstvolgende reguliere EMS-update of de koppeling nog bestaat en de contacttijd opnieuw oploopt. Je hoeft hiervoor niets aan de LaunchAgent toe te voegen.

Noteer bij een probleem het tijdstip, de melding en het moment van het laatste contact. Laat codes, volledige terugkeeradressen, voertuig-ID’s en tokens weg.

# Eén auto en één laadpaal

## De auto instellen

Kies in de webinterface **Auto → Auto en weekschema** of in iOS **Instellingen → Auto en laden** het merk en de uitvoering. Controleer ook de [laadgroep en hoofdzekering](car-profiles.md). Controleer de bruikbare accucapaciteit voor jouw uitvoering. Vul die zelf in als je auto ontbreekt. Bij een bekend model gebruikt EMS het laagste van de ingestelde laadsnelheid en de AC-limiet van de auto. De modelkeuze geeft EMS geen toegang tot de auto.

Kies onder **Instellingen → Auto** op web of iOS één bron voor het percentage. Zelf invullen is de standaard. Voor automatisch uitlezen zijn laadadvies, de live omgeving en een eenmalige koppeling op de EMS-server nodig. Herstart de EMS-service na het wijzigen van de omgevingsvariabelen. Houd tokens, wachtwoorden en toestemmingsbestanden buiten de projectmap.

## Home Assistant

Kies één sensor voor de tractiebatterij van de auto, bijvoorbeeld `EMS_EV_HA_ENTITY=sensor.auto_accupercentage`. Controleer in Home Assistant dat het percentage en de tijd kloppen. EMS gebruikt de opgeslagen Home Assistant-verbinding van de verbruikers. Je kunt ook beide variabelen `EMS_EV_HA_URL` en `EMS_EV_HA_TOKEN` instellen voor een aparte verbinding. EMS leest alleen de gekozen [sensor via de REST API](https://developers.home-assistant.io/docs/api/rest/). De tijd is die van de laatste rapportage of wijziging in Home Assistant.

## Tibber

Controleer of de auto via de Tibber Data API een percentage rapporteert. Voor deze koppeling is een eigen [OAuth-client](https://data-api.tibber.com/docs/auth/) met [leestoegang voor voertuigen](https://data-api.tibber.com/docs/scopes/) nodig. Het prijstoken volstaat hiervoor niet.

1. Registreer `http://localhost:8769/callback` als terugkeeradres. Gebruik op de EMS-server een privémap van het account waarmee EMS draait.
2. Start vanuit de Python-omgeving van EMS de opdracht `python -m ems.link_vehicle /absoluut/pad/naar/privémap/auto.json`. Gebruik een nieuw bestand.
3. Volg de link op diezelfde computer, geef toestemming en kies de woning en de auto. De koppeling bewaart toestemming en clientgegevens in een bestand dat alleen de eigenaar mag lezen en schrijven.
4. Stel `EMS_EV_TIBBER_GRANT` in op het absolute pad van het bestand. De service moet dit kunnen vervangen bij het vernieuwen van toestemming.

EMS verwacht `storage.stateOfCharge` als percentage en gebruikt de laatste contacttijd van het apparaat. Controleer bij de eerste rit of de bron bij de juiste auto hoort. Een recent contact met een dienst garandeert geen recente meting in de auto.

## Tijdens het laden

EMS vraagt de gekozen bron ongeveer elke vijf minuten uit. Een automatisch gerapporteerd percentage ouder dan vijftien minuten wordt afgekeurd. Een nieuwere handmatige invoer krijgt voorrang tot een nieuw bericht van de auto. Bij een handmatige stand kan EMS gemeten laadsessies meetellen. Bij een automatisch percentage zou dat de energie dubbel tellen.

De [lokale Peblar-interface](https://developer.peblar.com/local-rest-api/openapi.bundled.yaml) geeft de stekkerstatus, het vermogen en geladen energie door. Het huidige accupercentage ontbreekt. Bij een geplande laadperiode binnen drie uur en een recente bevestiging dat de kabel los is, kan EMS via de bestaande meldingsinstellingen vragen de auto aan te sluiten. Bij een aangesloten auto, een storing of een verouderde meting blijft die herinnering uit. Zonder laadpaalkoppeling kan EMS alleen vragen de kabel te controleren.

De melding hoort bij het huidige laadadvies. De [meerdaagse proef](joint-shadow.md) draait apart en stuurt geen opdrachten naar de paal.

# Peblar Business · inventarisatie vóór installatie

EMS blijft in adviesmodus. De simulator werkt lokaal, zonder verbinding, zonder instellingen van de bewoner en zonder opdrachten aan een auto, laadpaal of batterij. De productieomgeving gebruikt ongewijzigd de HomeWizard-meting. Vul de installatiegegevens in een privé-exemplaar in. Zet geen serienummers, adressen, tokens, pasnummers of pincodes in Git.

## Installatiekaart

| Gegeven | Voorlopige waarde | Hoe te bevestigen |
|---|---|---|
| Model en firmware | Peblar Business besteld, uitvoering onbekend | Productnummer en firmware van het geleverde exemplaar |
| Hoofdaansluiting | Onbekend | Aantal fasen en aansluitwaarde per fase laten bevestigen |
| Laadgroep | Onbekend | Beveiliging, ingestelde limiet, kabel en fasevolgorde ten opzichte van de hoofdmeter door installateur laten vastleggen |
| Lokale lastverdeling | Onbekend | Meterbron, koppeling, stroomlimiet per fase en gedrag bij wegvallende meting door installateur laten bevestigen |
| Voertuig | Onbekend | AC-fasen, minimale stabiele stroom en maximaal AC-vermogen van het voertuig controleren. Vertrektijd en gewenste accustand blijven gebruikerskeuzes |
| Verrekening en autorisatie | Onbekend | Vaststellen wie de sessie beheert, of een laadpas nodig is en of de beheerder lokale toegang en later begrenzen toestaat |
| Andere schema’s | Onbekend | Auto, laadpaal, energieleverancier, zonneprogramma en eventuele backoffice inventariseren |
| Meting auto | HomeWizard in de bestaande EMS-opzet | Meetpunt en afbakening controleren, per sessie met Peblar vergelijken en één primaire bron kiezen |
| Toegang | Geen verbinding in fase 25 | Beschikbaarheid en toegangsrechten ter plaatse vaststellen. Begin bij voorkeur alleen-lezen |
| Herstel na uitval | Onbewezen | Later met bevoegd beheer controleren wat er gebeurt bij wegvallende netwerkverbinding, herstart en uitgeschakelde Mac mini |

## Welke interface gebruiken we?

| Interface | Uitlezen | Mogelijkheid volgens documentatie | Nog te verifiëren |
|---|---|---|---|
| [Lokale REST API](https://developer.peblar.com/local-rest-api/openapi.bundled.yaml) | API-versie en toegang, firmware, fasen, fouten, aansluiting, ingestelde en effectieve stroomgrens, beperkende bron, meterwaarden | Aparte leesmodus. Schrijftoegang kan ook stroombegrenzing en sessieautorisatie omvatten | Voorkeur voor fase 26. Controleer firmware, autorisatie, meetvertraging en samenloop met backoffice. Ga niet uit van automatisch verval van een limiet |
| [Modbus TCP](https://developer.peblar.com/modbus-api/) | Status, limieten, fasewaarden, energie | Stroombegrenzing met gedocumenteerde terugval via AliveTimeout en FallbackCurrent | Kandidaat voor een latere begrensde proef. Controleer versie, toegangsbeveiliging, invloed van andere schrijvers en werkelijk herstel bij uitval |
| [OCPP 1.6-J](https://peblar.com/chargers/business) | Afhankelijk van beheerpartij | Backoffice kan sessies en laadprofielen beheren | Bevoegdheden, verrekening en prioriteit van profielen laten bevestigen. EMS neemt de backoffice niet over |

[De fabrikant beschrijft beide lokale interfaces](https://support.peblar.com/hc/en-gb/articles/35386010277138-How-do-I-use-the-Modbus-and-REST-API). Beschikbaarheid op het geleverde exemplaar blijft open. Voor fase 26 is alleen uitlezen nodig. Een ondersteunde interface is geen toestemming om te schrijven. Kies hoogstens één schrijfroute na de proeven in de [roadmap](2026-12-18-peblar-business.md). Als een voorwaarde onzeker is, blijft EMS advies geven.

## Offline oefenen

Voer vanaf de projectmap uit met Python 3.12. De simulator gebruikt alleen de standaardbibliotheek.

```sh
python3 -m ems.peblar_sim
uv run --extra dev pytest ems/tests/test_peblar.py
```

De eerste kolom toont het gesimuleerde scenario. De tweede toont wat EMS uit de meting kan afleiden. De simulator levert dezelfde leesinterface als bedoeld voor fase 26 via [ChargerReader](../ems/sources/peblar.py). De decoder gebruikt de vier gegevensgroepen van WLAC v1.0, health, system, evinterface en meter. Het is een model van meetwaarden. HTTP, tijdstempels, meetvertraging en aanvullen na een herstart volgen bij de echte koppeling.

- Vergelijk aangesloten, wachtend op toestemming, gepauzeerd en vol. Bij dezelfde aansluitstatus en 0 W is de oorzaak onbekend. Een blokkade kan wel zichtbaar zijn als effectieve stroomlimiet van 0 mA met een beperkende bron.
- In het rekenvoorbeeld levert een kwartier op drie fasen bij 230 V en 16 A per fase 2.760 Wh. Een kwartier met een lokale beperking van 8 A voegt 1.380 Wh toe. Dit zijn fictieve waarden.
- Tijdens een minuut verbindingsverlies kan de auto doorladen. De ontbrekende meting levert geen nul op. Na herstel is de sessieteller in het voorbeeld 4.324 Wh. Gebruik de tellerstand één keer en tel geen schatting bij dezelfde periode op.
- Bij loskoppelen kan de teller nog de vorige sessie weergeven. De simulatie begint een nieuwe telling bij hervat laden na opnieuw aansluiten. Verifieer het echte resetmoment bij installatie.
- Geen van deze waarden bewijst het accupercentage van de auto. Laat de huidige handmatige invoer en de bijbehorende schatting beschikbaar.

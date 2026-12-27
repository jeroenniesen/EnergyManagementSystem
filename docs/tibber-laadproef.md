# Slim laden met Tibber vergelijken

Laat Slim laden bij Tibber aanstaan. Kies in EMS hetzelfde vertrek en hetzelfde minimumpercentage. De instelling **Ik gebruik Slim laden via Tibber** legt vast wie volgens jou de auto aanstuurt. De accubron staat hier los van. EMS leest geen toekomstig schema van Tibber. De proef kan niets naar de laadpaal of auto schrijven en verandert de regeling van de thuisbatterij niet.

## Eenmalig verbinden

1. Koppel de Peblar via **Instellingen → Mijn huis → Meter of apparaat toevoegen → Laadpaal**. Gebruik bij voorkeur ReadOnly en een nieuw token. Laat de load balancing van de laadpaal actief. Zie [fase 39](fase-39-joulo.md) voor de expliciete keuze bij ReadWrite en voor bestaande serverconfiguraties.
2. Verbind één [automatische bron voor de accustand](vehicle-sources.md) via **Instellingen → Auto en laden**. Kies bij Tibber na opslaan **Verbind met Tibber**. Voor Tibber Data is de eenmalige OAuth-toestemming voor voertuigen nodig. De prijskoppeling is daarvoor onvoldoende. De toegangstokens blijven op de EMS-server.
3. Controleer in Mijn huis de hoofdzekering, de laadgroep en de aparte EV-meter. De stromen L1, L2 en L3 bij de laadpaal zijn laadstromen. Ze vertellen niet hoeveel stroom er nog voor het hele huis beschikbaar is.
4. Kies op web **Instellingen → Auto** of op iOS **Instellingen → Auto en laden**. Zet laadadvies aan, kies je accubron en bevestig dat je Slim laden via Tibber gebruikt. Sla op met een beheerdersaccount. Het kiezen van Tibber als bron alleen start geen vergelijking.
5. Controleer onder **Auto → Koppelen** het laatste contact en de laadpaal. Laat de auto tot het vertrekmoment aangesloten. Zet de bevestiging uit als je Slim laden uitzet. Er volgt nooit een automatische overname.

## Volg je laadbeurt onder Auto

- **Laadplan** toont de verwachte accustand bij vertrek. Tik op een laadmoment in de grafiek of de lijst en kies **Huis** om te zien hoeveel stroom EMS dan voor huis, thuisaccu en auto verwacht. Een streepje betekent dat EMS het vermogen niet betrouwbaar kan schatten.
- Onder **Wat als de zon verandert?** kun je de verwachte opwek variëren en één of twee uur eerder vertrekken uitproberen. Kies een laadmoment en geef aan dat de auto die dag van 08.00 tot 18.00 uur weg is. EMS berekent dan opnieuw welke momenten overblijven. **Herstel verwachting** brengt je terug naar het actuele advies. Deze keuzes veranderen je weekschema, meldingen en proefplan niet. Ook **Nu laden bekijken** is alleen een voorbeeld.
- **Proefplan** laat zien hoe EMS zou laden. Zodra de auto is aangesloten en er een volledig plan is, legt EMS dat vóór de eerste laadstap vast. Kies 0%, 50% of 125% van de verwachte zon om te zien wat er zou veranderen. Met 100% zie je weer het vastgelegde plan. De proef houdt rekening met de ruimte die nodig is voor je huis en thuisaccu.
- **Controle** toont de laatste controle door EMS en het moment van het laatste Tibber-contact. Bij een accustand ouder dan een kwartier wacht EMS op een nieuwe meting. Je hoeft geen percentage in te vullen. Na afloop kun je de metingen van de laadpaal en de aparte autometer naast elkaar leggen.
- **Vergelijk** laat je één vertrek of de recente vertrekken bekijken. Per vertrek zie je wanneer EMS het doel voor het eerst bevestigd zag. De twee tijdlijnen lopen over dezelfde periode. Met bedieningsrechten kun je 7, 14 of 28 dagen vergelijken. In **Archief** vind je ook oude vertrekken, tot maximaal 64 in totaal. Alleen de huidige installatie telt mee voor het totaal. De laatste vier vertrekken hebben bij voldoende gegevens ook een tijdlijn. Kies **Tijden** voor de afzonderlijke laadmomenten. Het kostenverschil is een schatting. Tibber heeft het laden aangestuurd.

Bij een vergelijkbaar vertrek met minstens tien procentpunt extra lading schat EMS het laadrendement. EMS deelt de geschatte toename van de energie in de auto door de gemeten energie van de laadpaal. De ingestelde accucapaciteit en de afronding van het autopercentage beïnvloeden dit getal. Onmogelijke waarden blijven weg. EMS past het ingestelde rendement niet automatisch aan.

Onder **Controle** zie je met bedieningsrechten hoeveel metingen bruikbaar zijn. Na vijf bruikbare metingen in de afgelopen 28 dagen kan EMS bij een aangesloten auto met een actuele laadpaalmeting rekenen met je persoonlijke laadprofiel. Een andere auto of gewijzigde installatie moet eerst eigen metingen verzamelen. Bij tien vergelijkbare vertrekken en een bruikbaar profiel heb je genoeg gegevens voor een eerste beoordeling. Tibber blijft het laden regelen.

Een gebruiker met bedieningsrechten ziet een eventuele Joulo-vergoeding apart bij de echte laadbeurt. EMS koppelt de registratie pas nadat de laadsessie is afgesloten en het tijdvak en de hoeveelheid overeenkomen. Meerdere registraties kunnen samen één laadbeurt vormen. De vergoeding telt nooit mee in het verschil tussen de plannen.

## Na een herstart

EMS bewaart het lopende proefplan lokaal en controleert het elke minuut. Na een korte herstart wacht EMS op de laadpaal en de autobron. Hervatten kan alleen als de aansluiting, het doel en de beschikbaar gebleven metingen bij elkaar passen. Bij een meetgat langer dan zeven minuten vervalt de vergelijking. Schakel je de bevestiging van Slim laden of het laadadvies uit, dan vervalt de lopende proef.

## Hoe de vergelijking werkt

EMS vervangt in de P1-meting alleen het vermogen van de aparte autometer door dat van het proefplan. Het vergelijkt de kosten voor het hele huis over dezelfde periode, met dezelfde kwartiertarieven, netto terugleverwaarde en gemeten thuisbatterij. De teller van de laadpaal is een onafhankelijke controle. Het zonnedeel is een schatting op basis van het overschot na huisverbruik. De bedragen zijn schattingen en bevatten geen vaste kosten.

De vergelijking gaat over laadtijden. Bij maximaal 5% verschil in kWh rekenen we met de kleinste hoeveelheid en verlagen we het grotere laadprofiel naar verhouding. We berekenen elk tijdvak opnieuw inclusief de overgang van teruglevering naar afname. Bij een groter verschil tonen we alleen beide hoeveelheden. In werkelijkheid zou de thuisbatterij zelf anders kunnen reageren.

Controleer de eerste vergelijkbare vertrekken. Zowel een duurdere als een goedkopere uitkomst is mogelijk. Kies een vertrek om de laadstart, energie, zonnestroom of de reden voor uitsluiting te zien. Verouderde gegevens, een losgenomen kabel, een gewijzigd doel, laadtijden buiten de bekende netgrens of onvoldoende overeenstemming tussen meters of geladen hoeveelheden kunnen een vergelijking blokkeren. Bij ontbrekende meetgegevens blijft het gewone laadadvies zelfstandig werken.

## Hoe slim laden we?

Open **Auto → Terugblik** en kies zo nodig **Recente vertrekken**. De kaart vergelijkt de afgelopen 28 dagen. De periodekeuze onder de kaart filtert de lijst met ritten. De kaart en export houden altijd dezelfde periode van 28 dagen aan.

- Tik op **Vergelijkbare vertrekken** om te zien bij hoeveel ritten de laatste accustand het doel bevestigt. De meting moet in de laatste 15 minuten voor vertrek vallen, tot en met het vertrekmoment.
- Tik op **Profielmetingen** om te zien hoeveel laadbeurten bruikbaar zijn voor het inschatten van laadvermogen en rendement. Bij 5 profielmetingen en 10 vergelijkbare vertrekken kun je de proef beoordelen. Tibber blijft het laden regelen.
- **Vergelijk de kosten** toont de geschatte netkosten voor huis en auto bij hetzelfde laadvolume. Zonder vergelijkbare vertrekken zie je hoe je de metingen controleert.

### Eén ZIP om zelf na te rekenen

Gebruik op het thuisnetwerk een account met bedieningsrechten. Kies **Exporteer → Download ZIP** op het web of tik op het deelicoon op de kaart en kies **Bewaar ZIP** op iOS. Kies zelf waar je het bestand bewaart. De export loopt via de lokale EMS-server. Laadtijden en verbruik kunnen je dagritme verraden.

Open `vertrekken.csv` in Excel of Numbers met een puntkomma als scheidingsteken en een decimale komma. Filter op `comparable = 1` en tel `difference_eur` op. Een positief totaal betekent dat het proefplan volgens de simulatie goedkoper was. Kijk voor uitgesloten vertrekken naar `reason` en `departure_status`. Lege bedragen blijven buiten de som.

In `laadsessies.csv` staan ook afgeronde sessies waarvoor geen proefplan bestond. In `kwartieren.csv` vind je de beschikbare details per vertrek. Als `quarter_count` nul is, ontbreken deze details. EMS vult ze achteraf niet in. De tijden in de bestanden staan in UTC.

Met `validatie.json` kun je de opgeslagen laadvensters, aannames, metingen en uitkomsten controleren. Voor een volledige herhaling van de oorspronkelijke optimalisatie ontbreken onder meer de toenmalige prognoses. In `LEESMIJ.txt` staat hoe je de kolommen en uitsluitingen leest.

# Fase 60.1–60.3 · Energie verdelen in een simulatie

Deze proef rekent met fictieve of vooraf gecontroleerde gegevens. Tibber houdt de laadregie. De simulatie kan geen apparaat aanroepen, planning opslaan of toestemming voor bediening verlenen.

## Probeer vijf situaties

Voer deze opdrachten uit in de Python-omgeving van EMS. Open het gegenereerde bestand in een browser. Het beeld, de demoresultaten en de bediening zitten in het bestand zelf.

```sh
python -m scripts.energy_demo > /tmp/ems-energieproef.html
python -m ems.shadow_sim --budget-example | python -m ems.shadow_sim --budget
```

De eerste opdracht maakt een interactief voorbeeld met vier kwartieren. De tweede geeft de cijfers van een apart invoervoorbeeld. De voertuigvraag in de demo is 2 kWh vóór 12.30 uur.

| Probeer | Wat je kunt controleren |
|---|---|
| Volle zon | Het huis gebruikt eerst 1 kW. In het eerste kwartier kunnen de auto en de thuisaccu elk 4 kW uit de resterende 8 kW halen. |
| Geen zon | Met 5,5 kW ruimte op de fase past er naast het huis één lader. De auto heeft het vroegste doel. Kijk om 12.30 uur opnieuw. |
| Dure piek | De waarde van de voorraad voor het latere huisverbruik weegt zwaarder dan direct ontladen voor de auto. |
| Ruime reserve | Het latere huisverbruik is al gedekt. De proef kan een deel van het netverbruik van de auto uit de beginvoorraad halen. Controleer het eindniveau en het voordeel na slijtage en verliezen. |
| Meting ontbreekt | De simulatie doet geen belofte over de verdeling en laat bedragen weg. |

## Rekenregels

- Geef aaneengesloten kwartieren met tijdzone, gemeten aansluitstatus, bevestigde laadstanden, effectieve grenzen per fase in watt en doelen in Wh met deadlines op. Gebruik in de fasegrenzen de toepasselijke net- en groepsbeperkingen. Een ingestelde hoofdzekering alleen is onvoldoende. Tarieven en voorraadwaarde zijn micro-euro per kWh, rendementen promille.
- De bestaande gezamenlijke planner zoekt haalbare kwartieren voor beide doelen. Het huis gebruikt zon eerst. Een importplafond kan een verbruiker voorrang op het overschot geven. Anders wordt het overschot na het huis eerst aan de geplande thuisaccu toegerekend. Dezelfde kWh kan maar één bestemming hebben.
- De waarde van direct gebruik is de vermeden inkoop minus gemiste teruglevering. Opslag kost ingekochte stroom plus gemiste teruglevering, gedeeld door de toename van de voorraad voor de prijs per opgeslagen kWh. Deze verklaringen tel je niet nogmaals bij de netrekening. Negatieve tarieven behouden hun teken.
- Vergelijk daarna hetzelfde laadschema met en zonder één expliciet bevestigd ontlaadvermogen per kandidaatkwartier. Alleen beginvoorraad boven doel, reserve en avondbuffer komt in aanmerking, na aftrek van alle al toegezegde ontlading. Toekomstig bijladen geeft geen extra ruimte. Bij ‘Iedere nacht vol’ geeft de aanroeper het bijbehorende doel en tijdstip mee en blokkeert de proef extra ontladen.
- Waardeer de lagere eindvoorraad tegen het maximum van de opgegeven voorraadwaarde en de later vermeden inkoop voor het huis na rendement en slijtage. Trek deze waarde én de slijtage van de overdracht af van de vermeden netkosten. Gebruik alleen strikt positieve uitkomsten en kies bij schaarste het grootste voordeel eerst. Dit is een conservatieve vergelijking bij gelijk laadschema. Het algoritme optimaliseert het schema na overdracht niet opnieuw.
- Vergelijk `reference_net_eur` en `net_eur` voor de variabele netrekening. Gebruik `transfer_advantage_eur` voor het verschil na correctie voor voorraad en slijtage. ERE, Joulo en vaste kosten vallen buiten deze vergelijking.

## Wat de bewoner ziet

Mijn dag → Energieplan → Waarom? toont op web en iOS voor een volledig geprijsd laadmoment het geplande volume uit zon en net, de netkosten en de waarde van de gemiste teruglevering. De berekening weegt de werkelijke duur van elk deelkwartier en het eigen tarief. De bestaande thuisaccuplanning blijft daarbij vaststaan.

De volledige verdeling en de overdracht van thuisaccu naar auto zijn alleen in de aparte simulatie beschikbaar. Voor een praktijkberekening zijn onder meer gecontroleerde faseprognoses, vermogensprofielen en de gereserveerde ontlading nodig. [Stappen 60.4–60.7](roadmap-50-59.md#fase-60) behandelen vooruitkijken, herzieningen, praktijkbewijs en de aparte toestemmingsbeslissing.

## Tot je vertrek

[Open het interactieve ontwerp](design/ems-tot-vertrek.html) of lees de [ontwerpbeoordeling](design/review-60.md). De vier situaties in het ontwerp zijn fictief. Het echte energieplan gebruikt de bestaande dag- en tijdkeuze. De proef gaat over één auto aan één laadpaal. Tibber houdt de laadregie. Fase 60.7 blijft een afzonderlijke beslissing.

### Vooruitkijken

Mijn dag → Energieplan toont per lokale laaddag de energie uit eigen zon en net en een bedrag inclusief gemiste terugleverwaarde. Onder Waarom? staat hoe laat het proefplan bij minder zon uiterlijk kan beginnen. Dit is een haalbaarheidsgrens in de simulatie. De werkelijk gekozen laadtijden van Tibber zijn onbekend. Een eerdere vertrektijd verkennen wijzigt het echte schema niet.

De rekenhorizon is maximaal zeven dagen. Alleen bij voldoende dekking van prijzen, huisplan, zon en installatiegegevens verschijnen de nieuwe bedragen. Dat kan in de praktijk een kortere periode zijn. Beschikbare P10-waarden geven de lage zonverwachting, anders gebruiken we 60%. De uurtaak vergelijkt per lokaal dagdeel eerdere verwachtingen met betrouwbare metingen uit de afgelopen 43 dagen. De database bewaart de eerste verwachting per kwartier. Na minstens vijf bruikbare dagen kan het scenario voor minder zon verder omlaag. We kiezen de laagste van beide schattingen. Een hoger gebruiksprofiel van het huis kan de beschikbare ruimte verder beperken.

Het laadprofiel van de auto gebruikt de bestaande meetdrempels. Het getoonde rendement van de thuisaccu is een aparte indicatie uit maximaal 14 dagen met voldoende dekking. Dat cijfer verandert de batterijregeling niet.

### Bijsturen en terugkijken

Het vóór het laden vastgelegde economische proefplan blijft ongewijzigd. De tweede berekening gebruikt hetzelfde economische criterium, de oorspronkelijke hoeveelheid energie en hetzelfde rendement van de auto. Bij een nieuwe prognose kan ze eenmaal per kwartier wijzigen vanaf het volgende kwartier. Het gemeten laadverloop van de auto levert geen fictieve voortgang op. De software bewaart de herzieningen bij het lokale controlepunt.

Bij beperkingen in het lopende kwartier, gewijzigde doelen, meetgaten of onvoldoende laadruimte kan de tweede beoordeling vervallen. Het oorspronkelijke resultaat blijft beschikbaar. Auto → Terugblik → Hoe slim laden we? vergelijkt de drie bedragen alleen over dezelfde geschikte vertrekken. Uitgevallen bijstellingen staan apart. Een oude rit zonder tweede plan krijgt geen achteraf verzonnen vergelijking.

De ZIP bevat de uitkomsten in `vertrekken.csv` en bewaarde vensters en wijzigingen in `validatie.json`. Een bedrag is de variabele netrekening voor het huis inclusief de auto gedurende het meetvenster, met afname en teruglevering bij hetzelfde laadvolume. Het overige gemeten huisverbruik en de thuisaccu blijven gelijk, dus ook de eindvoorraad. De laatste thuisaccustand is een meting. ERE en Joulo vallen buiten de bedragen.

De praktijkvergelijking houdt het aantal fasen vast. De aparte simulatie met gecontroleerde vermogensprofielen kan één en drie fasen vergelijken en telt onderbrekingen en fasewissels. Er worden geen commando’s naar de laadpaal gestuurd.

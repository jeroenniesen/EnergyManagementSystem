# Fase 27 · Samen laden

De [gezamenlijke planner](../ems/planner/joint.py) is een losse rekenmodule voor simulaties. Hij maakt geen opdrachten voor de laadpaal of thuisbatterij. De actieve EMS-regeling en het bestaande autoadvies veranderen niet. In fase 28 kunnen we de uitkomsten op dezelfde meetreeks vergelijken met de bestaande planning.

## Wat gebeurt er zonder auto of laadpaal?

| Situatie | Uitkomst |
| --- | --- |
| Geen auto, geen doel of autodoel al gehaald | De thuisplanning blijft gelden. Er wordt geen laadruimte voor de auto gereserveerd. |
| Auto zonder gekoppelde laadpaal | De bestaande thuisplanning en het afzonderlijke autoadvies blijven beschikbaar. |
| Geen toestemming, auto losgekoppeld, storing, oude meting of onbevestigd profiel | Geen gezamenlijke planning. De echte huisbelasting blijft afkomstig van de bestaande meters. |
| Auto met bevestigde mogelijkheden, toestemming en actuele gegevens | De proef berekent beide doelen samen. De uitkomst heeft geen invloed op de live regeling. |

Een stekker of een gemeten vermogen geldt nooit als toestemming. Een ontbrekende meting betekent evenmin dat de auto geen stroom gebruikt.

## Probeer de nachtdoelen

Gebruik Python 3.12 vanuit de projectmap. De proef gebruikt alleen de standaardbibliotheek.

```sh
python3 -m ems.joint_sim
python3 -m ems.joint_sim --kw 2
python3 -m ems.joint_sim --kw 2 --voorrang thuis
python3 -m ems.joint_sim --kw 2 --voorrang auto
python3 -m ems.joint_sim --zonder auto
python3 -m ems.joint_sim --zonder laadpaal
```

De auto vraagt 18 kWh vóór 07.00 uur en de thuisbatterij 4 kWh vóór 04.30 uur. Van 02.00 tot 04.00 uur is 9 kW beschikbaar voor € 0,15 per kWh. De laatste laadruimte is er tussen 04.00 en 05.00 uur voor € 0,25 per kWh. De proef gebruikt één fictief vermogenskanaal zonder verliezen. Deze waarden zijn geen installatieadvies.

- Bij 6 kW in het laatste uur passen beide doelen. Het laden kost € 3,70. De laatst mogelijke start valt op het kwartier van 02.00 uur.
- Bij 2 kW ontbreekt 2 kWh. Met voorrang voor thuis krijgt de auto 16 kWh. Met voorrang voor de auto krijgt de thuisbatterij 2 kWh. De keus geldt alleen voor het afgedrukte voorbeeld.

## Een ander merk toevoegen

1. Implementeer [ChargerReader](../ems/sources/charger.py). Vertaal apparaatstatus en tellers naar één `Reading` in W, mA en Wh. Gebruik `None` wanneer een veld ontbreekt. Houd lokale protocollen, verificatie en toegangssleutels in de adapter. Een lezer die verbindingen bezit geeft ze vrij met `close()`.
2. Registreer een vaste sleutel, publieksnaam en fabrieksfunctie in [ADAPTERS](../ems/chargers.py). Houd de constructor vrij van netwerkverkeer. Voeg geen dynamische modulepaden toe. Elke driver heeft eigen tellerhistorie. Schakel naar een andere driver met `EMS_CHARGER_DRIVER` en herstart EMS. Er is één actieve laadpaal per installatie.
3. Bevestig met fixtures wat er gebeurt met de cumulatieve teller en sessieteller bij pauzeren, uitval en heraansluiten. De [monitor](../ems/charger_monitor.py) ondersteunt cumulatieve Wh-tellers en een afzonderlijke sessieteller. Normaliseer een afwijkende levenscyclus in de adapter. Zonder beide tellers blijven sessies onbevestigd.
4. Test uitval tijdens een sessie, de vergelijkingen met HomeWizard en de kaart op web en iOS. Gebruik de [testadapter](../ems/tests/test_charger_adapters.py) als voorbeeld. De planner kent geen merknamen.

Momenteel is alleen Peblar geïmplementeerd voor werkelijk gebruik. Bestaande installaties met de Peblar-variabelen gebruiken automatisch `peblar`. De expliciete keuze `off` schakelt de koppeling uit. Bij een onbekende driver start geen lezer. Deze keuze levert geen schrijfrechten op.

## Invoer voor de rekenmodule

- `Demand` gebruikt actuele opgeslagen Wh en het minimum op de deadline. Geef per apparaat alleen bevestigde stabiele vermogensstanden in W per fase, in dezelfde fasevolgorde als de hoofdmeter. De uitstand is altijd een mogelijkheid. Gebruik één vaste faseverdeling per apparaat. Handmatige blokkades krijgen een nulgrens voor de betreffende kwartieren.
- `Connection.from_meter` beperkt de autostanden verder op basis van gemeten stroomlimiet, geverifieerde actieve fasen en een conservatieve spanningswaarde. Het profiel van de installatie en de auto moet onafhankelijk bevestigd zijn. Een meting vervalt na 90 seconden. De actuele grens wordt conservatief aangehouden tot een nieuwe berekening.
- `Interval` bevat per fase het huisverbruik zonder auto en batterij, zon en absolute grenzen voor netafname en teruglevering. Lever opeenvolgende hele kwartieren vanaf de eerstvolgende kwartiergrens aan. Reken in UTC en toon in lokale tijd. Lokale beveiliging en snelle lastverdeling blijven onafhankelijk.
- Een vooraf vastgelegde ontlading mag alleen het huis voeden. Tijdens die kwartieren kan de auto niet laden. De planner beschermt de thuisreserve en houdt rekening met verlies en de energie die later voor het huis nodig is. Ontlading na de thuisdeadline valt buiten deze simulatie.
- Geef tarieven en slijtage op in hele micro-euro per kWh, rendement in promille. Alleen het extra verbruik ten opzichte van dezelfde woning zonder flexibel laden telt mee. Zon telt één keer tegen de gemiste opbrengst. Alleen het restant vraagt extra import. Zonder inkoopprijs is alleen overschot bruikbaar. De planner verhoogt geen prijsgrenzen bij een tekort.
- Herbereken bij gewijzigde meetstanden, resterende schakelpauze, deadlines, beschikbare fasen of tarieven. Begin met de nieuwste gemeten opgeslagen energie. Tel oude geplande energie nooit op bij een actuele meting.

## Grenzen van de uitkomst

De planner zoekt per kwartier alle toegestane combinaties van laadstanden af en bewaart de goedkoopste route per combinatie van opgeslagen energie en resterende schakelpauzes. De laatst haalbare gezamenlijke start wordt apart bijgehouden. Het goedkoopste schema kan eerder beginnen. Alleen volledige kwartieren tellen mee. Een minimumdoel kan daardoor iets worden overschreden, nooit de opgegeven accucapaciteit.

`feasible` betekent haalbaar binnen de aangeleverde standen en voorspelling. `conflict` geeft twee opties met de resterende tekorten en kiest er geen. `incomplete` betekent dat het venster te vroeg eindigt om een tekort vast te stellen. `unavailable` geeft geen schema bij een ongeldige fysieke combinatie of overschrijding van de rekengrens. De bovengrenzen zijn 192 kwartieren, 16 standen per apparaat, 25.000 gelijktijdige toestanden en 3 miljoen overgangen. Ongeldige invoer wordt afgewezen. `independent` laat de bestaande planning ongemoeid.

De proef plant alleen het laden en respecteert vaste ontlading. Het kiezen van nieuwe ontlaadmomenten blijft bij de bestaande thuisplanner. Een haalbare proef is geen bevestiging van een echte laadsessie.

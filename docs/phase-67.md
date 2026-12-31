# Fase 67 · Betrouwbaar leren

De auto blijft onder de opgegeven laadregelaar. EMS leest meetgegevens en schrijft
alleen lokale proefgegevens. Deze fase wijzigt geen batterijsturing, Peblar,
load balancing, automatische voertuigbron of instellingen.

## Mijn dag → Energieplan

Bij **Elke nacht vol** gebruiken beide simulaties hetzelfde geprojecteerde
thuisaccuplan tot de eerstvolgende lokale 07.00 uur. Daardoor blijven de
toegewezen laadblokken en de energie die ervoor nodig is in beide varianten
gereserveerd. De autoplannen kunnen binnen de resterende ruimte verschillen.
Na die ochtend kan ook het thuisaccugedrag verschillen. Ontbrekende
nachtprijzen of een onbeschikbaar nachtplan leveren geen kostenvergelijking.
Een tijdelijk vast laaddoel heeft voorrang.

De terugblik vergelijkt metingen van de afgelopen 14 dagen met de **huidige**
minimumreserve, ook als die instelling eerder anders was. De samenvatting
wordt elk uur vernieuwd. Meerdere lage metingen kunnen bij dezelfde daling
horen. Een onderbreking langer dan tien minuten begint een nieuw segment.
Positief gemeten accuvermogen betekent ontladen. Bij een meting om de vijf
minuten blijven korte pieken, de exacte overgang en de oorzaak onbekend.

## Auto → Terugblik → Hoe slim laden we?

Controleer bij Mijn huis de fysieke fasen van de laadpaal en de stroom van
de laadgroep. EMS leidt de bedrading van de laadpaal niet af uit de
hoofdzekering. De installatiecheck gebruikt de actieve huisindeling.

Bij de volgende normale aansluiting moet EMS de auto eerst aangesloten en
nog niet ladend zien. Voor de vergelijking zijn actuele automatische SoC,
een vertrek met doel, de laadpaalteller, de autometer en de prognoses nodig.
Het oorspronkelijke proefplan blijft bruikbaar als het nieuwe plan geen
gelijk laadvolume kan halen. Het kaartje vermeldt dan dat er één plan is.
Een al begonnen sessie krijgt nooit achteraf een nieuw plan.

De teller voor beide plannen bevat alleen vergelijkbare vertrekken.
Voor een eerste beoordeling zijn vijf profielmetingen en tien vergelijkbare
vertrekken met beide plannen nodig. Deze aantallen geven geen toestemming
om de laadregie over te nemen. Het schema van Tibber is onbekend.

Bij een laadpaalmeting ruimt EMS gemiste starts ouder dan 28 dagen op.
Maximaal 256 meldingen blijven lokaal bewaard in runtime_state. De kaart toont de laatste 28 dagen van
deze installatie, ook over een herstart heen. Dit is een afzonderlijk
logboek, geen lijst met ritten. Ook bij één plan kan het vertrek nog meetellen voor de oude vergelijking.
Een hervatting na een pauze levert geen
nieuwe kans op. De eerste waarneming tijdens het laden kan een aansluiting
van voor de herstart betreffen. Oude gemiste starts worden niet ingevuld.

## Mac mini · alleen lokaal

Gebruik als bevoegde beheerder in de actieve installatie de eigen Python-omgeving.

```sh
.venv/bin/python -m ems.learning_audit ems/data/ems.sqlite
```

De opdracht gebruikt SQLite in alleen-lezenmodus en geeft alleen totalen,
statuscodes, percentages en ja/nee-velden. Er is geen aanmelding, token,
nieuwe meting, herstart of ZIP nodig. Deel uitsluitend deze samenvatting.

- **stored_checkpoint** geeft aan welk plan in de database staat. Het zegt
  niets over de versheid van de actuele SoC of herstel na de laatste herstart.
- **stored_departures** telt ook eerdere en uitgesloten vertrekken in het
  archief. De actuele vergelijking in de app filtert op periode en installatie.
- **missed_28d** telt waargenomen starts per oorzaak. Een leeg resultaat
  bewijst geen volledige dekking.
- **reserve_14d** vermeldt lage metingen, onderbroken reeksen,
  ontlading tijdens die metingen en hoe vaak bij de voorafgaande meting
  ontlading zichtbaar was. Controleer bij herhaling ook de tijdsdekking.

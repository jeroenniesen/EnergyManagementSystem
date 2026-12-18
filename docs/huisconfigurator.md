# Mijn huis · ontwerpvoorstel vóór fase 28

## Doel

Een bewoner kan laten zien wat een meter omvat, waar een apparaat zit en wie het regelt. EMS laat vóór opslaan zien wat het daardoor anders begrijpt. Begin met een controle van de metingen. De bestaande planning blijft werken zolang de indeling onvolledig is.

## Wat ziet de bewoner?

Open **Instellingen → Mijn huis**. EMS vult bestaande apparaten alvast in. Bij iedere meter kan de bewoner twee verschillende vragen beantwoorden. *Waar hangt deze meter?* is een herkenbare naam zoals Garage. *Wat meet hij mee?* bepaalt de berekening. Apparaten in dezelfde ruimte hoeven niet achter dezelfde meter te zitten.

| Stap | Vraag op het scherm | Keuzes en effect |
| --- | --- | --- |
| 1. Aansluiting | Waar komt de stroom binnen? | Kies de hoofdmeter, aantal fasen en bekende grenzen per fase. Bij ‘Weet ik niet’ blijft een onzekere grens open. |
| 2. Meters | Wat meet deze meter mee? | Kies ‘Hele woning’, ‘Deel van de woning’ of ‘Eén apparaat’. Kies eventueel de bovenliggende meter. Een tweede meting van dezelfde stroom is een controlemeting. |
| 3. Apparaten | Waar is dit apparaat aangesloten? | Voeg zonnepanelen, thuisbatterijen, laadpalen en andere verbruikers toe. Koppel ze aan een groep en eventueel een eigen meter. Benoem de actieve fasen als die bekend zijn. |
| 4. Verwarming | Hoe verwarm je je huis en tapwater? | Onder meer cv, hybride of elektrische warmtepomp, stadswarmte en elektrische boiler. Meerdere bronnen zijn mogelijk. Vraag naar een aparte meting en tijden waarop comfort belangrijk is. |
| 5. Laden | Wie past het laadvermogen aan? | Per laadpaal aangeven of het hele huis, een groep laadpalen of een externe partij de grens bepaalt. Leg de meetbron en het bewaakte deel van de installatie vast. Meerdere grenzen kunnen tegelijkertijd gelden. |
| 6. Controle | Klopt dit met je huis? | Laat dezelfde periode in de meters zien, wijs mogelijke dubbeltellingen aan en leg uit welke gegevens EMS kan gebruiken. Bied ‘Later aanvullen’, ‘Voorbeeld bekijken’ en ‘Opslaan’ aan. |

Op het web en een brede Duo staat links de indeling en rechts het geselecteerde apparaat met de actuele meting en uitleg. Op de iPhone en een smalle Duo opent dezelfde rij een detailpagina met ‘Gemeten via’ en ‘Meet ook’. Een keuzelijst maakt verplaatsen mogelijk zonder slepen. Draaiing behoudt selectie en concept. Technische velden staan onder ‘Details’.

## Voorbeeld met een tussenmeter

Om 18.00 uur is er in dit voorbeeld geen zonnestroom of batterijverkeer. Elke rij gebruikt hetzelfde meetmoment.

| Meting | Omvat | Vermogen | Wat EMS telt |
| --- | --- | ---: | --- |
| P1 | Hele woning | 7,0 kW | Totaal van de woning |
| Garage | Deel van P1 | 4,0 kW | Hiervan is 0,4 kW overig garageverbruik |
| Meter laadpaal | Deel van Garage | 3,6 kW | Auto, één keer |
| Peblar | Dezelfde auto | 3,6 kW | Controle van de laadmeting |
| Warmtepomp | Ander deel van P1 | 2,0 kW | Verwarming |
| Overige woning | Berekend | 1,0 kW | Rest buiten garage en warmtepomp |

De bewoner leest **‘Van de 7,0 kW gaat 3,6 kW naar je auto. Je huis gebruikt daarnaast 3,4 kW, waarvan 2,0 kW voor verwarming.’** Na uitsplitsing van de warmtepomp blijft dus 1,4 kW over voor alle andere verbruikers. Als de laadpaal minder mag gebruiken, toont EMS welke meting deze beperking verklaart wanneer dat bekend is.

## Wat verandert er aan het plan?

- De huidige [huisberekening](../ems/load_model.py) reconstrueert de vraag uit net, zon en batterij en haalt het laden van de auto uit het leerprofiel. Behoud dit pad voor bestaande installaties. Gebruik eerst een parallelle vergelijking op exact dezelfde meetreeks.
- Maak onderscheid tussen een fysieke aansluiting, een meetpunt en een regelaar. Een vertakking heeft één bovenliggende aansluiting. Verschillende meetbronnen kunnen dezelfde tak observeren. Bewaar per bron de richting, eenheid, geldigheidsperiode, fasevolgorde en meetkwaliteit. Laat de bewoner één primaire bron kiezen per energiestroom.
- Reken per tijdvak met gelijktijdige, getekende waarden. Trek alleen direct onderliggende, onderling gescheiden takken af. Bij een ontbrekende tussenmeting blijft het niet-toegewezen deel onbekend. Behandel export, opwek en batterijverkeer met hun eigen richting. Toon afwijkingen tussen controlemetingen apart.
- Een verwarmingsprofiel kan met buitentemperatuur en historische metingen helpen om verbruik op koude uren te voorspellen. Splits verwarming pas uit het huisprofiel als daarvoor betrouwbare gegevens zijn. Anders blijft ze deel van het huisverbruik. Een opgegeven type verwarming verleent geen toestemming voor bediening.
- Controleer bij gelijktijdig laden alle bovenliggende grenzen per fase, ook die van een garage met een eigen beperking. Deel dezelfde vrije ruimte slechts eenmaal toe. Een laadpaal die de hele woning bewaakt, kan een andere grens zien dan een laadpaal die alleen de garage bewaakt. Laat de snelle regeling bij de laadpaal.
- Neem de fase 27-instelling `house.charger_load_balancing` over als aanwijzing voor één laadpaal. Laat bij meerdere laadpalen de koppeling per apparaat bevestigen. Leid geen veiligheidsgrenzen of stuurrechten af uit deze instelling.

## Eerste oplevering

1. **Indeling en controle op web en iOS.** Maak een concept op basis van bestaande apparaten. Laat eerst de getelde stromen en het verschil met de huidige berekening zien. Een cyclus, dubbele primaire bron of verweesde tak verhindert activering. Bewaar een vorige geldige versie, met ingangsdatum, zodat een verhuizing van een meter de historie intact laat.
2. **Proefdraaien in fase 28.** Vergelijk per huis de meetbalans, prognosefout per kwartier, laadtekorten en afwijkingen van opgegeven grenzen. Test een woning zonder auto, geneste meters, een uitgevallen tussenmeter, een gedeelde laadgroep, zon met teruglevering, een warmtepomp en een gewijzigde fasevolgorde.
3. **Pas na validatie gebruiken in de planning.** Gebruik uitsluitend bevestigde gegevens. Laat bij onvoldoende informatie de bestaande planning en lokale beveiligingen zelfstandig werken. Vraag apart toestemming voor elke vorm van bediening.

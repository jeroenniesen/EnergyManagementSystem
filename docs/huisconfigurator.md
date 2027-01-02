# Mijn huis

## Apparaat toevoegen

Open thuis als beheerder **Instellingen → Mijn huis → Apparaat toevoegen**. Elk apparaat volgt dezelfde stappen:

1. **Vinden** — EMS zoekt zelf op je thuisnetwerk. Kies het apparaat dat je herkent. Staat het er niet bij, kies dan **Mijn apparaat staat er niet bij** en daarna het soort apparaat. Je krijgt hooguit drie dingen om te controleren. Onder **Geavanceerd** kun je een IP-adres invullen.
2. **Toegang geven** — Alleen als het apparaat erom vraagt: de knop van een HomeWizard-stekker, het wachtwoord van een Shelly of de toegangscode (REST API-token) van de Peblar.
3. **Controleren** — EMS toont een actuele meting. Klopt die, kies dan **Toevoegen**.

- **Laadpaal** — EMS ondersteunt één Peblar Business. Bevestig alleen dat een bestaande energiemeter dezelfde laadpaal meet als dat zo is. Die meting dient dan als controle. Load balancing stel je in bij **Indeling en apparaten**. [Bekijk de stappen voor Tibber en Joulo](fase-39-joulo.md).
- **Energiemeter** — Kies of de HomeWizard kWh-meter je zonnepanelen, de laadpaal of iets anders meet. Bij iets anders komt de meter direct in je indeling als de metingen passen. Tellen de meters op tot meer dan je hele huis, dan vraagt EMS welke andere meter dit apparaat ook meet. Had je al een onbevestigd concept, dan blijft de nieuwe meter daarin staan tot je de indeling zelf bevestigt.
- **Thuisaccu** — Alle torens van je Indevolt vormen samen één apparaat.

Na een slimme meter, thuisaccu, zonnemeter of laadpaalmeter moet EMS één keer opnieuw starten. Dat kan nadat je alles hebt toegevoegd.

Met **Onderdeel tekenen zonder koppeling** bij **Indeling en apparaten** zet je bijvoorbeeld een warmtepomp of een ander merk in je indeling.

### Een extra accutoren

Zet de nieuwe toren aan en kies opnieuw **Apparaat toevoegen**. Ziet EMS precies één hoofdtoren, dan horen de extra torens op je netwerk daarbij. Controleer zelf of het getoonde aantal torens klopt. EMS controleert de rollen opnieuw vóór het opslaan. Bij meer dan één hoofdtoren voegt EMS niets samen. Vul dan onder **Geavanceerd** de adressen in, met de hoofdtoren eerst.

Open daarna **Mijn huis → Indeling en apparaten → Onderdeel tekenen zonder koppeling → Thuisaccu**. Bij een zelfstandige toren of een volledige lijst met één hoofdtoren en bereikbare extra torens toont EMS de som van de opgegeven nominale capaciteiten. Controleer of alle torens in de lijst staan en of de volledige capaciteit bruikbaar is. Alleen dan kun je deze waarde invullen bij de thuisaccu. Controleer het voorstel en sla het apart op. De vermogensgrenzen en de reserve van EMS blijven behouden.

Een koppeling met Peblar start het uitlezen na bevestiging. Een gewijzigde huisindeling is eerst een concept. Kies **Controleer indeling** en daarna **Indeling bevestigen**. Een concept verwerpen draait een apparaatkoppeling of een opgeslagen wijziging in Setup niet terug.

## Beschikbaar in Instellingen

Open **Mijn huis** op het lokale netwerk. Geef de meters namen en kies per apparaat achter welke meter het zit. Kies **Concept bewaren** om op het andere apparaat verder te gaan. Tijdens bewerken blijft de bevestigde versie bewaard. **Controleer indeling** ververst de metingen. **Indeling bevestigen** controleert opnieuw en bewaart de vorige versie met ingangsdatum.

De configurator gebruikt bestaande meetbronnen en gekoppelde apparaten met een vermogensmeting. Een naam toevoegen maakt geen nieuwe hardwareverbinding. Een meting mag minder dan 90 seconden oud zijn. Voor externe metingen geldt bovendien maximaal 30 seconden verschil met de meetronde. Een onderliggende som die meer dan 50 W boven het gemeten totaal ligt, vraagt om controle. Ook een sluitende momentopname bewijst de bedrading niet.

De illustraties hieronder tonen het ontwerp. Fasegrenzen zijn handmatig vastgelegde gegevens. Het laadvoorbeeld gebruikt fictieve waarden. De huidige regeling, het leerprofiel en de apparaatinstellingen blijven onafhankelijk van de indeling. Bij één laadpaal geeft de bestaande optie bij Energiemeters aan of die de hele woning bewaakt. Een deelgroep telt daarvoor niet mee.

## Doel

Een bewoner kan laten zien wat een meter omvat, waar een apparaat zit en wie het regelt. EMS laat vóór opslaan zien wat het daardoor anders begrijpt. Begin met een controle van de metingen. De bestaande planning blijft werken zolang de indeling onvolledig is.

## Schermontwerp voor fase 27.5

Onderstaande schermen komen uit een interactief prototype met een fictieve woning. De indeling bestaat alleen in het voorbeeld. Bewaren verandert de actieve EMS-installatie niet.

![Mijn huis op het web met de laadpaal onder de garagemeter en de belasting per fase](design/mijn-huis/01-overzicht.png)

### Van eerste bezoek tot wijziging

1. **Open Mijn huis.** Toon bekende meters en apparaten. Bied een nieuwe bewoner zonder metingen eerst ‘Hoofdmeter toevoegen’ en ‘Later aanvullen’ aan. Een bewoner zonder laadpaal hoeft geen autovragen te beantwoorden.
2. **Kies een apparaat.** De lijn naar de bovenliggende meter laat zien welke meting het verbruik al bevat. Bij een eigen apparaatmeter naast een tussenmeter kiest de bewoner de bron voor het verbruik en de bron voor de controle.
3. **Controleer de indeling.** Vergelijk dezelfde tijdvakken. Waarschuw bij een mogelijke dubbeltelling en leg uit voor welke aansluiting bevestiging nodig is. Verplaats een apparaat pas na die bevestiging.
4. **Bewaar het concept.** Wijzigingen kunnen onvolledig zijn. Laat de actieve indeling en het concept in de uiteindelijke app apart zien. Activeer pas na een sluitende controle en een aparte bevestiging van een beheerder.

| iPhone · Indeling | Aansluiting | Controle |
| --- | --- | --- |
| ![De garagemeter met de laadpaal eronder](design/mijn-huis/07-iphone.png) | ![Primaire meter en controlemeting kiezen](design/mijn-huis/08-aansluiting.png) | ![Uitsplitsing van het totale verbruik](design/mijn-huis/10-check.png) |

### Voorbeeld van een herstelactie

Kies **Peblar Business → Aansluiting → Direct achter P1** en daarna **Controleer indeling**. De voorbeeldmetingen komen op 9,6 kW uit, terwijl de P1 7,0 kW meet. Dit is een aanwijzing voor een mogelijke dubbeltelling. Bevestig **Plaats laadpaal onder Garage** om het verschil te verklaren. Bij oude of ongelijktijdige metingen moet de echte app eerst om nieuwe meetgegevens vragen.

| Voor de correctie | Na bevestiging |
| --- | --- |
| ![EMS vraagt of de auto dubbel meetelt](design/mijn-huis/03-controle.png) | ![Het totaal sluit nadat de auto onder de garage staat](design/mijn-huis/04-verdeling.png) |

### Invloed op de laadplanning

**Load balancing → Bekijk een laadvoorbeeld** vergelijkt twee momenten op dezelfde fase. De grens van 4,0 kW is fictief. Het huis vraagt op deze fase 0,4 kW. Start de thuisbatterij met 2,0 kW, dan daalt de beschikbare ruimte voor de auto van 3,6 naar 1,6 kW. De werkelijke afname hangt ook af van de auto en laadpaal. De bewoner geeft aan wat de laadpaal al doet.

![Vergelijking met een stilstaande en een ladende batterij](design/mijn-huis/24-samen.png)

Bij **Alleen garage** ziet de bewoner de waarden van de garagemeter. EMS moet daarnaast de hoofdaansluiting blijven controleren. Bij **Onbekend** is er geen onderbouwde aanname over extra capaciteit. In de eerste versie kan de bewoner dit als concept bewaren.

### Schermstanden en bediening

- **Web en open liggende Duo** tonen de indeling naast het detail. Een andere selectie verandert alleen het detail.
- **iPhone, gesloten Duo en open staande Duo** tonen één niveau tegelijk. Terug brengt de bewoner naar de gekozen rij. Leg ook bij rotatie de selectie, bewerkingen en het geopende tabblad vast.
- **Boekstand** houdt indeling en detail aan weerszijden van de vouw. **Tafelstand** zet de apparaatkeuze boven en de bediening onder de vouw. Controleer de indeling op de echte vouw en met grote tekst vóór implementatie.
- **Bediening zonder slepen** gebruikt een keuzelijst voor de bovenliggende meter. In de app moet VoiceOver het pad, de meetbron en de waarde benoemen. Een waarschuwing bevat naast kleur altijd tekst en een herstelactie.

| Duo · Boekstand | Duo · Tafelstand |
| --- | --- |
| ![Indeling en garagemeter naast elkaar](design/mijn-huis/13-boek.png) | ![Apparaten boven en laadpaalinstellingen onder de vouw](design/mijn-huis/14-tafel.png) |

### Verwarming en nog onbekende apparaten

[Verwarming en warm water](design/mijn-huis/06-verwarming.png) hebben elk een eigen bron. Zonder eigen stroommeter valt het verbruik onder het algemene huisprofiel. Bij [een ontbrekende meting](design/mijn-huis/20-onvolledig.png) blijft het apparaat zichtbaar met de reden waarom het nog niet apart meetelt. Het prototype biedt ruimte voor één extra voorbeeldapparaat. Meerdere laadpalen en willekeurig diepe meetstructuren horen bij de uiteindelijke configurator.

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
2. **[Proefdraaien in fase 28](joint-shadow.md).** Vergelijk per huis de meetbalans, prognosefout per kwartier, laadtekorten en afwijkingen van opgegeven grenzen. Test een woning zonder auto, geneste meters, een uitgevallen tussenmeter, een gedeelde laadgroep, zon met teruglevering, een warmtepomp en een gewijzigde fasevolgorde.
3. **Pas na validatie gebruiken in de planning.** Gebruik uitsluitend bevestigde gegevens. Laat bij onvoldoende informatie de bestaande planning en lokale beveiligingen zelfstandig werken. Vraag apart toestemming voor elke vorm van bediening.

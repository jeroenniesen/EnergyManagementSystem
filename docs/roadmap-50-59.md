# EMS-productroadmap · fase 50 t/m 59

**Vastgesteld op 24 december 2026.** De fasenummers, volgorde en doelen hieronder zijn het uitgangspunt voor productbeslissingen tot en met fase 59. De status geeft de stand bij vaststelling aan. We bundelen verwante fasen in één release.

## Van eerste gebruik naar aantoonbare waarde

| Fase | Status | Wat de bewoner eraan heeft | Hoe we het toetsen |
|---|---|---|---|
| **50 · Eerste week** | Lokaal gebouwd, gebruiksproef voorbereid | Via Wegwijs ziet de bewoner welke metingen binnenkomen, wie wat regelt, wat vandaag aandacht vraagt en hoe de week verliep. | Laat een huisgenoot zelfstandig een ontbrekende bron herstellen en een onvolledige week uitleggen. Herhaal zonder auto. |
| **51 · Financiële transparantie** | Lokaal gebouwd, praktijkproef open | Een bedrag is te volgen van week naar dag, rit en meetperiode. Netkosten, teruglevering, slijtage, simulaties en Joulo-vergoedingen zijn herkenbaar. | Reken een voordelige dag, een verliesdag en een dag met meetgaten na. Controleer dat elke opbrengst één keer meetelt. |
| **52 · Laden in de praktijk** | Lokaal gebouwd, praktijkproef open | De bewoner ziet hoe de vooraf vastgelegde EMS-planning zich verhoudt tot de gemeten laadsessie en of het vertrekdoel tijdig bevestigd was. | Onderzoek zon, begrenzing, eerder vertrek en ontbrekende metingen. Houd onbekende uitkomsten apart. Een gemeten sessie bewijst op zichzelf niet welk schema Tibber gebruikte. |
| **53 · Slim laden met EMS** | Gepland, apart besluit nodig voor aansturing | Een huishouden kan na een geslaagde proef met één auto en één laadpaal gecontroleerd overstappen van Tibber naar EMS en terug. | Toets vooraf de uitkomsten van fase 52, één actieve regelaar, lokale vermogensbegrenzing, de Joulo-koppeling en herstel bij verbindingsverlies. |
| **54 · Verkoopproef** | Gepland | Een kleine groep huishoudens ervaart de waarde van EMS met de eigen installatie en kan aangeven waarvoor ze willen betalen. | Meet zelfstandig gebruik, terugkeer, hulpvragen en prijsbereidheid met toestemming. Werkelijke betaling vraagt een expliciet aanbod en instemming. |

**Fase 51 en 52 lopen parallel.** Tibber blijft voorlopig het laden aansturen. Na fase 52 kan de externe proef van fase 54 al starten met Tibber als regelaar. Een overstap in fase 53 is daarvoor geen voorwaarde.

Zie de [uitwerking van fase 50 t/m 52](phase-50-52.md), het [scoreblad voor de gebruiksproef](phase-50-pilot.csv) en de [installatiecheck voor de Peblar](peblar-commissioning.md).

Vervolg na v0.40.0 · De [laadproef van fase 53](phase-53.md) en de [voorbereiding van de verkoopproef](phase-54-pilot.md) lopen parallel. De simulatie stuurt geen apparaten aan. De beslissing over de laadregelaar blijft apart.

## Gezamenlijke release van fase 53–57

De beoogde bundel bevat de laadvergelijking, de voorbereiding van de verkoopproef en de persoonlijke dagervaring. Tibber blijft de auto aansturen. Praktijkresultaten, betaald gebruik en een overstap naar EMS zijn afzonderlijke beslissingen.

Beoordeel elk zichtbaar ontwerp vanuit [UI/UX en de bewoner](ontwerpreview.md) en herhaal beide beoordelingen na de bouw. Bekijk het [interactieve ontwerp](design/ems-persoonlijk.html) en de [eerste bevindingen](design/review-55-57.md). De [bouwreview](design/review-55-57.md#controle-van-de-gebouwde-versie-voor-v0410) beschrijft de uitwerking in v0.41.0 en de open praktijkproeven.

## Van dagelijks gebruik naar een zelfstandig huishouden

| Fase | Wat we gaan maken | Hoe we het toetsen |
|---|---|---|
| **55 · Persoonlijk energiemanagement** | EMS herkent routines, houdt rekening met comfort, besparing, vakantie en afwijkende werkdagen en legt uit waarom een advies past. | Laat een bewoner een onjuiste aanname corrigeren. Controleer wat daarna met het advies gebeurt. |
| **56 · Beleving en afwerking** | Het huis reageert subtiel op tijd, weer en energiestromen. Ochtendbriefing, avondcontrole, animaties en haptiek helpen belangrijke veranderingen herkennen. | Controleer rust en leesbaarheid bij veel meetupdates, grotere tekst en verminderde beweging. Toon positieve resultaten alleen als de gegevens ze ondersteunen. |
| **57 · Proactieve assistent** | De assistent verklaart afwijkend verbruik, laadkeuzes en tegenvallende besparingen. Een bewoner kan een eerder vertrek verkennen. | Volg elk antwoord terug naar metingen en berekeningen. Test ook ontbrekende gegevens en controleer dat een verkenning geen opdracht uitvoert. |
| **58 · Apple-ecosysteem** | Widgets voor begin- en toegangsscherm, Live Activities, Dynamic Island op geschikte toestellen, Siri, App Intents, Apple Watch en interactieve meldingen. | Open vanuit elk ondersteund oppervlak de juiste rit of het juiste doel. Controleer actualiteit, toegangsrechten en privacy op een vergrendeld toestel. |
| **59 · Installatie zonder technische kennis** | De bewoner controleert vooraf de compatibiliteit, ontdekt ondersteunde apparaten en bevestigt uitgelezen instellingen in Mijn huis. Merkspecifieke adapters, zelfdiagnose en begeleid herstel ondersteunen de installatie. | Laat een nieuwe gebruiker een ondersteunde installatie afronden, een onderbroken koppeling hervatten en een ontbrekend apparaat handmatig toevoegen. Test ook een huis zonder laadpaal. |

### Fase 56 · Mijn huis en mijn auto herkennen

Neem personalisatie mee in het gezamenlijke ontwerp voor fase 55–57. De illustratie blijft optioneel.

- **Huis** · Kies uit appartement, rijtjeshuis, rijtjeshuis (hoek), vrijstaand (klein), vrijstaand (middel) en vrijstaand (groot). Kies de kleur van het huis afzonderlijk.
- **Auto** · Kies klein, middel, groot of extra groot en een eigen autokleur. Gebruik dezelfde auto op de oprit en op de autopagina.
- **Ontwerprichting** · Verken een eigen, eventueel abstractere illustratiestijl met de personalisatie in Tibber als referentie. Toon het resultaat direct in een voorbeeld en bied de huidige illustratie als standaard aan.
- **Acceptatie** · De keuze geldt voor web, iOS en alle Duo-standen. Controleer dag en nacht, contrast, animaties en aansluitpunten van de energiestromen. Houd de visuele keuze los van de technische huisconfiguratie, het voertuigmodel, de capaciteit en de laadplanning. Een huishouden zonder auto houdt een passend beeld.

### Fase 58 · EMS onderweg

[Probeer de Apple-weergaven](design/ems-apple.html) en lees de [bouwvolgorde, UI/UX-review en taakdoorloop](design/review-58.md). De eerste stap is de juiste rit of het juiste thuisaccudoel openen met een controle op meettijd en toegang. De voorbeelden gebruiken testgegevens. Tibber blijft het laden regelen.

### Fase 58.7 en 59 · Een herkenbaar huis

[Probeer het interactieve ontwerp](design/ems-huis.html) en lees de [UI/UX-review en doorloop vanuit de bewoner](design/review-58-7-59.md). Begin bij Vandaag om het uiterlijk te delen of kies Installatie om voorbeeldapparaten te koppelen. Dit is een ontwerp met testgegevens. Tibber blijft het laden regelen.

## Kwaliteitsdoelen

Deze doelen moeten nog in de praktijk worden getoetst. Betrouwbaarheid, installatiegemak en afwerking krijgen vanaf de eerste proef aandacht.

- Binnen vijf seconden begrijpt een bewoner wat er thuis gebeurt en of er actie nodig is.
- Een eerste installatie met ondersteunde apparatuur duurt hoogstens vijftien minuten.
- Minstens 90% van de deelnemers rondt elke toepasselijke dagelijkse taak zelfstandig af. Rapporteer per taak hoeveel mensen meededen.
- Tijdens de proef ontstaan geen kritieke misverstanden over bediening, vertrekgereedheid of verdiend geld. Elke getoonde besparing is herleidbaar.
- Voor de eigen EMS-dienst streven we naar minimaal 99,9% beschikbaarheid en vrijwel automatisch onderhoud. Leg vóór de meting de meetperiode en de afbakening van externe diensten vast.
- Toets gedeelde functies op web, iPhone en iPhone Duo, dicht en open, staand en liggend, in boek- en tafelstand. Behoud de gekozen rit, tijd en onopgeslagen wijzigingen bij een wisseling van schermstand.

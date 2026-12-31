# EMS-productroadmap · fase 50 t/m 64

**Vastgesteld op 24 december 2026.** De fasenummers, volgorde en doelen hieronder zijn het uitgangspunt voor productbeslissingen tot en met fase 59. De status geeft de stand bij vaststelling aan. We bundelen verwante fasen in één release.

**Toegevoegd op 31 december 2026.** [Fase 60 · Eén energieplan voor huis en auto](#fase-60) bouwt voort op de laadproef van fase 52 en 53. De verkoopproef van fase 54 kan onafhankelijk doorgaan.

## Van eerste gebruik naar aantoonbare waarde

| Fase | Status | Wat de bewoner eraan heeft | Hoe we het toetsen |
|---|---|---|---|
| **50 · Eerste week** | Lokaal gebouwd, gebruiksproef voorbereid | Via Wegwijs ziet de bewoner welke metingen binnenkomen, wie wat regelt, wat vandaag aandacht vraagt en hoe de week verliep. | Laat een huisgenoot zelfstandig een ontbrekende bron herstellen en een onvolledige week uitleggen. Herhaal zonder auto. |
| **51 · Financiële transparantie** | Lokaal gebouwd, praktijkproef open | Een bedrag is te volgen van week naar dag, rit en meetperiode. Netkosten, teruglevering, slijtage, simulaties en Joulo-vergoedingen zijn herkenbaar. | Reken een voordelige dag, een verliesdag en een dag met meetgaten na. Controleer dat elke opbrengst één keer meetelt. |
| **52 · Laden in de praktijk** | Lokaal gebouwd, praktijkproef open | De bewoner ziet hoe de vooraf vastgelegde EMS-planning zich verhoudt tot de gemeten laadsessie en of het vertrekdoel tijdig bevestigd was. | Onderzoek zon, begrenzing, eerder vertrek en ontbrekende metingen. Houd onbekende uitkomsten apart. Een gemeten sessie bewijst op zichzelf niet welk schema Tibber gebruikte. |
| **53 · Slim laden met EMS** | Gepland, apart besluit nodig voor aansturing | Een huishouden kan na een geslaagde proef met één auto en één laadpaal gecontroleerd overstappen van Tibber naar EMS en terug. | Toets vooraf de uitkomsten van fase 52, één actieve regelaar, lokale vermogensbegrenzing, de Joulo-koppeling en herstel bij verbindingsverlies. |
| **54 · Verkoopproef** | [Productreview](design/review-54.md) uitgevoerd, praktijkproef voorbereid | Een kleine groep huishoudens ervaart de waarde van EMS met de eigen installatie en kan aangeven waarvoor ze willen betalen. | Meet zelfstandig gebruik, terugkeer, hulpvragen en prijsbereidheid met toestemming. Werkelijke betaling vraagt een expliciet aanbod en instemming. |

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

<a id="fase-60"></a>

## Fase 60 · Eén energieplan voor huis en auto

[60.1–60.3 · Offline simulatie en interactief voorbeeld](phase-60.md) zijn beschikbaar om te toetsen. [60.4–60.6 en 60.8–60.10](phase-60.md#tot-je-vertrek) zijn lokaal uitgewerkt. De beoordeling met echte huishoudens en het besluit van 60.7 staan nog open.

**Proefplan.** De bewoner kiest de gewenste accustand en vertrektijd. EMS laat zien hoeveel zon de auto kan benutten, wat de thuisaccu voor de avond bewaart en wanneer netstroom nodig wordt. De bewoner hoeft geen laadmodus of aantal fasen te kiezen.

De [meerdaagse proefplanning](joint-shadow.md) rekent al tot zeven dagen vooruit. De [laadproef van fase 53](phase-53.md) vergelijkt een vooraf vastgelegd plan met gemeten laden. Nu onderzoeken we of het huishouden als geheel voordeliger uitkomt als EMS de verdeling tussentijds opnieuw berekent. We beginnen met één auto en één laadpaal. Zonder auto of laadpaal blijft de bestaande thuisaccuplanning werken.

**Tibber blijft het laden regelen.** Stappen 60.1 t/m 60.6 en 60.8 t/m 60.10 draaien als simulatie naast de bestaande regeling. Ze wijzigen geen apparaatinstellingen, laadopdrachten of vertrektijden bij Tibber. De lokale lastverdeling van Peblar en de koppeling met Joulo blijven intact.

| Stap | Wat we toevoegen | Hoe we het toetsen |
|---|---|---|
| **60.1 · Waarde van een kWh** | Vergelijk direct verbruik, opslag, laden en terugleveren met inkoopprijs, terugleververgoeding, omzettingsverlies, slijtage en verwachte waarde later op de dag. | Reken een zonnige middag en een goedkope nacht na. Tel opgeslagen energie één keer mee. Houd ERE en Joulo apart. Respecteer de gekozen modus ‘Iedere nacht vol’. |
| **60.2 · Vermogen verdelen** | Verdeel de beschikbare energie per kwartier over huis, thuisaccu en auto. Laat beide tegelijk laden als de bevestigde installatiegrenzen dat toelaten. | Test gelijktijdig laden, een piek op één fase en een ontbrekende fasemeting. Gebruik alleen bevestigde laadprofielen. Laat de lokale lastverdeling leidend. |
| **60.3 · Avondreserve beschermen** | Voorkom dat de thuisaccu onbedoeld de auto voedt. Overweeg dit in de simulatie alleen bij aantoonbaar voordeel na verliezen en slijtage, met behoud van reserve en laadverplichtingen. | Simuleer goedkoop nachtladen met een dure avond erna. Vergelijk ook een situatie waarin de overdracht wél loont en toon waarom. |
| **60.4 · Zon tot vertrek** | Herbereken over meerdere dagen hoeveel laden kan wachten. Bepaal ook bij tegenvallende zon het laatste haalbare moment voor bijladen uit het net. | Test vertrek op vrijdag met een zonnige en een bewolkte week, een eerder vertrek en een losgekoppelde auto. Meld een onhaalbaar doel tijdig. |
| **60.5 · Bijsturen bij veranderingen** | Pas het proefplan aan op verse metingen. Overbrug korte wolken in de simulatie met een begrensde wachttijd en voorkom snel wisselen tussen stoppen, één en drie fasen. | Speel een wisselvallige dag na met extra huisverbruik, begrenzing en meetuitval. Tel onderbrekingen en fasewissels. Bewaar het oorspronkelijke plan en de reden voor elke herziening. |
| **60.6 · Praktijkbewijs** | Breid ‘Hoe slim laden we?’ en de bestaande ZIP uit met de totale huishoudkosten, eigen zon, resterende thuisaccu en doelbereik voor het oorspronkelijke en het bijgestelde proefplan. | Vergelijk met gemeten laden bij gelijk laadvolume en verreken verschillen in eindvoorraad. Gebruik bij elke herziening alleen destijds beschikbare gegevens. Toon ook nadelen, onbekende uitkomsten en uitsluitingen. Het gemeten patroon onthult het Tibber-schema niet. |
| **60.7 · Besluit over een beperkte proef** | Beoordeel samen met de bewoner of een begeleide, omkeerbare overdracht uit fase 53.6 verantwoord is. | Vereis afzonderlijke toestemming, één actieve regelaar, bevestigde lokale begrenzing, werkende Joulo-verrekening en bewezen herstel bij uitval. Bij onduidelijke vrijgave start geen tweede regelaar. |
| **60.8 · Verwachtingen toetsen** | Gebruik eerdere afwijkingen in zon en huisverbruik om het scenario met minder zon bij te stellen. | Gebruik uitsluitend eerdere, complete waarnemingen. Pas geen dubbele afslag toe en creëer geen extra laadruimte. |
| **60.9 · Vermogen en verlies** | Maak zichtbaar waarmee EMS rekent voor de auto en wat we weten over het rendement van de thuisaccu. | Onderscheid aannames van metingen. Houd het rendement van de thuisaccu indicatief. Behoud bevestigde lokale grenzen. |
| **60.10 · Begrijpelijke terugblik** | Maak in het energieplan en de terugblik zichtbaar wat verschuift, hoeveel laden uit het net komt en wanneer een vergelijking onzeker is. | Vergelijk ook ritten waarop bijsturen duurder uitviel. Meld uitval afzonderlijk. Houd de ZIP controleerbaar en test de weergave op brede en smalle schermen. |

### Wanneer is het plan overtuigend?

Vijf bruikbare profielmetingen en tien vergelijkbare vertrekken uit fase 53 zijn het startpunt voor evaluatie. Beoordeel daarna kosten, vertrekgereedheid en betrouwbaarheid samen. Leg vóór een eventuele praktijkproef de acceptatie- en stopcriteria vast. De tellers geven nooit automatisch toestemming voor aansturing.

Toets op web, iOS en alle Duo-standen of een bewoner bij aansluiten en na een wijziging begrijpt wie laadt, of het vertrekdoel haalbaar blijft en waarom het advies verandert. Laat de bewoner een eerder vertrek verkennen zonder het weekschema te wijzigen. Maak duidelijk waar de echte vertrektijd bij Tibber wordt aangepast.

**Ontwerpreferenties** · [Victron Dynamic ESS](https://www.victronenergy.com/media/pg/Dynamic_ESS/en/introduction.html), [Optimal Vehicle Charging-bèta](https://community.victronenergy.com/t/beta-optimal-vehicle-charging/64744) en [Peblar-zonneladen](https://peblar.com/nl/articles/peblar-firmware-update-1.8.0-release-notes). Controleer de mogelijkheden van elke installatie via de eigen adapter en de [installatiecheck](peblar-commissioning.md).

## Fase 61 · Wat is nu handig?

Een korte aanwijzing op Vandaag en meer uitleg op de bestaande detailpagina's. [Uitwerking](phase-61.md) en [productreview](design/review-61.md). Tibber houdt de laadregie.

| Onderdeel | Wat de bewoner ziet |
|---|---|
| 61.1 · Vandaag | Aandacht voor vertrek krijgt voorrang op een tip over zonnestroom of de was. |
| 61.2 · Planwijziging | De eerdere eindtijd naast de nieuwe en, waar aantoonbaar, de gewijzigde laadlimiet of hoeveelheid zon. |
| 61.3 · Verwacht en gemeten | Dezelfde kwartieren voor huis en zon, de afwijking van de thuisaccu en de laadkosten per vergelijkbare rit. |
| 61.4 · Meldingen | Een aanhoudend risico op te weinig laadtijd of een volledig uur met negatieve prijzen. |
| 61.5 · Terugblik | Een weektip met meetdekking, eigen gebruik van zonnestroom en vergelijking met de voorgaande week waar mogelijk. |
| 61.6 · Hulp | Uitleg bij ontbrekende gegevens en terugkerende problemen bij de laadvergelijking. |

<a id="fase-62"></a>
## Fase 62 · Eén taak, één herkenbare route

**Lokaal geïmplementeerd, 31 december 2026.** De verbeteringen uit de [productreview van fase 61](design/review-61.md) zijn doorgevoerd op web, iPhone en Duo. De praktijkproef met bewoners en de controle op een fysieke Duo staan nog open. Tibber houdt de laadregie.

[Klikbaar ontwerp](design/ems-eenvoud.html) · [Werkvolgorde en acceptatie](phase-62.md) · [Ontwerpreview](design/review-62.md)

| Onderdeel | Wat de bewoner merkt |
|---|---|
| 62.1 · Taal en bediening | Overal dezelfde betekenis voor gemeten, verwacht, proefplan en bedienen. |
| 62.2 · Vandaag | Het huis blijft. Eén hoofdboodschap, met voorrang voor een noodzakelijke actie. |
| 62.3 · Mijn dag | De grafiek en het huis volgen dezelfde tijd. Terug naar nu blijft bereikbaar. |
| 62.4 · Auto | De verwachte accustand naast het doel. Eerder vertrek verkennen verandert niets bij Tibber. |
| 62.5 · Inzichten | Bij elk bedrag staan de periode en de vergelijking. De laadproef staat apart. |
| 62.6 · Instellingen, meldingen en hulp | Herkenbare terugweg, expliciet opslaan en uitleg bij de juiste meting of melding. |

## Fase 63 · Gezamenlijke belasting

De [parallelle proef](phase-63-64.md) vergelijkt vraag van huis, thuisaccu en auto met de netaansluiting. De meting vermeldt expliciet of fasestromen beschikbaar zijn. Test eerst op de eigen installatie, ook zonder auto. De dagelijkse aansturing blijft ongewijzigd.

## Fase 64 · Een plan per piek en vertrek

EMS vergelijkt twee simulaties voor dezelfde periode. We toetsen zonnestroom per kwartier, het tekort bij elke piek, de reserve, de accu bij vertrek en het aantal laadstarts. Tibber houdt de laadregie. De vergelijking is nog geen onderbouwing voor een overstap.

## Fase 65 · Een persoonlijke raming

[Lokale proef](phase-65-66.md) met verbruik per weekdag en kwartier, zon per dagdeel, laadvermogen, laadverlies en rendement van de thuisaccu. Het overzicht vergelijkt beide ramingen met dezelfde latere metingen.

## Fase 66 · Praktijkvergelijking

[Beoordeling per vertrek](phase-65-66.md) op web, iPhone en Duo. De terugblik en de ZIP vergelijken gemeten laden onder Tibber en twee vooraf vastgelegde EMS-plannen. De drempels zijn een startpunt voor beoordeling. Tibber houdt de laadregie.

## Kwaliteitsdoelen

Deze doelen moeten nog in de praktijk worden getoetst. Betrouwbaarheid, installatiegemak en afwerking krijgen vanaf de eerste proef aandacht.

- Binnen vijf seconden begrijpt een bewoner wat er thuis gebeurt en of er actie nodig is.
- Een eerste installatie met ondersteunde apparatuur duurt hoogstens vijftien minuten.
- Minstens 90% van de deelnemers rondt elke toepasselijke dagelijkse taak zelfstandig af. Rapporteer per taak hoeveel mensen meededen.
- Tijdens de proef ontstaan geen kritieke misverstanden over bediening, vertrekgereedheid of verdiend geld. Elke getoonde besparing is herleidbaar.
- Voor de eigen EMS-dienst streven we naar minimaal 99,9% beschikbaarheid en vrijwel automatisch onderhoud. Leg vóór de meting de meetperiode en de afbakening van externe diensten vast.
- Toets gedeelde functies op web, iPhone en iPhone Duo, dicht en open, staand en liggend, in boek- en tafelstand. Behoud de gekozen rit, tijd en onopgeslagen wijzigingen bij een wisseling van schermstand.

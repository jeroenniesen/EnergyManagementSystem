# Fasen 25–30 voor de Peblar Business

Voorstel van 18 december 2026. De Home-wijziging staat hier los van. Deze planning activeert geen aansturing. De bestaande [EV-specificatie](v2-ev-control.md) en de bevoegdheden voor schrijven blijven gelden totdat we de interface en uitvalproeven hebben vastgelegd.

## Prioriteit voor de eerste installatie

Eén auto en één Peblar Business. De bewoner kiest een vertrek en een minimumpercentage. De eerste vraag is of de auto op tijd klaar is. Daarna tellen de netkosten van het hele huis, de benutting van eigen zon en de energieverliezen. Toon de afweging wanneer meer eigen zon duurder uitvalt. De bestaande thuisbatterijplanning blijft zelfstandig werken zonder auto of laadpaal.

| Fase | Wat de bewoner merkt | Wanneer we verder kunnen |
| --- | --- | --- |
| 25–27.5 | De laadpaal uitlezen en het huis indelen, inclusief lokale lastverdeling. | Uitgangspunt voor de proef. Controleer de werkelijke installatie na levering. |
| 28 | Eén accubron, een stekkerherinnering en een meerdaags plan in proefberekeningen. | Dezelfde ritten met dezelfde gegevens vergelijken en daarna toetsen aan echte metingen. |
| 29 | De auto op tijd laden met zon en zo nodig netstroom. EMS kiest de strategie binnen de bevestigde mogelijkheden van de paal. | Alleen na toestemming, gecontroleerde proeven en bewezen herstel bij uitval. |
| 30 | Een rustig dagoverzicht op web, iPhone en Duo met één duidelijke volgende stap. | Het dagelijkse gebruik, de uitleg en de meldingen zijn op echte ritten getoetst. |

Meerdere auto’s, gastgebruik, voertuigherkenning en het delen van een aansluiting komen later. Ze zijn geen voorwaarde voor de eerste praktijktest.

## Uitgangspunt

[De EV-planner](../ems/ev_planner.py) kiest nu betaalbare kwartieren met een vast laadvermogen. [Het weekschema](../ems/ev_schedule.py) levert vertrektijden en minimale percentages. [De sessieberekening](../ems/ev_session.py) gebruikt een handmatig ingevoerde accustand en gemeten energie. [De batterijregeling](../ems/control/service.py) reageert op gemeten autoverbruik. Behoud dit als adviesmodus voor iedere installatie zonder een bestuurbare laadpaal.

[De Business](https://peblar.com/chargers/business) ondersteunt dynamische lastverdeling, MID-meting en een OCPP-backoffice. Peblar beschrijft [lokale toegang met REST en Modbus TCP](https://support.peblar.com/hc/en-gb/articles/35386010277138-How-do-I-use-the-Modbus-and-REST-API). Verifieer de precieze mogelijkheden en beperkingen voor het geleverde model, de firmware en het beheercontract. Zie ook de [documentatie voor ontwikkelaars](https://developer.peblar.com/) en [firmwarewijzigingen](https://peblar.com/downloads).

## 25 · Inventarisatie en simulatie vóór levering

De [installatiekaart en protocolvergelijking](peblar-commissioning.md) en de [offline simulator](../ems/peblar_sim.py) zijn beschikbaar. Bevestiging van de installatiegegevens volgt bij levering.

- Leg de geïnstalleerde aansluitwaarden per fase, laadgroep, fasevolgorde, meetbron, lokale begrenzing, voertuiglimieten en eventuele backoffice vast. Laat installatiegrenzen door de installateur bevestigen.
- Breng per interface in kaart wat leesbaar en schrijfbaar is. Controleer autorisatie, actuele aansluitstatus, stroom per fase, sessie-energie, ingestelde en effectieve limiet, tijdelijke begrenzing, terugvalgedrag en conflicten met andere schema’s. Kies na verificatie één lokaal schrijfpad.
- Bouw een simulator met dezelfde interface voor losgekoppeld, aangesloten, wachtend op autorisatie, laden, gepauzeerd, vol, geblokkeerd en communicatiefout. Een nulmeting bewijst geen van die toestanden.
- Klaar wanneer onbekende mogelijkheden standaard tot alleen advies leiden en simulaties geen productiecommando kunnen versturen.

## 26 · Alleen uitlezen na installatie

- Toon op web en iOS het beschikbare laadvermogen, de sessie en de herkomst en ouderdom van de metingen. Controleer over meerdere sessies de kWh van Peblar tegen de bestaande HomeWizard-meter. Kies één primaire meetbron, gebruik de andere ter controle. Tel het autoverbruik precies één keer in de huisbalans.
- Houd de accustand van de auto apart van de kWh op de laadpaal. Toon bron en onzekerheid. Vraag bij een verouderde schatting om een nieuw startpercentage of een doel in toe te voegen kWh.
- Klaar wanneer aansluiten, autoriseren, onderbreken, hervatten, uitpluggen en een herstart tot dezelfde sessietotalen leiden. Controleer eventuele zakelijke registratie.

## 27 · Eén plan voor huis, batterij en auto

Bereken per kwartier een vermogensbalans. Netto afname is het huisverbruik zonder auto en batterij, plus de auto en het laden van de thuisbatterij, min zon en ontlading. Houd de limieten per fase apart van de kostenberekening in kWh. Eén kWh zonnestroom kan maar één bestemming krijgen.

1. Respecteer lokale beveiligingen, beschikbare fasen, voertuig- en laadpaallimieten, de thuisreserve, autorisatie, handmatige keuzes en expliciete prijsgrenzen. Modelleer minimaal stabiel laadvermogen, laadverlies en schakelpauzes. Plan alleen geverifieerde mogelijkheden.
2. Reserveer genoeg haalbare kwartieren voor het vertrekdoel én het ingestelde thuisdoel. Reken terug vanaf beide deadlines. Bereken de laatst haalbare start op basis van resterende capaciteit per tijdvak. Toon een conflict direct met de verwachte tekorten en laat de gebruiker kiezen bij onverenigbare doelen.
3. Minimaliseer vervolgens de totale kosten van import, misgelopen terugleveropbrengst en batterijgebruik. Behoud de bescherming tegen onbedoeld ontladen van de thuisbatterij naar de auto. Geef de auto geen toegang tot opgeslagen energie op basis van alleen een gunstige prijs.
4. Herplan op basis van gemeten voortgang, gewijzigde vertrektijd, nieuw tarief, fasebeperking of uitval. Compenseren voor een tekort mag nooit een expliciete grens verruimen. Laat de snelle lokale lastverdeling onafhankelijk van deze kwartierplanning werken.

Voorbeeld voor een regressietest. De auto vraagt 18 kWh aan de laadpaal vóór 07.00 uur. De thuisbatterij vraagt 4 kWh vóór 04.30 uur. Er is van 02.00 tot 04.00 uur 9 kW beschikbaar en van 04.00 tot 05.00 uur nog 6 kW. Test in een vereenvoudigd model zonder verliezen of fasebeperkingen dat samen 22 kWh in 24 kWh past, terwijl de goedkoopste twee uur alleen onvoldoende zijn. Verlaag daarna het laatste uur tot 2 kW. Nu moet EMS vóór het laden minstens 2 kWh tekort melden. Controleer de planner voor kleine gevallen tegen volledige enumeratie.

### Rekenproef vóór koppeling

De [offline rekenproef](../ems/planner/joint_preview.py) verdeelt hele Wh aan de AC-zijde per kwartier. De invoer bevat per apparaat een individuele bovengrens en voor beide samen een gedeelde bovengrens. De aanleverende partij moet deze grenzen vooraf conservatief bepalen aan de hand van de resterende ruimte per fase en het huisverbruik. Verliezen moeten al in de gevraagde energie zitten. De proef kan alleen laden. Verbruik uit de thuisbatterij door de auto is daarmee uitgesloten.

Per kwartier telt zonnestroom eerst mee tegen de gemiste terugleveropbrengst. Vervolgens telt alleen stroom binnen de importprijsgrens mee. De proef verdeelt goedkope energie pas definitief over beide apparaten nadat de benodigde ruimte voor beide deadlines is gereserveerd. Als de doelen botsen geeft de proef het minimale gezamenlijke tekort zonder zelf een doel te laten vallen. Onbekende inkoopprijzen blokkeren netstroom. Gemengde prijsstappen met een hogere terugleverprijs dan inkoopprijs vallen buiten dit model.

De proef geeft een optimistische haalbaarheidsgrens. Minimumstroom, schakelpauzes, werkelijke faseverdeling, toegestane batterijstanden, lokale regels, dynamisch herplannen en communicatie met de bestaande planners volgen pas in de volgende fasen. Toon de uitkomst nog niet als een haalbelofte aan bewoners. [De tests](../ems/tests/test_joint_preview.py) controleren onder meer de nachtdoelen, de wintertijdsovergang en 180 kleine gevallen met volledige enumeratie.

### Gezamenlijke planning in fase 27

De [simulatie met concrete laadstanden](joint-charging.md) bouwt voort op deze rekenproef. Ze verwerkt gemeten voortgang, vaste faseprofielen, rendement, rusttijd, een eventuele vaste levering aan huis en beide prioriteiten. Ze geeft geen opdrachten. Voor de oorspronkelijke, vereenvoudigde nachttest gebruiken we nog steeds de verliesvrije variant. Zonder auto of geschikte laadpaal blijft de bestaande planning leidend.

De [instelling voor dynamische load balancing](joint-charging.md#dynamische-load-balancing) beschrijft de bestaande regeling van de laadpaal. Het [ontwerpvoorstel voor Mijn huis](huisconfigurator.md) breidt dit uit naar geneste meters, meerdere laadpalen en verwarming. Controleer eerst de meetbalans en het bereik van elke regelaar voordat de gezamenlijke planning woninggegevens gebruikt.

## 28 · Eén auto efficiënt plannen zonder commando’s

1. **Accustand en stekker.** Kies [één accubron](vehicle-sources.md). Laat zien hoe oud de waarde is. Meld wanneer de auto voor een gepland laadmoment moet worden aangesloten. Een ingeplugde auto die op zon wacht, heeft geen herinnering nodig.
2. **Planning tot vertrek.** Vergelijk voor dezelfde rit het huidige advies met meerdaags laden op eigen zon, goedkoop netladen en een combinatie. Bereken het laatste haalbare begin van bijladen met de beschikbare tijd, laadverliezen, het gemeten vermogen en ruimte naast het thuisdoel. Toon een verwacht tekort zodra het doel onhaalbaar wordt.
3. **Praktijkcontrole.** Herbereken bij minder zon, een later aangesloten auto, een gewijzigd doel en een lagere laadsnelheid. Meet per rit het percentage bij vertrek, eventuele tekorten, ingekochte en teruggeleverde kWh, totale nettokosten, laadverliezen en het resultaat voor de thuisbatterij. Houd onbekende waarden herkenbaar. Controleer dat een daling van de teruglevering ook werkelijk financieel voordeel oplevert.

Vergelijk EMS met het bestaande laadadvies op dezelfde meetreeksen. Meet per sessie het vertrekresultaat, thuisdoel, netkosten, zonnestroom, piekstroom per fase en aantal schakelingen. Simuleer ook een late aansluiting, ontbrekende tarieven, wegvallende zon, een tweede grote verbruiker, zomer- en wintertijd en een herstart. Eis geen grensoverschrijdingen, geen dubbeltelling en zichtbare waarschuwingen bij onhaalbaarheid.

Met de [lokale vergelijkingsproef](joint-shadow.md) kan EMS tot een week vooruitkijken naar één vertrek. De bewoner kiest het doel en tijdstip. EMS vergelijkt zelf bevestigde laadprofielen, benut zonnestroom over meerdere dagen en toont het verschil in netkosten. Toets dit na levering aan echte sessies, inclusief de invloed van de lokale zonnemodus, beheerpartij en lastverdeling.

## 29 · Beperkte proef met toestemming

Proefrit voor de eerste installatie. Op maandag is de auto halfvol. Zaterdag om 07.00 uur is 80% nodig. Gebruik overdag het overschot op één fase als dat haalbaar en efficiënt is. Valt de zon weg of beperkt de lokale lastverdeling het laden, reserveer dan tijdig geschikte neturen. Toon de bewoner wanneer het doel naar verwachting wordt bereikt en waarom het plan verandert.

- Laat EMS de laadstrategie kiezen en controleren zonder handmatige moduswissels per rit. Bevestig eerst de beschikbare interfaces en de voorrang van de bestaande regelingen. Houd het bij advies als EMS de benodigde modus of fase niet kan laten bevestigen. Verander geen installatiegrenzen.

- Werk eerst de specificatie voor bediening uit. Alleen een geautoriseerde actieve sessie mag worden begrensd. Laat RFID, verrekening en sessiebeheer bij de bevoegde partij. Bewaak dubbele sturing door auto, laadpaal, EMS en backoffice.
- Begin met een tijdelijke stroomlimiet als deze aantoonbaar terugvalt bij uitval. Controleer de teruggelezen limiet en het werkelijke vermogen, voorkom herhaalde commando’s, respecteer wachttijden en log elk besluit. Test communicatieverlies en herstart met toezicht. Houd lokale lastverdeling en installatiebeveiliging actief.
- Geen automatische bediening bij onduidelijk eigenaarschap, ontbrekende actuele data of onbewezen herstelgedrag. Een gestopte EMS mag de auto niet ongemerkt geblokkeerd laten. Verifieer het verlopen van oude limieten ook bij een uitgeschakelde Mac mini.
- Alleen na geslaagde proeven en expliciete keuze van de gebruiker automatische bediening toelaten. Adviesmodus en lokale bediening blijven beschikbaar.

## 30 · Dagelijks gebruik op web, iPhone en Duo

Op Home blijft de auto één meetpunt. Toon alleen een waarschuwing als ingrijpen zin heeft. In Auto kiest de gebruiker vertrektijd, doel en eventueel direct laden binnen de toegestane grenzen. Laat in Mijn dag zien wanneer en waarom de auto laadt of wacht, met dezelfde tijdselectie als het huis. Maak duidelijk onderscheid tussen verwacht, gemeten en door de laadpaal bevestigd. Splits de eigen energiekosten en eventuele zakelijke vergoeding. Controleer meldingen, toegankelijkheid, schermrotatie en terugkeer naar adviesmodus vóór brede uitrol.

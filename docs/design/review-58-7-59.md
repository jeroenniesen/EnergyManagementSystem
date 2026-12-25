# Een herkenbaar huis, van installatie tot Vandaag

[Open het klikbare ontwerp](ems-huis.html) · [Roadmap](../roadmap-50-59.md) · [Reviewmethode](../ontwerpreview.md)

Kies bovenaan **Uiterlijk**, wijzig de gevelkleur en kies **Bewaar voor mijn huis**. Wissel daarna van scherm. Dezelfde woning staat op Vandaag, in Mijn huis en in de eerste week. Onder **Installatie** doorloop je vier bewonersstappen. **Situatie** begint een nieuw voorbeeld. De ronde pijl herstelt het oorspronkelijke voorbeeld.

De bovenbalk, de dagdelen en de sprongen naar dag 3 en 7 dienen om te testen. De getoonde navigatie beperkt zich tot de betrokken schermen. Behoud de volledige EMS-navigatie bij de bouw. Dit Nederlandstalige ontwerp bevat vaste gegevens. Geen netwerkverkenning, echte apparaten, machtigingen of stuuracties. De demonstratie bewaart de voortgang van een installatie per tabblad. Ze deelt het voorbeeld van een compleet huis tussen tabbladen met dezelfde webopslag. Gebruik bij een los bestand de situaties **Afwijkende huiskeuze** en **Samen bewerken**. WebKit kan bestanden van elkaar isoleren.

## Wat we oplossen

In v0.42.0 lezen [HouseDrawing](../../ems/web/frontend/src/HouseDrawing.tsx) en [EnergyHomeView](../../ios/EMSControl/Sources/EMSControlApp/EnergyHomeView.swift) al een gekozen afbeelding. De bron verschilt per browser en app. De wegwijzer en het weekoverzicht gebruiken ook rechtstreeks de standaardafbeelding. We hebben de specifieke melding op het toestel nog niet gereproduceerd. Controleer bij de bouw zowel een keuze op hetzelfde apparaat als een keuze op een ander apparaat.

| Stap | Besluit in het ontwerp | Acceptatie voor de bouw |
|---|---|---|
| 58.7 · Uiterlijk | Bewaar één huis, autovorm en kleuren voor het huishouden. Toon beide voorbeelden bij een verschil. | Gebruik een aparte versie per huishouden, controleer schrijfrechten en versie op de server. Lokale voorkeuren alleen overnemen na bevestiging. Bewaar bij conflict het concept, toon de actuele versie en laat de bewoner opnieuw kiezen. Houd het oorspronkelijke beeld beschikbaar. Test Today, Mijn dag, Auto, Wegwijs, Mijn huis en weekoverzicht na herstart, wisseling van gebruiker, tijdelijk offline en opnieuw verbinden. |
| 59.1 · Vooraf | Netmeter als basis van de voorbeeldroute. Thuisaccu, zonneproductie en laadpaal optioneel. | Controleer echte compatibiliteit per adapter. Geef bij een onbekend model een bruikbare vervolgstap en behoud bestaande koppelingen. |
| 59.2 · Vinden | Zoeken begint na een expliciete keuze. Verschil tussen gevonden en verbonden is zichtbaar. | Hergebruik de lokale detectie. Laat meerdere gelijksoortige meters herkennen en wijs één functie toe per bron. Ondersteun afbreken, geen resultaten en opnieuw proberen. |
| 59.3 · Uitlezen | Capaciteit en laadlimieten komen van apparaten. Bewoner bevestigt meterfunctie en zo mogelijk hoofdzekering. | Toon bron, meettijd en ontbrekende waarden. Een onbekende hoofdzekering blijft onbekend. Scheid limiet van de groep, apparaatlimiet en netaansluiting. Laat geen nieuwe sturing toe op basis van een aanname. |
| 59.4 · Mijn huis | Overzicht van bronnen achter de netmeter, met wijzigingen vóór bevestiging. | Behoud geneste meters en bestaande handmatige correcties. Maak bij meerdere mogelijke aansluitpunten het bovenliggende meetpunt expliciet. Controleer dat elke hoeveelheid stroom maar één keer meetelt. |
| 59.5 · Herstel | Voorbeeldadres testen, later doorgaan, ontbrekende meting herstellen en koppeling overslaan. | Hervat op de EMS-server per huis en bevoegde gebruiker. Controleer toestemming en bereikbaarheid opnieuw. Geen geheimen opnemen in het concept. Toon succes pas na een geldige meting. |
| 59.6 · Eerste week | Dag 1 laat zien welke metingen er zijn. Dag 3 toont het drukste moment. Dag 7 vermeldt dekking en ontbrekende dagen. | Koppel aan de bestaande Wegwijs- en weekgegevens. Vergelijk pas als er voldoende vergelijkbare dagen zijn. Geen besparingsclaim uit onvolledige metingen. |

Tibber regelt het laden. EMS leest mee. Vermogensbewaking via P1 en de Joulo-koppeling blijven bij de laadpaal. Het aanpassen van een illustratie mag nooit het automodel, de laadplanning, technische configuratie of bevoegdheden wijzigen.

## UI/UX-review

| Taak en bewijsvorm | Waarneming | Aanpassing en hertest |
|---|---|---|
| Vandaag op web en smal scherm, visuele controle | De woorden Avond en Nacht braken af. | Segmenten kregen een minimale breedte. Opnieuw bekeken op web, telefoon en smal venster. |
| Installatie met ontbrekende meter, iPhone-voorbeeld | De knop stond vóór de uitleg en de illustratie nam een groot deel van het scherm in. | Uitleg staat voor de herstelactie. Compacte kop bij controle en fouten. Volgorde met browsercontrole vastgelegd. |
| Duo, boek- en tafelstand, visuele controle | Een vouw kan door een uitleg of knop lopen. | In boekstand staan samenvatting en acties aan verschillende kanten. In tafelstand blijft het bovenste deel los van de scrolbare taken. Valideer werkelijke vouw, veilige marges en schermtoetsenbord op hardware. |
| Uiterlijk, twee tabbladen op één testsite | Een tweede opslag kon een concept stil vervangen. | Vergelijk beelden en vereis opnieuw bewaren. Getest in Chromium en WebKit. De echte server moet gelijktijdige wijzigingen ook atomair afhandelen. |

## Doorloop vanuit de bewoner

| Bewonerstaak | Uitkomst van eigen doorloop | Open vraag voor de proef |
|---|---|---|
| Ik wil mijn eigen woning terugzien bij het openen. | Bewaren brengt me direct naar Vandaag. Bij annuleren zie ik de eerdere woning. | Herkent iemand de afbeelding zonder uitleg en begrijpt die voor wie de keuze geldt? |
| Ik weet mijn hoofdzekering niet. | Ik kan dit openlaten. Bij een tegenstrijdige fasekeuze krijg ik uitleg voordat ik verder kan. | Is duidelijk waar ik de juiste gegevens vind? |
| De verbinding valt weg. Wie laadt straks mijn auto? | De andere apparaten blijven staan. Ik kan doorgaan zonder laadpaal. Bij de auto staat wie het laden regelt. | Kan iemand de onderbroken taak zelf hervatten en de rol van Tibber uitleggen? |
| Ik heb geen eigen laadpaal of geen auto. | Zonder laadpaal kan de auto zichtbaar blijven. Zonder auto vervallen de opritauto, autokeuze en het tabblad Auto. | Vertrouwt de bewoner erop dat een ontbrekend apparaat geen fout is? |
| De week is niet compleet. | Ik zie zes gemeten dagen en geen vergelijking met een verzonnen vorige week. | Kan ik na vijf seconden de periode en ontbrekende dag benoemen? |

## Bewijs en grenzen

[Controle op afroep](check-huis.cjs) met de frontendafhankelijkheden en Playwright. Draai `node docs/design/check-huis.cjs` en herhaal met `--webkit`. Elke browser controleert 15 schermen in 10 weergaven met twee tekstgroottes op horizontale overloop. De taken worden afzonderlijk doorlopen, niet in iedere combinatie. De testsite voor twee tabbladen wordt volledig lokaal door Playwright nagebootst.

Geen testpersonen. Het doel van tien minuten tot een werkend dashboard is nog niet gemeten. Toets dit bij nieuwe huishoudens met en zonder auto. Controleer de gebouwde versie opnieuw in het Nederlands en Engels, met toetsenbord, VoiceOver, verhoogd contrast, verminderde beweging en grote tekst. Test een fysieke iPhone en Duo in elke stand, inclusief een onderbroken installatie en herstel na opnieuw aanmelden.

## Controle van de gebouwde versie voor v0.43.0

**UI/UX.** Bij de doorloop op 390 px zag ik de netmeting tweemaal en stond een al gekoppelde meter tussen de acties voor nieuwe apparaten. De controle toont nu de gevonden meetpunten met hun waarden en één meettijd. Een bestaande meter opent de details. Voor een ontbrekend apparaat staat er een toevoegactie. De knoppen voor teruggaan en doorgaan staan op een vaste plek onder de informatie. Op het web is de breedte van het keuzescherm gecontroleerd van 320 tot 1440 px.

**Bewonersperspectief.** Vanaf Vandaag staat het uiterlijk onder Pas aan. Bij verschil krijg je beide ontwerpen te zien. Je kunt je eigen ontwerp opnieuw bekijken voordat je het deelt. Een onderbroken installatie gaat na aanmelden als dezelfde beheerder verder bij de bewaarde stap. Zoeken start pas na een bewuste keuze. Na hervatten zijn de oude zoekresultaten weg. De instructie om de lokale API aan te zetten staat bij de betreffende meter. Bestaande koppelingen en de keuze voor Tibber blijven behouden.

**Uitvoering.** De vier stappen gebruiken de bestaande apparaatvensters en de bestaande boom in Mijn huis. P1-installatie en handelingen die een interactieve beheerderssessie vereisen gaan zo nodig naar de lokale webinterface. Het gedeelde uiterlijk en de voortgang gebruiken elk een eigen versie. De eerste week begint bij de eerste afronding met een verse netmeting, ook voor een bestaande installatie die de wegwijzer wil volgen. Later nog eens afronden zet de teller niet terug. Dag 3 beschrijft het kwartier met het grootste gemeten huisverbruik zonder auto. Ontbrekende en nog lopende kwartieren vallen af. Dag 7 gebruikt het bestaande overzicht met meetdekking.

**Grenzen.** Deze controle gebruikt testgegevens en simulators. Werkelijke inbedrijfstelling, gelijktijdige bediening met twee fysieke toestellen, toegankelijkheid op hardware en tijd tot de eerste meting blijven praktijkproeven. In de demo zijn keuzes lokaal. Op gekoppelde telefoons zonder beheerderssessie blijft de koppeling naar lokaal beheer beschikbaar.

# Een dag thuis · ontwerpreview van fase 55–57

[Open het klikbare ontwerp](ems-persoonlijk.html) in een browser. Kies een situatie en schermstand boven het voorbeeld. De demo gebruikt vaste voorbeeldgegevens en stuurt geen opdrachten. De vier knoppen bovenin dienen om de ontwerpvarianten te bereiken. De definitieve navigatie van EMS staat hier los van. In het product hoort Uiterlijk onder Mijn huis.

De beoordeling bestaat uit een ontwerpinspectie en een taakdoorloop door de ontwerper. Er zijn nog geen bewoners geobserveerd. De hoofdvraag is of iemand direct kan beslissen wat er vandaag van hem of haar verwacht wordt.

## UI/UX en visuele hiërarchie

| Scherm | Waarneming en risico | Aanpassing en hertest |
|---|---|---|
| Vandaag op iPhone | Bij een oude meting stond de uitleg onder de illustratie. Een gehaaste bewoner moest eerst langs het huis. | De opdracht om de Tesla-app te controleren en het moment van de laatste meting staan boven het huis. De volgorde is op de telefoonbreedte gecontroleerd. |
| Mijn dag | De grafiek benadrukte 13.00 uur terwijl het aangepaste advies 18.00 uur zei. | Alleen het zonneadvies toont de zonnepiek. Bij een late thuiskomst verdwijnt de grafiek. De browserproef controleert dit. |
| Uiterlijk | Een vinkje verschoof de overige kleuren. Bij scrollen kon het resultaat buiten beeld staan. | De gekozen kleur heeft een vaste ring en een naam. Het voorbeeld blijft op langere schermen in beeld. Bewaren en annuleren zijn apart getest. Controleer de definitieve illustraties nog met echte energiestromen. |
| Auto in boekstand | De huidige toestand en de verkende situatie konden door elkaar lopen. | Links staat de meting, rechts de berekening. De gekozen tijd blijft staan bij wisselen van schermbreedte. De pagina meldt dat de bewoner het vertrek zelf in Tibber wijzigt. |

## Taakdoorloop als bewoner

| Situatie | Verwachte beslissing | Uitkomst in het ontwerp |
|---|---|---|
| Ik moet zo weg | Is het doel gehaald? | Om 07.14 uur is 82% gemeten bij een doel van 80%. De uitleg beperkt de bevestiging tot het accudoel. |
| Het is 07.15 uur en de meting komt van 05.10 uur | Kan ik op het getoonde percentage vertrouwen? | De kop meldt dat de stand onbekend is. De oude stand staat alleen in de toelichting met de tijd. Het vertrekadvies vervalt. |
| Morgen wil ik om 06.30 uur weg | Is de nieuwe vertrektijd nu ingesteld? | Kies Avond → Auto → 06.30 uur. De geschatte start verschuift naar 04.30 uur. Het geplande vertrek blijft 08.00 uur. De berekening kan vermogensbegrenzing onderschatten. |
| Ik kom pas om 18.00 uur thuis | Welk advies past bij mij en wat levert het op? | De schatting daalt van € 0,38 naar € 0,09 ten opzichte van 20.00 uur. Het verschil volgt uit de voorbeeldprijzen voor één was van 1 kWh. De uitleg noemt de aannames. Bij afwezigheid vervalt het advies. |
| Ik wil een ander huis en een blauwe auto | Wijzigt dit mijn installatie? | De demo wijzigt de tekening. Annuleren behoudt het eerder bewaarde uiterlijk. Zonder auto vervallen de auto, de autokeuzes en de bijbehorende pagina. |

## Bewijs en grenzen

- In Chromium zijn tien schermvarianten, twee tekstgroottes, vier situaties en de toepasselijke pagina’s gecontroleerd. In 300 combinaties was geen horizontale overloop in de gecontroleerde onderdelen. De zes woningen en vier autoformaten zijn in alle 24 combinaties doorlopen.
- Een automatische axe-controle op Vandaag, de oude meting en Uiterlijk gaf geen meldingen voor de geselecteerde WCAG 2 A/AA- en 2.1 AA-regels. Handmatige controle met VoiceOver en native bediening blijft open.
- De schermen zijn responsieve voorbeelden in een browser. Ze simuleren breedtes en paneelindeling. Native iOS, echte scharnierposities, beweging, haptiek, alle vertalingen, echte prijzen en meetupdates moeten na de bouw worden getoetst.
- Nog te beoordelen in de [verkoopproef](../phase-54-pilot.md) zijn begrip binnen vijf seconden, zelfstandig herstel, prijsbegrip en terugkeer na een week. Laat de deelnemer vooraf voorspellen wat 06.30 uur kiezen doet. Als die een echte wijziging verwacht, herzie de bediening en probeer de taak opnieuw.

## Controle van de gebouwde versie voor v0.41.0

De bestaande navigatie blijft behouden. Je past het uiterlijk aan bij Mijn huis en het wasadvies bij de advieskaart op Vandaag. De instellingen gelden voor de huidige browser of app. De installatie van de bewoner verandert niet. In de autoweergave blijven de beschikbare verschuivingen van één en twee uur leidend. Het vertrek van 06.30 uur uit het ontwerp was een voorbeeld.

### UI/UX-review

- Een bestaande CSS-regel voor pictogrammen verkleinde de illustratie in de webinstellingen tot 20 pixels. Na correctie was het voorbeeld 172 pixels hoog bij 390 pixels schermbreedte. De browsertest controleert de minimale hoogte. Aanpassen, wisselen van schermbreedte, bewaren en annuleren zijn doorlopen.
- De selectie van een kleur heeft een ring en een naam. Het oorspronkelijke huis blijft beschikbaar. Bij een eigen illustratie blijven gemeten energiestromen en de status van de laadkabel afzonderlijke lagen. Een verborgen auto verwijdert geen echte metingen.
- De native app gebruikt aparte schermonderdelen voor de tekening en de persoonlijke tip. De bestaande Release-test voor de Duo-koude start en de test voor de verschillende standen van Mijn huis zijn uitgevoerd op de simulator.
- De nieuwe browserproef controleert een persoonlijke kaart op zes breedtes van 320 tot 1440 pixels. De eerdere 300 combinaties gelden alleen voor het prototype.

### Taakdoorloop door de ontwerper

- **Ik kom pas na het werk thuis.** Kies na het werk, controleer de raming, onthoud de keuze en vernieuw. De voorkeur blijft voor hetzelfde soort dag bewaard. Een uitzondering geldt voor de getoonde datum in de tijdzone van het huis. Vanaf 18.00 uur gaat de keuze over morgen.
- **Ik wil weten wat ik bespaar.** Het persoonlijke advies rekent met één was van 1 kWh over twee uur. De vergelijking gebruikt het gemiddelde van de resterende volledig geprijsde startmomenten van die dag tussen 07.00 en 22.00 uur. De oorspronkelijke tip met eigen zon en stille uren gebruikt andere aannames en blijft afzonderlijk toegankelijk. Geen automatische start en geen wijziging van de meldingen.
- **Waarom gebruikte ik meer stroom?** Vergelijk het laatste volledige uur met hetzelfde uur op eerdere werkdagen of weekenddagen binnen 28 dagen. De auto blijft buiten de vergelijking. Minder dan vier geschikte dagen, meetgaten en onbetrouwbare waarden beperken de uitleg. Er wordt geen veroorzaker verzonnen.
- **Waarom kostte de thuisaccu extra geld?** Open de kostenuitleg bij een negatief resultaat. Netkosten, slijtage en de schatting zonder accu komen uit dezelfde dagberekening. Verwar dit bedrag niet met een voorspeld prijsvoordeel.
- **Ik vertrek eerder.** De geplande tijd blijft intact. De simulatie toont het gekozen tijdstip in huistijd. Wie Tibber gebruikt, wijzigt het echte vertrek bij Tibber.

### Tweede visuele controle van huis en auto

De eerste gepersonaliseerde woning oogde vlak naast het bestaande huis. De vier auto's leken op uitgerekte versies van dezelfde tekening. De nieuwe woningtypen hebben een eigen gevelindeling, dak en tuin. De gevelkleur laat kozijnen, schaduw en raamlicht intact. De hatchback, fastback, crossover en SUV verschillen in daklijn, glas, wielbasis en verlichting. Mijn huis toont de gekozen auto ook groot bij de lakkeuze. Dezelfde tekening verschijnt op de oprit en bij de laadpaal.

De vergelijkingsbeelden van de webcomponent zijn bekeken in Chromium en WebKit. Controleer bij wijzigingen ook het verschil tussen de gekozen kleur in daglicht en bij schemering, het vrije zicht op de voordeur en de positie van de kabel. De illustraties voor web en iOS worden gedeeld. Voer vanuit `ems/web/frontend` de opdracht `node scripts/render-house.mjs --personal` uit om de illustraties voor eigen keuzes opnieuw te maken. Het origineel blijft onafhankelijk beschikbaar.

### Nog in de praktijk te toetsen

Gebruik de taken van fase 54 zonder hulp van de ontwerper. Controleer op een fysiek toestel de leesbaarheid bij grote tekst, VoiceOver, haptiek en het wisselen van schermstand tijdens het bewerken. Meet begrip, terugkeer en betaalbereidheid afzonderlijk. Er zijn geen deelnemers benaderd en er is geen live laadproef gestart.

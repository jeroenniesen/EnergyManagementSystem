# Fase 54 · Kan ik op het advies vertrouwen?

Bronnen zijn de schermen en berekeningen van v0.44.0, de [reviewmethode](../ontwerpreview.md) en de [proefopzet](../phase-54-pilot.md). Dit is een deskundigenreview met taakdoorloop. Er zijn geen interviews, verkoopresultaten of metingen van deze installatie gebruikt.

## Eerste beoordeling

| Perspectief en bewonerstaak | Bevinding in v0.44.0 | Besluit en hertest |
|---|---|---|
| UI/UX · ik bekijk de laatste week in Auto → Terugblik | De kaart gebruikt een vaste periode. Het menu ‘Periode’ eronder filtert de ritten en het tweede totaal. Twee bedragen kunnen elkaar lijken tegen te spreken. | Label de lijst apart en laat het verschil met de kaart zien bij een afwijkende selectie. Wissel 7, 14, 28 dagen en archief. Behoud geselecteerd vertrek bij draaien. |
| Emotioneel ontwerp · kan ik deze proef rustig laten lopen? | De grote groene uitkomst oogt als verdiend geld. ‘Genoeg metingen’ kan de indruk wekken dat EMS nu vanzelf overneemt. | Plaats ‘Simulatie’ bij het bedrag. Benoem de ingestelde regie en leg bij voldoende bewijs uit dat alleen beoordelen mogelijk is. Test winst, verlies en nul naast elkaar. |
| Bewoner · was de auto klaar? | Onder vergelijkbare vertrekken staan ook onbekende vertrekken. ‘Onder doel’ klinkt als een mislukte rit. ‘Uitgesloten’ lijkt een vierde groep. | Splits laatste meting en kostenvergelijking. Laat oorzaken bij de telling zien. Vraag bij een lage laatste meting wat we zeker weten. |
| Energie · welk laadpatroon kostte minder? | De rittenlijst noemt ‘Tibber goedkoper’ terwijl het schema onbekend is. De vergelijking gebruikt een gelijk laadvolume met dezelfde thuisaccu. | Benoem het gemeten patroon en het proefplan. Controleer ook een negatief tarief, een uitgesloten vertrek en een resultaat zonder bedragen. |
| Energie · waar komt de stroom vandaan? | Mijn dag → Energieplan toont kW op een tijdstip, maar de toelichting bevat een prijs per kWh en zonne-energie voor het héle plan. Bij wisselende prijzen verklaart een gemiddelde het bedrag onvoldoende. | Toon onder ‘Waarom?’ de kWh uit zon en net van het geselecteerde laadmoment en de misgelopen terugleververgoeding. Houd de prognose bij ontbrekende gegevens open. |
| Bewoner · ik vertrek eerder | De verkenning bij Auto en het doel in de app kunnen worden verward met een opdracht aan de laadregelaar. | Laat een bewoner in de demo uitleggen waar het echte vertrek veranderd moet worden. Een simulatie mag nooit het weekschema aanpassen. |

## Wat alleen bewoners kunnen toetsen

Begin met Vandaag. Vraag zonder aanwijzingen wat aandacht vraagt. Laat daarna een huisgenoot de weekkosten verklaren, een ontbrekende bron herstellen en, indien van toepassing, de vertrektaken uitvoeren. Herhaal met grote tekst en met een installatie zonder auto. Een beheerder en een huisgenoot kunnen verschillende rechten hebben. Geef bij een misverstand over een bediening direct uitleg en leg vast welke hulp nodig was.

Vraag na zeven dagen welke informatie spontaan tot terugkeer leidde. Vraag na veertien dagen wat men zou missen. Bespreek de voorbeeldprijzen pas daarna en alleen met afzonderlijke toestemming. Gebruik het [scoreblad](../phase-54-pilot.csv) buiten de repository. Een demo-uitkomst telt nooit als praktijkresultaat.

## Aanpassingen na de review

Op web en iOS krijgen het vaste tijdvenster en de gefilterde lijst een eigen toelichting. Bij een bruikbare vergelijking staan simulatie en gemeten patroon naast elkaar. Een lage laatste accustand zegt alleen iets over die meting. Het overzicht scheidt de vertrekstatus van het aantal ritten dat voor kosten meetelt en vermeldt uitsluitingsredenen. Voldoende metingen geven aanleiding tot beoordelen, zonder automatische overdracht.

Het energieplan specificeert de gekozen laadperiode in kWh en euro. Het [interactieve voorbeeld](../phase-60.md) laat zien hoe dezelfde autovraag bij zon, een vermogensgrens of een dure piek tot verschillende keuzes leidt. De gebruiker kan vier kwartieren bekijken en de berekening openklappen. Bij een ontbrekende fasemeting blijft het gezamenlijke bedrag weg.

De technische hertest omvat webcomponenten, de verwerking van oude en nieuwe gegevens in iOS en de navigatie in de iOS-simulator. Het energieplan is in de vijf testindelingen Phone, Book, Table, Flat en Narrow geopend. Het losse voorbeeld is op negen vensterformaten bediend. De tests onderbouwen de werking van de schermen. Begrip, vertrouwen, spontane terugkeer, zelfstandigheid en prijsbereidheid moeten nog door bewoners worden beoordeeld.

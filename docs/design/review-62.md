# Ontwerpreview · fase 62

31 december 2026 · [Interactief ontwerp](ems-eenvoud.html) · [Werkpakketten](../phase-62.md) · [Vorige review](review-61.md)

**Ontwerpkeuze** · De route van Vandaag naar Auto heeft voorrang. In die route heeft verwarring de grootste gevolgen. De bewoner moet het verschil tussen een vroegere rit bekijken en de vertrektijd echt wijzigen al vóór de tik begrijpen. Toets dat met bewoners voordat de release wordt vrijgegeven.

## UI/UX en visueel ontwerp

| Taak | Eerste waarneming | Aanpassing en hertest |
|---|---|---|
| Vertrek controleren op iPhone | De twee instellingen kwamen vóór het verwachte percentage. De terugweg stond ver onderaan. | Een kleinere auto op smalle schermen en de verwachting vóór de instellingen brengen resultaat en terugweg bij elkaar. Gecontroleerd in het staande ontwerp. Herhaal met grote systeemtekst. |
| Een tijd kiezen | De grafiek toonde een markering, maar alleen de tijden eronder waren bedienbaar. Een waarschuwing voor nu kon een andere tijd beschrijven. | Tik op de lijn of kies een tijdknop. De geselecteerde tijd bepaalt huis en kop. De vertrekroute blijft bereikbaar. De browserproef koos 20:00 en behield de toelichting bij wisseling naar Duo open. |
| Door inhoud bewegen | In de smalle weergave lag de zwevende navigatie over de inhoud. | De navigatie kreeg eigen ruimte onder het schuifbare deel. Visueel nagekeken op 320 en 390 pixels. Controleer op een toestel ook het toetsenbord en de onderste schermrand. |
| Eerder vertrek begrijpen | De oorspronkelijke tijd verdween bij de verkenning. Een opgeslagen voorbeeld van 08:00 kon op Vandaag nog 07:00 tonen. | De uitleg houdt de oorspronkelijke tijd zichtbaar. Na opslaan gebruikt Vandaag dezelfde tijd als Auto. Annuleren bewaart 07:00. De browserproef bevestigt beide routes. |

## Vanuit de bewoner

Dit is een deskundigenreview met voorbeeldgegevens. Er hebben geen bewoners deelgenomen.

| Perspectief | Oordeel en open vraag |
|---|---|
| Dagelijks gebruik | Bij tekort staat de verwachte 68% naast het doel van 80% en een verwijzing naar Tibber. Bij een oude meting geeft Auto geen voorspeld percentage. Kan een bewoner in vijf seconden zeggen wat er nodig is? |
| Gevoel en vertrouwen | Het persoonlijke huis blijft het rustige herkenningspunt. Een lager percentage krijgt een reden en een terugweg. Herkent een bewoner de verkenning zonder bang te zijn een opdracht te geven? |
| Energie en geld | De gemeten laadmomenten zeggen niets over het precieze Tibber-schema. Het verschil tussen de twee plannen krijgt een afzonderlijke periode en uitleg. Vraag wat werkelijk is verdiend en controleer of iemand het proefbedrag bij het accuvoordeel optelt. |
| Gebruiksgemak en toegankelijkheid | Regie en uitkomsten staan in tekst. Tijden zijn ook knoppen en de bel heeft een toegankelijke naam. Test de leesvolgorde, focus na een meetupdate en het openvouwen met echte ondersteunende technologie. |

## Bewijs en grenzen

De browserproef is op afroep uitgevoerd in Chromium op het ontwerp in de repository en de zelfstandige HTML. Beide doorlopen controleerden 720 weergaven per bestand. Tien indelingen × twee talen × zeven situaties × vijf hoofdpagina’s geven 700 weergaven. De prijsberichten voegden er twintig toe. Geen horizontale overloop in de gecontroleerde elementen, ontbrekende beelden, externe HTTP-verzoeken of JavaScript-fouten. Deze telling betreft gerenderde toestanden, geen 720 afzonderlijke gebruikerstaken.

Aanvullende klikproeven in het Nederlands controleerden de verkenning en terugweg, tijdselectie, open uitleg, conceptbehoud, annuleren en opslaan, oude metingen, advies uit, alleen lezen, een huis zonder auto, de laadvergelijking en terugkeer uit een verlopen bericht. De standalone versie bevat de bestaande afbeeldingen. Alles werkt met voorbeeldwaarden in het geheugen.

Voer na installatie van de frontendafhankelijkheden en Playwright Chromium vanuit de projectmap `node docs/design/check-eenvoud.cjs` uit. Geef desgewenst als argument een nieuw HTML-bestand mee voor een zelfstandige kopie. De controle staat los van de releasestraat.

Open blijven onder meer echte gegevens, uitval en herstel, gewijzigde rechten, links vanuit pushberichten, native iOS Release, hardware en scharnier, VoiceOver en de gebruiksproef. Boek- en tafelstand zijn gesimuleerde indelingen. Het prototype toont geen volledige app en doet geen uitspraak over de nauwkeurigheid van de energieplanning.

## Controle van de implementatie

31 december 2026 · Lokale versie voor web, iPhone en Duo. Onderstaande beoordeling is een expertinspectie met voorbeeldgegevens en geautomatiseerde tests. Er zijn nog geen bewoners geobserveerd.

### UI en interactie

- **Vandaag en Mijn dag** · Het huis blijft herkenbaar. Een dreigend tekort bij vertrek gaat voor een vrijblijvende tip. Gisteren en Vandaag kiezen de datum. Energieplan heeft een eigen ingang. Bij een overstap vanuit de grafiek blijft het gekozen tijdstip leidend. Ontbreekt het tijdvak, dan legt de app dat uit.
- **Auto** · Bij eerder vertrekken blijft de oorspronkelijke tijd zichtbaar. Teruggaan herstelt het plan. Conceptwijzigingen in het laadadvies en weekschema hebben een eigen opslagmoment. Een fout bij opslaan laat de invoer staan. De hoofdschakelaar werkt direct.
- **Inzichten en Assistent** · Kalenderweek, laatste zeven dagen en de laadproef over 28 dagen hebben elk hun eigen periode. De terugweg uit uitleg behoudt de gekozen dag. Een nieuwe melding over negatieve prijzen bewaart de starttijd inclusief tijdzone. Oude meldingen zonder tijdvak kunnen minder precies zijn.

### Vanuit de bewoner

De belangrijkste vraag bij vertrek is of ik nog iets moet doen. Ik zie wie het laden regelt, welk doel geldt en wat EMS verwacht. Bij een oude meting vervalt de verwachting. Eerder vertrek verkennen verstuurt geen wijziging naar Tibber. Bij een verlopen prijsbericht kan ik het eerdere advies teruglezen zonder een nieuwe oproep om nu stroom te gebruiken. Bij de praktijkproef verdienen twee misverstanden extra aandacht. Ziet een bewoner het verschil tussen voorbeeld en opdracht? En begrijpt die dat een berekend prijsverschil geen uitbetaling is?

### Uitgevoerde controles

- Webproductiebouw en 458 unittests geslaagd. Gerichte Chromium-proef op afroep met 97 geslaagde controles, plus een aparte dashboardproef. Onder meer toetsenbord, smalle en brede vensters, fout bij opslaan, vertrek verkennen zonder schrijfopdracht, uitleg en terugkeer en verlopen berichten. Visuele inspectie op 390 en 1280 px. De bouw meldt nog grote bundels.
- 317 XCTest- en 38 Swift Testing-tests geslaagd. Simulatorcontroles in Debug met voorbeeldhuishouden, geselecteerde tijd, gewijzigde schermindeling en uitgeschakeld advies. In Release op de Duo zijn de dagpagina’s, het plan en meldingen gecontroleerd. De brede koude start is apart beproefd op een Pro Max. De Duo-simulator bood bij draaien soms alleen een smal venster.
- Gerichte backendtests voor onder meer daggegevens, meldingen, uitleg en weektotalen. De browserproef blijft buiten de standaardrelease.

Voor praktijkacceptatie blijven de fysieke vouw en schermstanden, VoiceOver, echte ontvangst en opening van een push en de [bewonersproef](../phase-62.md) open. De zelfstandige slagingsgraad is nog onbekend.

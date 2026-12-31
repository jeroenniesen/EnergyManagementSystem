# Fase 62 · Eén taak, één herkenbare route

**31 december 2026 · 62.1 t/m 62.6 lokaal geïmplementeerd, praktijkacceptatie en publicatie staan open.** [Open het ontwerp](design/ems-eenvoud.html) · [Aanleiding](design/review-61.md) · [Ontwerpreview](design/review-62.md) · [Roadmap](roadmap-50-59.md#fase-62)

Een bewoner die voor het slapengaan kijkt, moet binnen vijf seconden kunnen zeggen of de auto klaar lijkt, wie het laden regelt en of er iets nodig is. Op een gewone dag staat het huis centraal. De vijf bestemmingen blijven Vandaag, Mijn dag, Auto, Inzichten en Assistent.

## Probeer dit eerst

1. Kies **Vertrek in gevaar**. Volg de aanwijzing naar Auto. Het EMS-proefplan verwacht 68% bij een doel van 80% om 07:00. Verken 06:00. De verwachting wordt 56%. Vouw de Duo open en keer terug naar het plan. Je ziet weer 68% en 07:00.
2. Kies **Normale dag**. Tik in de grafiek op 20:00. Open het energieplan, klap de uitleg open en wissel naar tafelstand. De thuisaccu levert 1,1 kW en staat op 53%. Keer terug naar nu.
3. Vergelijk bij **Inzichten** de laatste zeven dagen met de laadproef. Benoem wat de twee bedragen betekenen. Open de bel, bekijk een verlopen melding en keer terug naar dezelfde periode.
4. Probeer **Oude meting**, **Zonder auto**, **Alleen lezen** en **Advies uit**. Wijzig bij Auto het weekschema, draai het scherm en annuleer. Opslaan past alleen het voorbeeld aan. Door een andere situatie te kiezen begin je opnieuw.

Het prototype gebruikt fictieve gegevens, één rit en vier momenten. Het is een voorstel voor de belangrijkste routes. De bestaande detailfuncties, bediening, geschiedenis, personalisatie en export blijven onderdeel van de app. Tibber regelt het laden. Het prototype heeft geen verbinding met de installatie.

## Werkpakketten en acceptatie

De tabel beschrijft de beoogde ervaring en de acceptatiecriteria. De [controle van de implementatie](design/review-62.md#controle-van-de-implementatie) onderscheidt de uitgevoerde tests van de resterende praktijkproeven.

| Stap | Ontwerpbesluit | Controle vóór afronding |
|---|---|---|
| 62.1 · Taal en bediening | Eén demomelding. Live benoemt EMS de regie per apparaat. ‘Gemeten’ komt van een meter, ‘Verwacht’ is een raming en ‘Proefplan’ een alternatief. ‘Bedienen’ is gereserveerd voor een echte opdracht. | Dezelfde brongegevens geven dezelfde kop, tijd, eenheid, waarschuwing en handeling in beide apps. Schakel Nederlands en Engels om met open uitleg. Een onbekende waarde krijgt geen nul. |
| 62.2 · Vandaag | Kies één hoofdboodschap. Bewaar veiligheidsmeldingen. Controle van kabel of ontbrekende gegevens gaat vóór een raming, een vertrekprobleem vóór een vrijblijvende tip. Houd bij een geldige raming doel en verwachting samen zichtbaar. | Controleer achtereenvolgens een normale dag, tekort, verouderde meting en herstel. Geen auto geeft geen laadwaarschuwing. Geen tegenstrijdige meldingen of dubbele opdracht. De persoonlijke woning blijft zichtbaar. |
| 62.3 · Mijn dag | De grafiek kiest een tijd in hetzelfde beeld. Huis, stroomrichting, tekst en markering volgen mee. ‘Terug naar nu’ herstelt de meting. Gisteren en Vandaag kiezen een datum. Energieplan krijgt een herkenbare eigen ingang. | Open 20:00 vanuit Vandaag, draai en vouw met open toelichting. Behoud tijd, focus en uitleg bij een meetupdate. Activiteit, Kansen, afspelen, historie, dagdetail en weekdetail blijven bereikbaar, ook via bestaande links. |
| 62.4 · Auto | Toon regie, vertrek, doel en verwachting vóór instellingen. Een voorbeeld van eerder vertrek toont de oorspronkelijke tijd en heeft een duidelijke terugweg. Voor de werkelijke wijziging verwijst EMS naar Tibber. | Controleer dat verkennen, teruggaan en een schermwissel geen opdracht versturen of proefmeting overschrijven. Bij een oude meting vervalt de verwachting. Bij advies uit blijft de regelaar gelijk. |
| 62.5 · Inzichten | Gebruik één gedeeld detail voor de laatste zeven dagen. Kalenderweek krijgt datums en peildatum. Laadproef krijgt het aantal vergelijkbare ritten over 28 dagen. Houd kosten per rit, netkosten van het hele huis, accuvoordeel en Joulo gescheiden. | In het voorbeeld is € 16,25 − € 11,45 − € 0,55 = € 4,25 geschat accuvoordeel. € 31,68 − € 28,26 = € 3,42 verschil bij gelijk laadvolume. Dat tweede bedrag is geen uitbetaling. Toets ook verlies, meetgaten, geen vergelijkbare ritten en aansluiting op de ZIP. |
| 62.6 · Instellingen, meldingen en hulp | Scheid laadadvies, thuisaccu en weekschema. Formulieren hebben Opslaan en Annuleren. Geef direct werkende acties vooraf aan. Een bericht opent het oorspronkelijke tijdvak. De Assistent legt dat moment uit in de gekozen taal. | Bij een mislukte opslag blijft de invoer beschikbaar. Waarschuw bij verlaten van een gewijzigd formulier. Een huisgenoot zonder rechten ziet wie kan helpen. Verlopen meldingen geven geen actuele aansporing. Terug brengt de gebruiker bij de oorspronkelijke selectie. |

## Aansluiting op de huidige app

| Route | Web in ems/web/frontend/src | iOS in ios/EMSControl/Sources/EMSControlApp |
|---|---|---|
| Shell en status | App.tsx, Journey.tsx, departureStatus.tsx | DashboardView.swift, DuoViewport.swift |
| Tijd en vertrek | MyDay.tsx, CarCard.tsx, CarTrial.tsx | MyDayView.swift, CarView.swift |
| Vergelijking | SmartCharging.tsx, WeekReview.tsx | SmartCharging.swift, WeekReview.swift |
| Context en herstel | Notifications.tsx, ChatPanel.tsx, gelokaliseerde antwoorden uit de API | NotificationRouter.swift, SettingsView.swift, InstallationView.swift |

Gebruik bestaande rechten, meetkwaliteit, vervalregels en meldingsdrempels uit [fase 61](phase-61.md). Laat één toestand de gekozen rit, tijd, open uitleg, periode en conceptwijziging dragen. De indeling volgt de bruikbare ruimte. In boekstand staan samenvatting en detail naast elkaar, in tafelstand onder elkaar. Houd tekst en bediening vrij van de vouw. Op smalle schermen komt de verwachting vóór de instellingen. Respecteer de eigen systeemnavigatie en terugbeweging.

## Wanneer is de gebouwde versie goed genoeg?

- Herhaal de [twee reviews](ontwerpreview.md) op dezelfde daggegevens in beide apps. Test 320 px, breed web, iPhone en Duo dicht en open in beide richtingen, boekstand en tafelstand. Wissel tijdens een taak. Controleer toetsenbord, VoiceOver, grotere tekst, contrast, beperkte beweging en herstel na verbindingsverlies.
- Controleer de bestaande routes en kostenberekeningen met vaste voorbeelden en echte fouttoestanden. Meet bij verkennen expliciet nul schrijfopdrachten. Herhaal de iOS Release-starttest met gekoppeld huishouden. Voer de browserproef gericht op afroep uit.
- Laat bewoners zonder hints de vier taken hierboven uitvoeren met toestemming. Noteer per taak het aantal pogingen, zelfstandige successen, tijd en misverstanden. Richtpunt is 90% zelfstandig per toepasselijke taak. Een kritisch misverstand over bediening, vertrek of verdiend geld blokkeert publicatie. Rapporteer aantallen naast percentages.
- Deze implementatie wijzigt geen algoritme, rechten, apparaatinstellingen, relay, Apple Watch of publicatieproces. Een overstap van Tibber naar EMS vraagt een eigen besluit.

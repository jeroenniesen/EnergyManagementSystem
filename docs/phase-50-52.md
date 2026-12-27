# De eerste week met EMS

Dit document werkt de eerste drie fasen van de [vastgestelde roadmap voor fase 50 t/m 59](roadmap-50-59.md) uit.

Fase 50 voegt op web en iOS de knop **Wegwijs** toe naast **Mijn dag** op het scherm **Vandaag**. De bewoner kiest zelf wanneer die de uitleg opent. Bestaande installaties doorlopen geen nieuwe verplichte stappen. De gids leest bestaande gegevens. Tibber blijft ingesteld voor slim laden waar dat al zo was. De gids geeft geen opdrachten aan de auto, laadpaal of thuisaccu.

## Fase 50 · Wat moet een bewoner kunnen?

| Onderdeel | Wat de bewoner kan controleren | Waarop letten bij een proef |
|---|---|---|
| 50.1 Start | Welke metingen komen binnen? De netmeter, thuisaccu en eventueel de eerstvolgende rit staan bij elkaar. | Onderbreek de netmeting. Een ontbrekende waarde verschilt van 0 W. Herhaal zonder auto. |
| 50.2 Wie doet wat? | Hoe regelt EMS de thuisaccu? Wie beheert de laadtijden? | Wissel tussen meekijken, automatisch en een eigen instelling. De rol van Tibber en de begrenzing volgen de instellingen. Die bewijzen geen feitelijke laadopdracht. |
| 50.3 Vandaag | In de ochtend staat een beschikbare vertrekbevestiging vooraan. Overdag zijn de actuele stromen zichtbaar. In de avond gaat het aankomende vertrek voor. | Controleer rond 05.00, 12.00 en 18.00 in de tijdzone van het huis, ook vanaf een reizende telefoon. Zonder bruikbare huistijd geldt de toestelklok voor de begroeting en vervalt de terugblik op ritten. |
| 50.4 Hulp | Kan ik afwachten of moet ik mijn koppeling controleren? | Wissel een vertraagde meting af met verlopen toestemming. Volg de bestaande instellingen met een beheerder en een lezer. Controleer bij terugkomst of de bron hersteld is. Een nieuwe meting kan nog onderweg zijn. |
| 50.5 Je week | Wat kostte netstroom en wat was het geschatte effect van de thuisaccu? Voor welke vertrekken is het doel op tijd bevestigd? | Toon één dag, een gedeeltelijke dag, een verlies, een lege week en een mislukte aanvraag. Een onbekende uitkomst blijft apart. |
| 50.6 Gebruiksproef | Begrijpt ook een huisgenoot de uitkomst zonder uitleg? | De proef staat hieronder klaar. Er zijn geen deelnemersresultaten. |

De webgids opent als dialoog. iOS gebruikt een systeemvenster met een onderwerpmenu. Bij voldoende ruimte kan de Duo de afbeelding en de metingen naast elkaar of boven elkaar verdelen. Controleer op een echte Duo dat het onderwerp bij draaien en vouwen behouden blijft. Een geslaagde simulatortest van de schermindeling alleen volstaat hiervoor niet.

## Proef met tien deelnemers

Gebruik het [lege scoreblad](phase-50-pilot.csv) en de [privacyafspraken en aanvullende taken van fase 49](phase-49-pilot.md). Werk met gesimuleerde aansluitingen en vraag vooraf toestemming. Gebruik alleen de codes P01 t/m P10. Leg geen echte adressen, ritten, codes of accountgegevens vast. Verwijder individuele scores na de evaluatie. Wissel beheerders, huisgenoten, huishoudens zonder auto, Nederlands en Engels af. Verdeel web, iPhone, Duo dicht en open, staand, liggend, boek- en tafelstand. Neem grote tekst, toetsenbord, VoiceOver en verminderde beweging mee.

Geef de vragen één voor één, zonder de naam van een knop te noemen.

1. Wat meet EMS nu bij jou thuis? Laat zien waar je dat gevonden hebt.
2. Wie bepaalt vannacht wanneer de auto laadt? Wat doet EMS met de thuisaccu?
3. Was je om 07.30 uur klaar voor vertrek? Toon eerst een bevestiging om 07.28 uur en daarna een rit zonder bevestiging.
4. Lever je nu stroom terug? Wat weet je over je verbruik als de netmeter uitvalt?
5. Moet je voor het slapen nog iets doen? Wissel een losse kabel met laadbehoefte af met een aangesloten auto die 0 W gebruikt.
6. De accustand ontbreekt. Wat kun je zelf doen? Laat een vertraagde meting en daarna verlopen toestemming zien. Laat de deelnemer terugkeren naar Vandaag.
7. Wat heeft de thuisaccu deze week opgeleverd? Vraag hoeveel dagen en welke kosten meetellen. Herhaal met extra kosten.

Noteer 1 bij zelfstandig succes, 0 na hulp of een fout en laat niet-toepasselijke taken leeg. Rapporteer per taak het aantal successen en het aantal deelnemers dat de taak deed. Streef naar minstens 90% zelfstandig succes en nul verwarring over daadwerkelijke bediening, vertrekgereedheid en verdiend geld. Herstel een gevaarlijk misverstand direct en hertest met nieuwe deelnemers. Vraag na zeven dagen welke informatie mensen terugzochten. Bespreek prijsbereidheid pas na twee weken met afzonderlijke toestemming. Deze proef bevat geen aankoop, telemetrie of abonnement.

## Fase 51 · Bedragen kunnen narekenen

Open **Inzichten → Je week in detail** of **Vandaag → Wegwijs → Je week**. Kies een dag in de grafiek of open de weekberekening. **Hoe is dit berekend?** toont inkoop en teruglevering als beide bedragen voor alle meegetelde dagen beschikbaar zijn. Oudere opgeslagen dagtotalen kunnen die uitsplitsing missen. EMS laat deze bedragen intact. Een afrondingsverschil staat apart.

- De gids gebruikt `GET /api/finance?period=week&rolling=true`. Van de laatste zeven huisdatums tellen voor beide totalen alleen dagen mee met `has_data` en zowel `grid_cost_eur` als `saved_eur`. Tel de afgeronde dagbedragen op. Laat voorlopige dagen en gedeeltelijke dekking zichtbaar. Reken een gat nooit door als nul.
- [Dagberekening](../ems/finance.py) vergelijkt dezelfde geprijsde perioden met hetzelfde verbruik en dezelfde zon zonder thuisaccu. Teruglevering is al verrekend. Slijtage telt één keer per geleverde kWh. Vaste kosten vallen weg in het verschil. Voorbeeld met fictieve bedragen. € 2,25 zonder accu min € 0,38 netkosten en € 0,05 slijtage geeft € 1,82 geschat voordeel. € 1,75 min € 2,00 en € 0,10 geeft € 0,35 extra kosten.
- Controleer bij de [laadkosten](../ems/charging_costs.py) welke fysieke meter leidend is. Voorkom dubbeltelling bij een controlemeting en bij de vergelijking van huis en auto. Houd gesimuleerd verschil, geschatte ERE-vergoeding en bevestigde Joulo-afrekening apart. Gebruik bedragen alleen binnen de bestaande toegangsrechten.
- Toets dezelfde week op web en iOS met een negatieve prijs, ontbrekende kwartieren, wisseling van zomertijd en een dag zonder auto. Toon bij verschillen de ongeronde berekening en het verschil door afronding.

## Fase 52 · Wat gebeurde er bij het laden?

Kies een zichtbaar vertrek in de week of open **Auto → Terugblik → Bekijk in de week** voor een geselecteerde sessie. De week eindigt dan op de lokale vertrekdatum. EMS gebruikt het [plan dat vooraf vastlag](../ems/tibber_trial.py) en de bijbehorende gemeten sessie. De gemeten sessie alleen vertelt niet welke planning Tibber gebruikte. Tibber blijft verantwoordelijk voor het laden.

**Vergelijk de laaduren** toont de oorspronkelijke hoeveelheden en de kWh waarmee de twee bedragen zijn berekend. EMS gebruikt voor beide patronen het kleinste totale laadvolume en houdt het overige nettoverbruik van de woning per meetinterval gelijk. De som van de kosten over de onderliggende meetintervallen bepaalt het kwartierbedrag. Binnen één kwartier kan het huis zowel afnemen als terugleveren.

Als het plan tussen twee metingen start, gebruikt EMS de laatste meting vóór die start alleen bij een wachtende laadpaal en een autometing van 0 tot en met 150 W. Sluipverbruik in dat eerste deelinterval blijft bij het huisverbruik. De oorspronkelijke afstand tot de volgende meting mag maximaal zeven minuten zijn. Alleen het deel vanaf de planstart telt mee. Ontbreekt dit bewijs, dan blijft de vergelijking uitgesloten.

De normale dashboardaanvraag bevat geen kwartierdetails. Alleen met bedieningsrechten geeft `GET /api/car/plan?review=true` deze terug voor de bijpassende installatie. Nieuwe vergelijkbare sessies delen een lokaal budget van 1.346 kwartieren, met maximaal 673 per sessie. Als de details ontbreken toont EMS de beschikbare tijdvakken of een melding. EMS reconstrueert oude ritten niet. De Joulo-schatting bij een rit bevestigt geen uitbetaling en telt niet mee als besparing.

### Praktijkcontrole

- Kijk per installatie naar gekoppelde, zichtbare sessies met een verstreken vertrek op een van de zeven huisdatums. Beperkte lezers kunnen een korter archief zien. Dagbedragen en vertrekzekerheid hebben een eigen noemer.
- Toon doel, oorspronkelijk vertrek, eerste tijdige bevestiging en eventuele ontbrekende metingen. De eerste bevestiging blijft zichtbaar als gebeurtenis. De weekteller volgt net als het laadprofiel de laatste automatische meting vanaf het opslaan van het plan binnen de laatste vijftien minuten tot en met vertrek. Een eerdere bevestiging kan dus samengaan met een laatste meting onder het doel of een onbekende stand. Een lage laatste meting bewijst geen gemist vertrek. Oudere servers leveren alleen de eerste bevestiging voor de weekteller. De registratie bewaart alleen automatische accustanden tot en met de vertrektijd. Een volgende uitlezing na vertrek kan deze stand niet overschrijven. Ken geen fictieve tijd toe.
- Vergelijk een gewone nacht, zonnig laden, begrenzing per fase, gewijzigd vertrek en een onderbroken meting. Leg per scenario vast welke meetvensters, kWh en prijzen overeenkomen. Controleer [grenzen](../ems/ev_limits.py), [meetbewijs](../ems/trial_evidence.py) en [huishoudvergelijking](../ems/household_review.py). Meld een mogelijke oorzaak alleen met voldoende gegevens.
- Start met een lokale, alleen-lezen evaluatie met toestemming van de beheerder. Rapporteer aantallen bruikbare en uitgesloten ritten met uitsluitreden. Er zijn hier geen productiemetingen opgehaald. Een overstap naar EMS als laadregelaar vergt een apart besluit.

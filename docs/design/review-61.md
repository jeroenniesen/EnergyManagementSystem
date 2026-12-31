# Productreview · één taak, één herkenbare route

31 december 2026 · Lokale versie met fase 54, 60 en 61. Taakdoorloop met demogegevens en controle van de implementatie. Dit is een deskundigenreview. Er zijn geen bewoners geïnterviewd.

## Oordeel

Het huis werkt goed als herkenningspunt. Bij een keuze in de tijdlijn helpt de veranderende stroomrichting om een getal in kW te begrijpen. Ook de vaste vijf bestemmingen kunnen blijven. De meeste winst zit in wat iemand eerst leest en waar een tik naartoe leidt.

Een bewoner die gaat slapen wil weten of de auto klaar zal zijn, wie daarvoor zorgt en wat er eventueel nog moet gebeuren. Die drie antwoorden horen op één plek te staan. Het prijsverschil met een proefplan kan wachten tot de terugblik.

## Wat de review al heeft veranderd

| Taak | Waarneming | Aanpassing en toets |
|---|---|---|
| Vertrek controleren | Het eerste ontwerp kon de verwachte accustand verdringen met een waarschuwing. Op iOS stond een nieuwe aanwijzing alleen op Vandaag. | Dezelfde kop binnen Vandaag en Auto. Bij risico blijft bijvoorbeeld ‘Ongeveer 68% bij vertrek’ zichtbaar naast het doel van 80% en de verwijzing naar Tibber. Bij een onbetrouwbaar kabelsignaal gaat controle voor. |
| Laadadvies aanzetten | Op web stond Engelse tekst op een Nederlandse pagina. iOS zei ‘Auto laden staat uit’ en verwees naar de webapp. De instelling betreft uitsluitend EMS-advies. | Beide tonen ‘Laadadvies staat uit’ en ‘Bekijk laadinstellingen’. De knop opent de bestaande instellingen zonder iets in te schakelen. De bevoegdheden en beschikbaarheid van de installatie blijven gelden. |
| De week begrijpen | De vraag boven het detail was omslachtig. De eerdere tip suggereerde een vast middaguur zonder de eigen piek te kennen. | ‘Verwacht en gemeten’ toont dekking, zon en huis over dezelfde kwartieren. Het advies koppelt het apparaat aan teruglevering. De kosten van de auto staan bij de rit, met gemiste teruglevering apart uitgelegd. |

## Welke keuzes nog te veel werk kosten

| Prioriteit en taak | Bewijs en risico | Ontwerpbesluit voor het vervolg | Wanneer is dit goed? |
|---|---|---|---|
| 1 · Weet ik of ik iets bedien? | In de webdemo staan ‘Live schrijven: NEE — demo’, ‘Demo’, ‘Alleen advies’, ‘Aan het kijken’, ‘Simulatie’ en ‘Bedienen’ op dezelfde pagina. Dat wekt twijfel of een tik echt iets kan veranderen. | Eén status per apparaat. In de demo ‘Demo · Je bedient geen apparaten’. Bij een echte installatie de regie voor thuisaccu en auto afzonderlijk benoemen. Gebruik ‘Bekijk voorbeeld’ voor een simulatie en ‘Bedienen’ voor een echte opdracht. | Een nieuwe gebruiker kan vóór een tik zeggen welk apparaat zou veranderen. Een wijziging in een proefplan verstuurt geen commando. |
| 1 · Heeft EMS het Tibber-schema gelezen? | Bij één rit heten de reeksen op web en iOS ‘Tibber’ en ‘EMS’. In het kostenoverzicht staat ‘Gemeten laadpatroon’. EMS kent het Tibber-schema niet. | Gebruik overal ‘Gemeten’ en ‘Proefplan’. Plaats ‘Tibber regelt het laden’ los boven de grafiek. | De bewoner herkent welke lijn van de meter komt en welke lijn een alternatief is. |
| 1 · Ik wil morgen eerder weg | Het huis toont een gekozen moment, het dagbedrag geldt voor een langere periode. ‘Vergelijk’, ‘Waarom?’ en ‘Volgend moment’ zitten op verschillende plaatsen. | Houd ‘Vertrek 07.00 · doel 80%’ zichtbaar bij het verkennen. Zet de gekozen tijd bij het huis, de periode bij de kosten en ‘Terug naar nu’ bij de tijdlijn. Benoem bij een gewijzigde tijd dat het echte vertrek in Tibber wordt aangepast. | Dezelfde rit, tijd en toelichting blijven geselecteerd bij draaien en openvouwen. De gebruiker weet waar de echte vertrektijd is ingesteld. |
| 1 · Waar stel ik laden in? | In Auto staan ‘Bekijk laadinstellingen’ voor advies en ‘Laadinstellingen’ voor thuisaccu en schema. Sommige schakelaars werken direct, andere keuzes wachten op Opslaan. | Noem de eerste route ‘Laadadvies instellen’ en de tweede ‘Thuisaccu en weekschema’. Gebruik één bewerkpatroon per formulier. Markeer onmiddellijke bediening vóór de tik. | Bij teruggaan is duidelijk of een wijziging is opgeslagen. Test ook als huisgenoot zonder schrijfrechten en met een verbroken verbinding. |
| 2 · Wat levert het op? | ‘Mijn week’ bij Mijn dag, ‘Week’ en ‘Je week in detail’ bij Inzichten en 28 dagen bij Auto lijken vergelijkbare perioden. De laadsimulatie heeft een prominent bedrag. | Toon bij ieder bedrag de periode en vergelijkingsbasis. Eén gedeeld weekdetail voor de laatste zeven dagen, een kalenderweek met datums voor rapportage en een apart benoemde laadproef. Benoem het verschil als ‘€ 3,42 minder in het proefplan’. | Iemand kan de twee bedragen aanwijzen, het verschil verklaren en telt de simulatie, Joulo en het geschatte accuvoordeel niet op. |
| 2 · Hoe kom ik snel bij mijn plan? | Op web bij 390 px staan in Mijn dag acht keuzes en een verversknop vóór de eerste grafiek. Op een breed scherm ontstaat juist veel ruimte tussen de bediening en de grafiek. | Zet de tijdkeuze direct boven het verloop. Geef ‘Energieplan’ een vaste eigen ingang, omdat het geen datum is. Plaats Activiteit, Kansen en weekdetails bij de relevante inhoud. Behoud de bestaande routes. | De eerste relevante meting en de eerstvolgende wijziging zijn zonder zoeken te vinden op een smal scherm. |
| 2 · Kan ik het advies vertrouwen? | De Nederlandstalige Assistent toont drie Engelstalige veelgestelde vragen. De webdemo toont in Mijn dag op hetzelfde moment een meting van ontladen en een advies voor laden op zon. | Lokaliseer vraag én antwoord. Noem de meting ‘Nu gemeten’ en geef een afwijkend advies een eigen tijd en reden. Vervang vaktaal als ‘voorspellingsbewijs’ door ‘We vergelijken nog met je eerste zonnige dagen’. | Taalwissel verandert ook de inhoud. Bij verschil tussen meting en advies kan de bewoner beide aanwijzen en weet die of actie nodig is. |

## Verschillen per scherm

- **Vandaag** · De iOS-demo gebruikt één regel voor de demonstratiemodus en een korte kop. Dat is een rustiger uitgangspunt voor web. Houd op de brede versie de grafiek naast het huis.
- **Mijn dag** · Op het smalle iOS-scherm staat de tijdkeuze meteen onder de titel. Gebruik die volgorde ook op web. De systeemnavigatie mag per apparaat verschillen.
- **Duo** · In boekstand staan tijdlijn en huis naast elkaar, in tafelstand boven elkaar. Bewaar bij een wisseling dezelfde rit en hetzelfde geselecteerde tijdstip. Een gerichte proef met scharnierbeweging blijft nodig.
- **Meldingen** · Een melding over negatieve prijzen opent Vandaag, waar de specifieke prijstijd niet vanzelf geselecteerd is. Toon bij openen het bedoelde tijdvak en een verlopen status zodra het voorbij is.

## Bewijs en grenzen

De browserproef omvatte de vijf hoofdbestemmingen en Mijn huis op 390 en 1280 pixels. De weekkaart en de laadvergelijking zijn aanvullend op meerdere breedtes vanaf 320 pixels gecontroleerd. De iOS Release-tests doorliepen de laadvergelijking in zeven indelingen en het energieplan in vijf, plus Mijn dag, de native laadinstellingen en het weekdetail in smalle, gedeelde en gestapelde vorm. De Duo-simulator opende bij de eerste liggende weektest geen twee kolommen. Die test is geslaagd op een draaibare iPhone-simulator met gesimuleerde schermscheiding. De compacte weektest en de nieuwe instellingenroute zijn ook op de Duo-simulator geslaagd.

De voorbeelden op web en iOS gebruiken verschillende demodagen. Vergelijk de bediening, niet de voorbeeldbedragen. Geen fysieke Duo, echte pushlevering, volledige VoiceOver-proef of externe gebruikerstest in deze ronde.

## Toets vóór de volgende gebundelde release

1. Geef een nieuwe bewoner vijf seconden op Vandaag. Vraag wie de auto laadt en of er actie nodig is. Herhaal met een ontbrekende meting en met een huishouden zonder auto.
2. Laat een bewoner één uur eerder vertrek verkennen en terugkeren. Wissel halverwege van schermstand. Controleer of het echte schema gelijk blijft en of de bewoner dat verwachtte.
3. Vraag naar de kosten van één rit en naar de weekopbrengst. Laat de bewoner benoemen wat is gemeten, verwacht, vergeleken of uitgekeerd.
4. Laat een huisgenoot een uitgevallen koppeling herstellen of bepalen wie dat mag. Herhaal met groot lettertype en VoiceOver. Controleer toetsenbordfocus en de terugweg op web.

Leg per taak vast of die zonder hulp is afgerond en waar iemand aarzelde. Toets de [kwaliteitsdoelen](../roadmap-50-59.md#kwaliteitsdoelen) met bewoners. De schermproef geeft geen uitsluitsel over begrip, dagelijkse terugkeer of betalingsbereidheid.

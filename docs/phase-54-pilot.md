# Fase 54 · Zou je EMS willen houden?

**Voorstel voor een gebruiksproef van twee weken.** Deelnemers houden hun eigen regeling. Voor huizen met Tibber blijft Tibber aan zet. De proef vraagt geen nieuwe rechten voor aansturing. Er is nog niemand benaderd. Er zijn geen betalingen, abonnementen of automatische gebruiksmetingen.

## Wie we willen spreken

Begin klein met zes huishoudens. Zoek twee met een thuisaccu zonder auto, twee met één auto en een laadpaal en twee met beide. Neem een huishouden mee waar een tweede bewoner de installatie niet beheert. Verdeel web en iOS over de groep. Laat deelnemers kiezen welke eigen gegevens ze willen gebruiken. Gebruik anders de demo en markeer dat in het scoreblad. Tel demoresultaten en praktijkresultaten apart.

Vraag vooraf of je taakuitkomsten en een korte samenvatting van feedback mag bewaren. Gebruik voor het prijsgesprek een aparte toestemming. Leg op een privéplek per huishouden één willekeurige code vast. Bewaar geen adressen, autogegevens, screenshots, meldingen, bedragen van de energierekening of toegangsgegevens in het scoreblad. Spreek een verwijderdatum en een contactroute voor stoppen af. Bewaar ingevulde bestanden buiten Git.

## Startgesprek · 20 minuten

Laat het scherm zonder toelichting zien. Begin bij Vandaag. Start de klok als de gegevens zichtbaar zijn. Geef eerst ruimte en noteer hulp pas nadat de deelnemer heeft geantwoord.

| Vraag aan de bewoner | Wanneer is de taak gelukt? |
|---|---|
| Wat gebeurt er thuis en moet je iets doen? | Binnen vijf seconden de juiste situatie en actie noemen. Met een ontbrekende meting mag het antwoord onzeker zijn. |
| Wie bepaalt wanneer de auto oplaadt? | De huidige regelaar correct benoemen en begrijpen dat het EMS-proefplan geen opdracht geeft. |
| We willen morgen eerder weg. Waar pas je dit aan? | De gebruiker weet dat een aangepast EMS-advies de vertrektijd bij Tibber niet wijzigt. Wijzig tijdens de proef geen echt vertrek. |
| Was de auto bij het laatste vertrek op niveau? | De gebruiker vindt de laatste geschikte meting of legt uit waarom het onbekend is. |
| Wat heb je deze week verdiend? | De gebruiker kan een bedrag terugvinden en maakt onderscheid tussen een schatting, een simulatie en een uitbetaling. |
| Wat zou je doen bij een ontbrekende meting? | De gebruiker vindt de passende bron en volgende stap zonder gevoelige gegevens te delen. Oefen storingen alleen in de demo. |

Gebruik bij de laatste taak de [proef voor de eerste week](phase-50-52.md) voor de gekozen installatie. Laat voor een huis zonder auto de drie autovragen leeg. Bij een gevaarlijk misverstand direct corrigeren, de taak stoppen, de oorzaak beschrijven en de gewijzigde uitleg opnieuw laten testen.

## Na zeven dagen · 10 minuten

Vraag eerst zonder de app te openen wanneer iemand uit zichzelf terugkeerde, wat die wilde weten en welke beslissing volgde. Noteer het aantal dagen uit herinnering. Vraag ook waarom iemand de app niet opnieuw opende. Een pushmelding en spontaan terugkomen zijn verschillende aanleidingen.

## Na veertien dagen · 15 minuten

1. Wat zou je missen als EMS morgen verdween? Wat zou je weer via je andere apps doen?
2. Wat kostte je de meeste moeite? Welke ene verbetering zou het verschil maken?
3. Vraag afzonderlijk toestemming voor een hypothetisch prijsgesprek. Bij nee stopt het gesprek.
4. Vraag eerst welk bedrag per maand de deelnemer voor de huidige functies redelijk vindt, inclusief nul. Benoem expliciet dat automatische EMS-autosturing geen onderdeel van dit aanbod is.
5. Toon daarna één vooraf afgewisseld voorbeeldbedrag per huishouden, € 4,99 of € 7,99 per maand. Vraag of de deelnemer voor die prijs zou doorgaan en waarom. Dit zijn onderzoekshypothesen. Er is geen verkoopaanbod en geen betaalstap.

## Hoe we beslissen

Gebruik het [lege scoreblad](phase-54-pilot.csv). Vul per toepasselijke taak 1 in bij zelfstandig succes, 0 bij hulp of mislukking en laat niet-toepasselijke taken leeg. Noteer fouten over regie, vertrekgereedheid en geld afzonderlijk als aantal. Houd de vraag naar prijs los van het oordeel over gebruiksgemak.

- Rapporteer per taak het aantal geslaagde pogingen én de noemer. Doel uit de roadmap is minimaal 90% per taak en geen kritieke misverstanden. Laat ook alle benodigde hulpminuten zien.
- Noteer per type huis wat terugkeer uitlokte en welke problemen tot afhaken leidden. Noteer geen vermeende besparing als reden voor succes zonder een herleidbare berekening.
- Rapporteer aantallen ja, nee en twijfel per prijs en de genoemde redenen. Zes huishoudens zijn voldoende om knelpunten te vinden. Een verkoopprijs of conversiepercentage kun je hiermee nog niet vaststellen.
- Bespreek de uitkomsten voordat je een betaalde proef aanbiedt. Los kritieke misverstanden eerst op. Een echte betaalde proef vraagt een afzonderlijk voorstel en instemming.

## Klaarzetten en lokaal tellen

Lees vooraf de [taakdoorloop vanuit vier perspectieven](design/review-54.md). Voor een oefening met alleen fictieve kwartieren kun je ook het [interactieve energievoorbeeld](phase-60.md) gebruiken. Vraag wat er verandert als de zon wegvalt en waarom de thuisaccu bij een dure avond wordt ontzien. Houd dit extra gesprek apart van de zes taken.

Maak een privékopie van het scoreblad buiten de repository. Gebruik UTF-8, puntkomma’s en één rij per huishouden. Vul bij beide toestemmingsvelden afzonderlijk `1` of `0` in. Laat bij weigering de bijbehorende gegevens leeg. Gebruik `demo` of `praktijk`, een willekeurige unieke code en een toekomstige verwijderdatum als `JJJJ-MM-DD`. Vul voor minuten, dagen en fouten hele aantallen in. Leeg betekent onbekend. Noteer bij een prijsgesprek `ja`, `nee` of `twijfel` en behoud `4,99` of `7,99` als voorbeeldprijs.

Voer vanuit de projectmap uit met de privékopie als invoer.

```sh
python -m scripts.pilot54 < "$HOME/Privé/ems-proef.csv"
```

De uitvoer bevat alleen tellingen per groep. Vrije tekst en zelf genoemde prijzen beoordeel je lokaal. Zonder deelnemende huishoudens is de uitvoer `{}`. Het programma stopt bij een verstreken verwijderdatum van een deelnemer. Verwijder dan de gegevens zelf, ook uit eventuele kopieën. Het programma wijzigt geen bestanden.

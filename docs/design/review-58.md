# EMS onderweg · fase 58

[Probeer het ontwerp](ems-apple.html) met vaste voorbeeldgegevens. Het draait lokaal. Het vraagt geen toegang, verstuurt geen meldingen en schrijft geen instellingen. Kies onderaan op welk scherm het detail moet openen. Web dient als vergelijkingsbeeld voor de informatie in de app. De Apple-oppervlakken en ontgrendeling zijn nagebootst.

## Ontwerpbesluit

Om 07.15 uur wil ik weten of ik voor mijn vertrek van 08.00 uur iets moet doen. De auto stond om 07.14 uur op 72%. Het doel is 80%. De laadsessie is gemeten. Daaruit volgt geen belofte over de eindstand en geen kennis van het Tibber-schema. Bij een losgekoppelde kabel krijgt de handeling voorrang. Na een bevestigde 82% is alleen het accudoel gehaald. Of de hele rit haalbaar is, blijft aan de bestuurder.

Laat de bewoner alleen kiezen of die een doel wil volgen. Stoppen met volgen beëindigt uitsluitend de weergave. Tibber blijft de auto aansturen. Gebruik de eigen illustraties en toon bij afwezigheid van een auto uitsluitend het huis. Een bewoner met leesrechten kan een doel bekijken. Wie toegang tot het huis verliest, krijgt geen details uit de cache.

## Bouwvolgorde na de ontwerpbeoordeling

| Onderdeel | Wat eerst geregeld moet zijn | Acceptatie |
|---|---|---|
| 58.1 · Meting en bestemming | Deel één kleine momentopname per huis en gebruiker. Bewaar meettijd, bron, doel, geldigheid en een verwijzing naar de specifieke rit of het thuisaccudoel. Houd autostand, kabel en laadvermogen apart. | Start koud of warm, controleer sessie en rechten, open het bedoelde object. Bij wijziging eerst uitleg en een keuze. Bij herhaalde tikken, een andere woning of ingetrokken rechten nooit een willekeurige andere rit openen. |
| 58.2 · Widgets | Behoud beide bestaande formaten. Voeg afzonderlijke bestemmingen toe voor woning en auto en een compacte variant op het toegangsscherm. | Labels blijven ook zonder kleur onderscheidbaar. Test grote tekst, Nederlandstalige en Engelstalige labels, VoiceOver, afgeschermde gegevens en verlopen metingen. |
| 58.3 · Live Activity en Dynamic Island | Start in de app op verzoek. Beëindig bij verlopen doel, afmelden of stoppen. Laat de kaart zelfstandig verouderen als updates uitblijven. | Controleer compacte, minimale en uitgebreide weergave op ondersteunde hardware. Bij een oud meetpunt verdwijnt het voortgangsoordeel. Geen afhankelijkheid van een periodieke widgetverversing voor live gegevens. |
| 58.4 · Siri en Opdrachten | Twee leesvragen over thuisaccu en vertrekdoel. Antwoord met bronmeting of hersteladvies. | Controleer toegang vóór spreken, ook bij delen van een apparaat. Siri herhaalt geen oude stand als actuele waarde. |
| 58.5 · Watch | Gebruik dezelfde meting en bestemming op de pols. Controleer de route via een gekoppelde iPhone en het gedrag wanneer de telefoon wegvalt. | Test op een echte Watch, ook offline, bij verwijderen van de koppeling en na wisselen van huis. |
| 58.6 · Meldingen | Hergebruik meldingsvoorkeuren, daglimiet en bestaande ontdubbeling. Open het juiste doel. Laat een herinnering één keer tien minuten uitstellen. | Controleer opnieuw vóór verzenden. Annuleer bij aansluiten, doelwijziging, verlopen vertrek, ontbrekende rechten en ongedaan maken. Geen actie die de lader bedient. |

### Technische aandachtspunten in v0.41.0

- De [widget](../../ios/EMSControl/Sources/EMSWidget/EMSWidgetBundle.swift) heeft twee beginschermformaten. De [provider](../../ios/EMSControl/Sources/EMSWidget/EMSTimelineProvider.swift) vult bij ophalen `asOf` met de huidige tijd. Haal de meettijd van de bron uit de gegevens. De 20 minuten tot een gevraagde widgetverversing verschillen van de 15 minuten die [de voertuigmonitor](../../ems/vehicles.py) voor een autostand aanhoudt. Toon bij ontbrekende, toekomstige of verlopen bronmeting geen actueel percentage. Test die grens met een stilstaande bron en succesvolle API-antwoorden.
- [AppShellView](../../ios/EMSControl/Sources/EMSControlApp/AppShellView.swift) opent via de widget alleen home als er al een snapshot is. De [meldingsrouter](../../ios/EMSControl/Sources/EMSControlApp/NotificationRouter.swift) kiest voor een stekkermelding het tabblad Auto. Bewaar de bestemming tot de sessie en de rit geladen zijn. Toon een uitleg als de rit verdwenen is. Laat een link nooit zelf een wijziging uitvoeren.
- Voor het native ontwerp gelden aparte verificaties voor [gevoelige widgetinhoud](https://developer.apple.com/documentation/widgetkit/creating-a-widget-extension), [Live Activities](https://developer.apple.com/documentation/activitykit/displaying-live-data-with-live-activities), [lokale authenticatie voor App Intents](https://developer.apple.com/documentation/appintents/intentauthenticationpolicy/requireslocaldeviceauthentication) en [meldingsacties met authenticatie](https://developer.apple.com/documentation/usernotifications/unnotificationactionoptions/authenticationrequired). Toets per oppervlak wat iOS werkelijk kan afschermen. Kies bij twijfel een neutrale tekst. Deel geen ruwe voertuig-ID, adres of toegangsgegevens in links of meldtekst.

## UI/UX-review en taakdoorloop als bewoner

| Taak en perspectief | Gevonden risico | Aanpassing en hertest |
|---|---|---|
| UI/UX · de twee widgets vergelijken | Onderwerp en meettijd liepen op kleine kaarten over meerdere regels. | Compacte tijd en aparte ruimte voor de illustratie. De middelgrote kaart noemt ook het doel. |
| UI/UX · smal venster en schermlezer | De keuzelijst bij ingetrokken toegang liep uit in WebKit. De toegankelijke naam van de vergrendelknop week af van de zichtbare naam. | Smalle keuzelijsten staan onder elkaar. De knop noemt de volgende actie. Beide proeven opnieuw doorlopen. |
| Bewoner · haast bij vertrek | Een tweede Siri-vraag kon een oude stand laten verspringen naar een verse meting. | Wisselen van vraag behoudt de oude meettijd 05.10 uur. Alleen expliciet gesimuleerd herstel brengt een nieuwe meting. |
| Bewoner · andere vertrektijd | Na het openen van de vervangende rit kon de kaart weer 08.00 uur tonen. | De vervallen rit vraagt om bevestiging. Na teruggaan blijft het nieuwe tijdstip 08.30 uur staan. |
| Bewoner · privacy | Wie meekijkt kan metingen of afwezigheid afleiden. | Vergrendelen verbergt het detail in het voorbeeld. Toegang intrekken toont alleen herstel. De situatiekiezer buiten het toestel is een ontwerpbediening. |
| Bewoner · huis zonder auto | Een knop voor een stekkervoorbeeld leidde alsnog naar een auto. | De autoroute is hier verwijderd. Alle zeven ingangen opnieuw doorlopen. |

De taakdoorloop is door de ontwerper gedaan. Er zijn geen deelnemers geobserveerd. Laat een bewoner vóór een echte proef uitleggen wat stoppen met volgen doet, wie het laden regelt en of een meting van 05.10 uur iets bewijst over vertrek om 08.00 uur.

## Herhaalbare controles

Voer na installatie van de frontendafhankelijkheden en de twee Playwright-browsers vanuit de projectmap op afroep uit.

```sh
node docs/design/check-apple.cjs
node docs/design/check-apple.cjs --webkit
```

Beide browsers doorliepen 573 controles per breedte en tekstgrootte bij 320, 390, 736 en 980 pixels en twee tekstgroottes. Dit omvat herhaalde toestanden. De gecontroleerde elementen liepen horizontaal niet uit. De zeven ingangen in het voorbeeld met een ladende auto gaven in licht en donker geen bevindingen voor de geselecteerde automatische axe-regels. De proef controleert onder meer tijden, routes, vergrendeling en een huishouden zonder auto. Native schermformaten, VoiceOver, echte notificaties, achtergrondverversing, Engelstalige teksten en toegang op fysieke toestellen blijven te toetsen bij de bouw.

## Native implementatie en beoordeling

- De doelkaart opent vanuit Auto en Mijn dag. Een link bevat een installatiegebonden verwijzing. De app vergelijkt de actuele rit of het thuisaccudoel vóór weergave. Een nieuw doel bekijken vraagt bij een gewijzigde verwijzing een aparte tik. De gebruiker kan ook sluiten.
- Het toegangsscherm, Siri en de Watch gebruiken de meettijd van de bron. Kabel, accustand en doel verlopen onafhankelijk. Widgets op het thuisnetwerk gebruiken de bestaande widgettoegang. Siri en Watch gebruiken de route van de telefoon. De Watch bewaart geen aanmeldgegevens.
- Volgen start in de app. Live activiteiten ontvangen lokale updates als de app ververst. Bij uitblijvende updates veroudert de kaart zelfstandig. iOS bepaalt wanneer een activiteit verdwijnt. De kaart kan in de achtergrond geen continue meetstroom beloven.
- Een kabelmelding met bevestigde losse kabel kan één keer worden uitgesteld. Op de eerstvolgende controle vanaf tien minuten moeten doel, kabel, registratie en meldingsvoorkeuren nog kloppen. Zonder betrouwbare stekkermeting, bij een veranderd plan of na herstart van EMS vervalt het verzoek. Ook bij een lange onderbreking in de controles vervalt het. Ongedaan maken kan in de geopende kaart. Het verzoek is gebonden aan de ontvangende telefoon en geeft geen laadrechten.

| Beoordeling | Bevinding en aanpassing |
|---|---|
| UI en toegankelijkheid | Een actuele ophaaltijd kan een oude meting vers laten lijken. Toon de brontijd. De schermlezer noemt het onderwerp en de meetstatus. Bij een verlopen stand valt het percentage weg. |
| Bewoner op weg naar de auto | Bij een ongekoppelde telefoon kon de Watch te lang blijven laden. Na een time-out toont de app een herstelactie. Een verloren bevestiging voor een herinnering wordt als onzeker getoond. |
| Navigatie | Release-tests openen en sluiten beide doelen vanuit Auto en Mijn dag in de standaardindeling, met verschoven scheiding, tafelstand, smal venster en platte weergave. Demo geeft geen volgknop. De brede koude start is apart getoetst op de 16 Pro Max. |

Dit is een taakdoorloop en simulatortest. Voor distributie zijn nog praktijkproeven nodig met fysieke Watch en iPhone, Siri in beide talen, VoiceOver, afgeschermde meldingen, dynamische tekst, echte APNs-bezorging en veroudering van een Live activiteit op het toegangsscherm.

### Regressieproef op een gekoppelde Watch-simulator

Koppel een Watch-simulator aan een aparte iPhone-simulator. Installeer op beide de Release-app en start EMS op de iPhone zonder verbonden huis. Start de Watch-app en wacht op het antwoord van de iPhone. Controleer dat de herstelknop verschijnt en dat de app na twintig seconden nog draait. Herhaal met de telefoon onbereikbaar. Deze proef vond een crash bij het binnengaan van de antwoordfunctie op de wachtrij van WatchConnectivity. Beide antwoordfuncties mogen op de achtergrond starten en geven het resultaat door aan de hoofdthread. Na de reparatie bleef het proces bij de eerste proef actief en was de herstelknop zichtbaar.

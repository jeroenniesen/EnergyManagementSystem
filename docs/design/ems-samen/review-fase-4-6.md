# EMS op web en iOS · fasen 4 tot en met 6

Code-review van 14 december 2026. De controle omvatte de wijzigingen in de server, de webinterface, de iOS-app en de bijbehorende tests. Dit is een eigen review van de implementatie.

## Wat de bewoner kan doen

| Fase | Gebruik | Grenzen |
| --- | --- | --- |
| 4 · Inzichten | Bekijk de besparing na batterijslijtage ten opzichte van dezelfde woning zonder batterij. Selecteer in een meerdaagse grafiek een dag om het bedrag te lezen. Bekijk de energiestromen en de indicatie voor de lopende maand of het lopende jaar. | De server trekt het daggemiddelde door naar de hele periode vanaf drie bruikbare dagen voor de maand of dertig voor het jaar. Seizoenen, toekomstige prijzen en weersveranderingen zijn hierin niet verwerkt. |
| 5 · Auto | Vergelijk verwachting en laaddoel, bekijk het advies voor 48 uur en de geplande kosten. Bekijk en bevestig een eenmalige vertrektijd of herstel het weekschema. Web en iOS delen één rit. | De webeditor werkt voor morgen als die dag aanstaat en er geen eenmalige rit op een andere datum is. De bestaande iOS-editor ondersteunt zeven dagen en een eigen laaddoel. Een wijziging vraagt om bedieningsrechten en een actueel laadniveau. Het advies start de laadpaal niet. Het zonpercentage telt geplande laadkwartieren met verwacht overschot. De werkelijk geladen zonnestroom kan afwijken. |
| 6 · Activiteit | Bekijk maximaal vijf aanstaande laad- en batterijmomenten. Doorzoek geladen gebeurtenissen, filter op categorie en open technische details. | Alleen een door EMS vastgelegde uitvoering krijgt die status. Een plan of uitgestelde opdracht bewijst geen uitvoering. De bestaande toegangsfilters blijven van toepassing. |

## Bevindingen en oplossingen

| Risico | Aanpassing en controle |
| --- | --- |
| Een onvolledige rapportregel zonder datum kon een fout veroorzaken. | De [rapportservice](../../../ems/application/services/report.py) houdt ongedateerde regels buiten de indicatie en behoudt de bestaande totalen. Alleen afgesloten dagen binnen de periode tellen mee, met minstens 95% meetdekking, 99,9% prijsdekking en definitieve gegevens. |
| Afronden per laadkwartier kon het eindbedrag enkele centen vertekenen. | De [laadplanner](../../../ems/ev_planner.py) telt de ongeronde bijdragen tot vertrek op en rondt het resultaat af. Een ontbrekend tarief levert bij een openstaande laadbehoefte geen fictief nultarief op. |
| Een vervroegd vertrek kon later op dezelfde dag terugkomen of de volgende wekelijkse afspraak verdringen. | De [datumuitzondering](../../../ems/departure.py) vervangt alleen de betreffende dag in de tijdzone van de woning. Een dubbelzinnige of ontbrekende minuut bij de klokwissel wordt geweigerd. |
| Een verouderd voorstel kon een recentere wijziging overschrijven. | De [API](../../../ems/web/routes/car.py) berekent het plan bij bevestiging opnieuw. Web controleert ook of het getoonde voorstel nog geldig is. De [opslag](../../../ems/storage/history.py) verifieert de revisie bij het schrijven. Ook herstellen verhoogt de revisie. Tests dekken conflicterende bevestigingen, opnieuw opstarten, herstel en leesrechten. |
| Een toekomstige of onbevestigde actie kon de indruk wekken dat deze al was uitgevoerd. | De [tijdlijn](../../../ems/activity.py) toont plannen apart en gebruikt de geregistreerde uitkomst. Bij onvoldoende informatie blijft de status neutraal. |

De [backendtests](../../../ems/tests/test_resident_views.py), [browsertests](../../../ems/web/frontend/e2e/resident.spec.ts) en [iOS-interfacetests](../../../ios/EMSControl/Tests/EMSControlUITests/DemoModeUITests.swift) leggen de belangrijkste scenario’s vast.

## Samenwerking met de bestaande app

De webeditor gebruikt `POST /api/car/departure` voor een lokale tijd in de tijdzone van de woning. De iOS-editor behoudt `/api/car/next-trip` voor een tijdstip en eigen doel. Beide werken op dezelfde rij in `car_next_trip`. Een aparte revisie blijft bestaan na herstel van het weekschema. Bij een conflict retourneert de server HTTP 409. Oudere iOS-versies zonder revisie kunnen blijven schrijven. Ze verhogen de revisie, maar detecteren zelf geen verouderd voorstel.

De app en webinterface vragen de aanstaande acties op met `GET /api/audit?timeline=true`. Een fout bij het ophalen van de plannen mag de bestaande geschiedenis niet verbergen.

## Voor ingebruikname

Werk eerst de server bij voor de nieuwe velden en de opslag van datumuitzonderingen. De bestaande financiële vergelijkingen zijn behouden. Afzonderlijke gerealiseerde handelswinst en besparing door slim autoladen zijn niet als extra opbrengst meegerekend.

De webdemo en de iOS-demo gebruiken verschillende voorbeeldgegevens. Controleer op een testinstallatie met dezelfde woning en tijdzone de bedragen, het vertrek rond middernacht en de activiteiten op beide apparaten. Bevestig een voorstel op het ene apparaat en controleer dat het andere apparaat een verouderd voorstel weigert. Herstel vervolgens het weekschema. Gebruik hiervoor een testaccount met bedieningsrechten. De iOS-demo zelf is alleen-lezen.

# Updates en herstel op de Mac mini

## Voor bewoners

Open op het web **Instellingen → Systeem**. Op de iPhone en Duo vind je **Updates en herstel** onder **Instellingen → Systeem → Beheer**. De functie beheert de lokale EMS Core. Een update van iOS, Docker Desktop, macOS of de Supervisor zelf gaat via het betreffende platform.

* **Lokaal geïnstalleerd** betekent dat de gewone installatie nog actief is. Blijf de bestaande updateprocedure gebruiken. Een geslaagde [migratieproef](mac-mini-migratieproef.md) laat productie ongemoeid.
* **Wachten op de Mini** betekent dat er geen recente bevestiging van de Supervisor is. Controleer de lokale service en Docker Desktop. Als de softwarepagina zelf ontbreekt, controleer de versie en je toegangsrechten.
* **Updatebron instellen** vraagt om een lokale beheerder. De proef levert geen productiekanaal of vertrouwde sleutels mee.
* **Update bekijken** toont de aangeboden versie en de eventueel ondertekende toelichting. Kies **Nu bijwerken** en bevestig, of kies **Inplannen** binnen 30 dagen. De tijdzone van het huis staat bij de keuze. Kies bij een dubbel uur een ander tijdstip.
* De Mini bevestigt het verzoek. Controleer de geplande tijd. Je kunt deze nog wijzigen of annuleren tot de wissel is gestart. Na een gemist venster van 30 minuten of een veranderd aanbod moet je opnieuw kiezen. Een verzoekbevestiging zegt alleen dat de Mini de opdracht heeft verwerkt.
* Alleen een lokale beheerder of een lokaal verbonden, uitdrukkelijk voor volledig beheer goedgekeurde beheerderstelefoon kan softwarebeheer aanvragen. Via de relay kan die telefoon de status lezen. De meldingskeuze geldt voor de installatie. Push volgt de bestaande meldingsrechten en afleverregels.
* Bij actieve thuisaccuregeling gaat de wissel niet door. EMS schakelt niet zelfstandig naar **Alleen meekijken**. Laat de regeling actief als het nachtplan nodig is. De instellingen voor Tibber en Elke nacht vol blijven bewaard. Tijdens onderbrekingen registreert EMS geen nieuwe metingen.

## Herstel beoordelen

Bekijk het laatste bevestigde tijdstip, de laatste opgeslagen meting en de gebeurtenissen. EMS toont de meest recente tussenpoos van meer dan anderhalf meetinterval binnen de laatste 288 metingen. Die periode bewijst op zichzelf geen stroomuitval. De historie krijgt geen verzonnen tussenwaarden. De back-upstatus betreft de reguliere back-uptaak van het huidige proces. De vorige gegevenskopie is de gestopte generatie bij een wissel.

Controleer bij onbereikbaarheid eerst het netwerk. Controleer na stroomuitval op de Mini de gebruikerssessie, Docker Desktop en de lokale Supervisor. De app kan zonder verbinding alleen eerder opgehaalde informatie tonen zolang de pagina open is. Controleer na terugkeer zowel de draaiende versie als een nieuwe meting. Een bereikbare webpagina alleen bevestigt geen hervatting van de accuregeling.

Bij de startlimiet of twijfel over de actuele generatie gebruik je de [lokale herstelpagina](container-recovery.md). Start geen tweede installatie. Vóór de definitieve wissel kan de Supervisor na een mislukte proef terugkeren. Na de definitieve wissel blijven de nieuwe gegevens en toegangsrechten leidend. Stel deze eerst veilig en onderzoek de oorzaak lokaal.

## Eenmalige inrichting voor beheerders

Gebruik een beoordeelde versie van **zowel** de Supervisor als Core met paneelondersteuning. De proef van fase 77 op v0.50.0 en een oude Supervisor hebben deze functies nog niet. Volg eerst de [migratiehandleiding](mac-mini-migratie.md). Houd rekening met de observatieperiode en de onderbreking van thuisaccuregeling bij de echte migratie.

Gebruik voor een proef een afzonderlijke installatie met de [ondertekende testcatalogus](container-updates.md). Activeer geen testbron op productie. Voeg desgewenst bij de eerste lokale inschrijving met een gecontroleerde bron en een onafhankelijk geverifieerd vertrouwensanker de optie `--app-updates` toe aan `container trust`. Zorg dat de beheerder de geïnstalleerde Supervisor weer start na de inschrijving. Voor een reeds ingeschreven installatie kan dezelfde lokale gebruiker de toestemming apart aanpassen.

```sh
python3 -m ems.supervisor container app-updates enable
python3 -m ems.supervisor container status
```

Met `python3 -m ems.supervisor container app-updates disable` blokkeer je nieuwe beheeropdrachten uit Core. Annuleer een al goedgekeurde planning afzonderlijk vóór de wissel met `python3 -m ems.supervisor container cancel`. Controleer daarna opnieuw de status. De host behoudt de bevoegdheid om de bron te kiezen en het vertrouwen te beheren.

### Vertrouwensgrens

De host deelt via een vast hulpprogramma in de beheerde container een beperkte momentopname en leest één begrensd antwoord. Core krijgt geen Docker-socket, hostpad, commando of privésleutel. Met toestemming vertrouwt de host Core voor de authenticatie en toestemming van de gebruiker. Een gecompromitteerde Core kan dan een aangeboden ondertekende versie aanvragen of annuleren. Laat de toestemming uit als de operator elke handeling zelf moet goedkeuren.

De host controleert de inschrijving, toestemming, leeftijd, revisie, volgnummer, actuele generatie en ondertekende gegevens. Een versieverzoek en ontvangstbewijs worden samen vastgelegd. De oude Core kan de onderbreking vlak vóór de wissel weigeren. De proefstart werkt op een offline kopie en controleert de beschikbare ruimte en integriteit. De oude generatie blijft apart staan. De nieuwe versie mag pas als geïnstalleerd worden getoond nadat de Supervisor haar gereed heeft gezien.

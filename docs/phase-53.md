# Fase 53 · Wanneer helpt een ander laadplan?

Tibber blijft de ingestelde regelaar. De nieuwe vergelijking leest opgeslagen resultaten. Het interactieve ontwerp werkt volledig offline. In deze fase gebruiken we één auto en één laadpaal. Er is geen nieuwe bevoegdheid om te laden, een laadlimiet te schrijven of een andere regelaar uit te zetten.

## 53.1 · Werkelijke ritten beoordelen

**Auto → Meetgegevens → Wat als EMS had geladen?** verschijnt voor een gebruiker met bedieningsrechten zodra het profiel ritten bevat. Het controleert de afgelopen 28 dagen voor de huidige installatie. De teller voor het laadprofiel blijft apart. De bestaande drempels van vijf bruikbare metingen en tien vergelijkbare vertrekken geven alleen aan wanneer evaluatie zinvol is.

- Per vertrek telt de laatste automatische accustand uit de laatste vijftien minuten tot en met het vertrekmoment. Toon doel bevestigd, laatste meting onder doel en onbekend apart. Een lage stand enkele minuten vóór vertrek bewijst geen gemist vertrek. Een late melding bewijst geen tijdige lading.
- Alleen een geldige, vooraf opgeslagen vergelijking met bevestigde stand en beide bedragen telt voor de kosten. Gebruik de bestaande prijsberekening van het huis bij een gelijkgetrokken laadvolume. Trek de totale geschatte kosten van het EMS-plan af van de geschatte kosten bij het gemeten laadpatroon. Toon ook hoeveel keer het proefplan duurder uitviel. ERE en een eventuele Joulo-uitbetaling blijven apart.
- Beoordeel meetgaten, gewijzigde planning, netgrens, afwijkend volume, thuisaccu, prijzen en ontbrekende doelbevestiging apart. De instelling Slim laden via Tibber is een verklaring van de bewoner. Het gemeten laadpatroon onthult het schema van Tibber niet.

### Opdracht voor de beheerder van de Mac mini

Gebruik uitsluitend de bestaande, geautoriseerde lokale beheersessie. Doe één GET op `/api/car/plan`. Alleen het bestaande veld `parallel` is nodig. Geef bij geen toegang alleen de status terug. Wijzig geen instellingen, tokens, database of LaunchAgent. Gebruik geen apparaat-API.

Op v0.40.0 kan het losse bestand [charging_review.py](../ems/charging_review.py) met de standaardbibliotheek draaien. Voer de JSON van de lokale GET via standaardin aan `python3 charging_review.py`. Laat de respons in het geheugen. Bewaar en deel geen ruwe respons, sessietijden, kentekens, adressen, tokens of laadpaalgegevens. In de nieuwe versie staat dezelfde uitkomst in `parallel.profile.evaluation`.

Deel alleen de geaggregeerde uitkomst en de statuscodes van de installatiecheck per onderdeel. Controleer of confirmed + below + unknown gelijk is aan compared + alle uitsluitingen. Waarden in cents zijn eurocenten. Bij nul vergelijkingen ontbreken de geldbedragen. Geen vertrekrecords zegt niets over het aantal fysiek geladen sessies.

## 53.2 · Installatiecheck en betrouwbaarheid

Gebruik de bestaande installatiecheck in Auto. Controleer de automatische accustand, de aparte autometer, de laadpaal, de lokale lastverdeling en de administratie. Een limiet die nog nooit is waargenomen telt niet als bewijs dat begrenzing goed werkt. Onderzoek een normale nacht, zonoverschot, gelijktijdige vraag van de thuisaccu, eerdere vertrektijd en meetuitval. Leg per situatie vast wat ontbrak. Hanteer geen succespercentage zonder noemer en vul ontbrekende ritten niet achteraf in.

### Registratie bij aansluiten

De bestaande laadpaalmonitor leest normaal om de 30 seconden. Bij de eerste bruikbare meting van een aangesloten, wachtende auto vraagt hij de achtergrondtaak direct om een berekening. Ook een verse automatische accustand kan die berekening starten. De normale controle om de vijf minuten blijft bestaan. Het huisarchief behoudt zijn eigen ritme. De autopagina hoeft niet open te staan.

- De monitor moet eerst een losgekoppelde auto met betrouwbare tellerstand hebben gezien. Als EMS pas na het aansluiten start, kan een stilstaande laadpaal ook een pauze aangeven. Dan wacht de vergelijking op de volgende aansluiting. Een al vastgelegd plan kan via het bestaande herstelpad worden hervat.
- Als het laden al begon tussen twee metingen, kan de sessie buiten de vergelijking vallen. De actuele status staat bovenaan Auto en in de installatiecheck. Bij een gemiste start onthoudt EMS de laatst waargenomen belemmering voor die aansluiting maximaal 24 uur in het geheugen. Een succesvolle registratie, vervangen monitor of herstart beëindigt die melding. Oude sessies worden niet achteraf ingevuld.
- Meetgegevens toont afzonderlijk het aantal vergelijkbare vertrekken en het aantal bruikbare profielmetingen. Het aantal fysieke laadbeurten kan hoger zijn. De installatiecheck gebruikt dezelfde drempels. De kostendetails daar blijven beperkt tot de laatste drie geldige vergelijkingen van deze installatie binnen het meetvenster.
- Bij een onbekende laadgroep vraagt de installatiecheck om de stroom per fase in Mijn huis te controleren. Die melding verhindert de vergelijking op zichzelf niet. Tibber blijft verantwoordelijk voor het laden en de laadpaal bewaakt de lokale vermogensgrenzen.

Controleer na de gebundelde update bij een gewone rit de volgorde **Wachten op aansluiten → Auto aangesloten → Proefplan vastgelegd → Terugblik**. Het tussenbericht kan zo kort zichtbaar zijn dat je direct de bevestiging ziet. Laat Tibber en de kabel ongemoeid als EMS de start heeft gemist.

## 53.3 · Laadpaal en Joulo

Behoud de uitleesadapter, de instelling van de lokale begrenzing, de backoffice en de sessieautorisatie. Vraag vóór een toekomstige schrijftest bevestiging van de beheerder over lokale sturing, vrijgave en ondersteuning van de gebruikte firmware. Vergelijk bij een afgeronde sessie de teller van de laadpaal, de autometer en de registratie bij Joulo. Controleer bij een onderbreking ook op dubbele registratie. Zonder bevestiging blijft de proef alleen-lezen. Zie [Joulo en de Peblar](fase-39-joulo.md).

## 53.4 en 53.5 · Keuze van laadmoment en gezamenlijke planning

Genereer het interactieve ontwerp vanuit de projectmap met de projectomgeving.

```sh
python -m scripts.charging_demo > /tmp/ems-laadweek.html
```

Open dat bestand lokaal. Vergelijk nul, twee en vijf zonnige dagen met de voorkeuren **Laagste kosten** en **Meeste eigen zon**. Selecteer een laadblok om de accustand en het tijdstip na die stap te zien. Je kunt tussen acht schermstanden wisselen zonder je scenario kwijt te raken.

Dit is een synthetische zomerweek uit `ems.shadow_sim.summer_trip` voor een voorbeeldauto van 60 kWh. Beide varianten draaien door dezelfde gezamenlijke planner met dezelfde invoer. De thuisaccu krijgt 1,5 kWh en de auto vertrekt zaterdag om 07.00 uur met als doel 80%. De ene berekening minimaliseert de kosten en de andere de netafname. De tarieven, vermogens en toegestane fasen uit dit voorbeeld zijn geen gegevens van de eigen installatie.

| Zonnige dagen | Voorkeur | Eigen zon voor auto | Kosten huis incl. auto |
|---|---|---:|---:|
| 0 | Beide | 0 kWh | € 19,73 |
| 2 | Laagste kosten | 0 kWh | € 18,19 |
| 2 | Meeste eigen zon | 6,75 kWh | € 18,53 |
| 5 | Beide | 16,875 kWh | € 15,83 |

Met twee zonnige dagen gebruikt de tweede variant één fase. Het resterende netladen begint eerder en raakt duurdere uren. Een voorkeur voor eigen zon kost hier € 0,34 extra. Dit vergelijkt twee simulaties, zonder uitspraak over een besparing ten opzichte van Tibber.

## 53.6 · Overstap en terugkeer oefenen

In **Overstap oefenen** blijft de proef geblokkeerd bij een andere actieve regelaar, ontbrekende meting, onbevestigde begrenzing of ontbrekende controle van Joulo. Kies de situatie met geslaagde controles om een fictieve overdracht en verbindingsuitval te doorlopen. Bij onbekende status mag er geen tweede regelaar starten. De oefening simuleert herstel, bevestigde vrijgave en daarna pas hervatting door de vorige regelaar.

Een echte overstap vraagt afzonderlijke toestemming en bewijs op de installatie. Controleer eerst lokaal onder toezicht onder meer wat er bij stroomuitval, netwerkverlies, een herstart, verlopen toestemming en een blijvende stroomlimiet gebeurt. Een verlopen timer is geen bevestiging van vrijgave. Verifieer de uiteindelijke toestand bij de laadpaal en de regelaar. Een huis zonder auto, laadpaal of actieve proef behoudt de bestaande thuisaccuplanning.

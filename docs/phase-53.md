# Fase 53 · Wanneer helpt een ander laadplan?

Tibber blijft de ingestelde regelaar. De nieuwe vergelijking leest opgeslagen resultaten. Het interactieve ontwerp werkt volledig offline. In deze fase gebruiken we één auto en één laadpaal. Er is geen nieuwe bevoegdheid om te laden, een laadlimiet te schrijven of een andere regelaar uit te zetten.

## 53.1 · Werkelijke ritten beoordelen

**Auto → Meetgegevens → Wat als EMS had geladen?** verschijnt voor een gebruiker met bedieningsrechten zodra het profiel ritten bevat. Het controleert de afgelopen 28 dagen voor de huidige installatie. De teller voor het laadprofiel blijft apart. De bestaande drempels van vijf bruikbare metingen en tien vergelijkbare vertrekken geven alleen aan wanneer evaluatie zinvol is.

- Per vertrek telt de laatste automatische accustand uit de laatste vijftien minuten tot en met het vertrekmoment. Toon doel bevestigd, laatste meting onder doel en onbekend apart. Een lage stand enkele minuten vóór vertrek bewijst geen gemist vertrek. Een late melding bewijst geen tijdige lading.
- Alleen een geldige, vooraf opgeslagen vergelijking met bevestigde stand en beide bedragen telt voor de kosten. Gebruik de bestaande prijsberekening van het huis bij een gelijkgetrokken laadvolume. Trek de totale geschatte kosten van het EMS-plan af van de geschatte kosten bij het gemeten laadpatroon. Toon ook hoeveel keer het proefplan duurder uitviel. ERE en een eventuele Joulo-uitbetaling blijven apart.
- Beoordeel meetgaten, gewijzigde planning, netgrens, afwijkend volume, thuisaccu, prijzen en ontbrekende doelbevestiging apart. De instelling Slim laden via Tibber is een verklaring van de bewoner. Het gemeten laadpatroon onthult het schema van Tibber niet.

### Opdracht voor de beheerder van de Mac mini

Kopieer dit bericht naar de lokale agent. De agent heeft geen voorkennis van de roadmap nodig.

> Controleer of EMS vóór de laadstart een proefplan vastlegt en hoeveel vertrekken bruikbaar zijn om dat plan met het gemeten laden te vergelijken. Tibber blijft het laden regelen.
>
> Gebruik uitsluitend een bestaande aangemelde lokale beheersessie. Ontbreekt die, meld dan alleen dat er geen beheersessie beschikbaar is en stop. Doe anders één GET op `/api/car/plan`. Geef bij een fout alleen de HTTP-status terug. Zoek geen tokens op, benader geen apparaten, herstart niets en wijzig niets.
>
> Geef bij succes alleen de volgende gegevens terug.
>
> - De geïnstalleerde EMS-versie, `parallel.declared`, `parallel.tracking`, `parallel.capture.code` en `parallel.capture.missed_code`.
> - Uit `parallel.profile` alleen `days`, `scope_known`, `sessions`, `departures`, `samples`, `minimum`, `comparable`, `review_minimum`, `learned` en `review`. Vermeld ook de totalen in `evaluation` met uitsluitredenen en eurocenten.
> - Uit `installation_check.items` per onderdeel alleen `id` en `status`.
>
> Geef ontbrekende velden aan als onbekend. Bewaar en deel geen ruwe respons, tijdstippen, sessiedetails, kentekens, adressen, apparaatnamen, identificatienummers of geheimen.

### Lokale nacontrole van de laadproef

Gebruik voor een uitgebreidere controle op dezelfde respons de huidige versie van [charging_review.py](../ems/charging_review.py) met `.venv/bin/python ems/charging_review.py --audit`. Het script leest dezelfde JSON via standaardin, maakt geen verbinding en bewaart geen gegevens. De gewone opdracht zonder optie geeft de geaggregeerde evaluatie en werkt ook met een respons uit v0.40.0. Controleer of `confirmed + below + unknown` gelijk is aan `compared` plus alle uitsluitingen. Bij 401 of 403 stopt de controle. Deel uitsluitend de HTTP-status. Geef geen inloggegevens door.

- `profile: null` betekent dat er geen profiel beschikbaar is. Bij `scope_known: false` kan EMS de installatie niet herkennen. Controleer dan eerst de koppelingen. Bij een oudere versie kan deze status ontbreken.
- `sessions` telt volledige laadbeurten uit het laadpaalarchief. `departures` telt alleen vastgelegde vertrekken van deze installatie binnen 28 dagen. Kijk bij laadbeurten zonder vertrek naar `capture.code` en, indien aanwezig, `missed_code` voor de laatste gemiste start. Een nieuwe aansluiting en een vastgelegd plan zijn afzonderlijke gebeurtenissen.
- `samples_needed` en `comparisons_needed` geven aan hoeveel bewijs nog ontbreekt. `consistent: false` signaleert dat de opgeslagen tellingen of kosten afwijken van de lokale herberekening. Los het verschil eerst op. Bij een eerdere versie of een ontbrekende evaluatie blijft de controle onbekend. Een herberekening kan lager uitvallen doordat oudere profielen ook ritten zonder geldige tijdstippen meetelden. EMS bewaart de oude ritten en gebruikt weer de ingestelde waarden als minder dan vijf profielmetingen overblijven. `enough_for_review` zegt uitsluitend iets over de hoeveelheid bewijs.
- `difference_cents` is de schatting voor het gemeten patroon min de simulatie, in eurocenten. Positief betekent lagere geschatte kosten met het proefplan. Bij nul vergelijkingen blijft het verschil onbekend. `equal` telt gelijke bedragen. Beoordeel daarnaast de zes installatieonderdelen afzonderlijk. Een onbekende status blijft leeg.

Tibber blijft het laden regelen. De controle verleent geen toestemming voor een overstap en stuurt geen opdrachten naar de auto, laadpaal of thuisaccu.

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

### Ontwerpreview v0.44.0 · Auto → Terugblik

| Taak | Waarneming en risico | Aanpassing | Controle |
|---|---|---|---|
| Van weekoverzicht naar vertrek | Een eerdere bevestiging zegt weinig over de laatste accustand. | Behoud de gebeurtenis en gebruik dezelfde laatste tijdige meting voor de week en de proef. | Geautomatiseerde tests voor web, Swift en backend met ontbrekende, lage en tijdige metingen. |
| De uitkomst begrijpen | Een bedrag kan lijken op een gerealiseerde besparing. | Benoem Tibber als regelaar en toon periode, simulatie, gelijk laadvolume en uitsluitingen. | Browser en zeven simulatorstanden met testgegevens. Kosten en export geopend op telefoon en in boekstand. |
| Zelf narekenen | Een ontbrekend kwartier of mislukte download kan voor een nulbedrag worden aangezien. | Eén ZIP met leeswijzer, lege velden, aantal kwartieren en een herhaalbare download. | Webtest met geweigerde download en herstel. Bedragen uit testgegevens nagerekend. |

Nog te toetsen bij gebruik thuis zijn de uitleg aan bewoners, het bewaren via Bestanden op een fysiek toestel en de vergelijking met eigen laadsessies. Er waren geen deelnemers aan deze technische controle.

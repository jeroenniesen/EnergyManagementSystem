# Fase 61 · Wat is nu handig?

EMS rekent mee. De vertrektijd in het proefplan wijzigt niets bij Tibber. De laadpaal bewaakt zijn eigen grenzen. Deze fase stuurt geen commando naar voertuig of laadpaal.

## Vandaag en Mijn dag

- **61.1** · De bestaande vertrekregel geeft aan of de kabel aandacht vraagt, er te weinig laadtijd lijkt of de laadpaal begrenst. Bij minstens 1 kWh mogelijke zon in het volledige proefplan kan de auto aangesloten blijven. De melding doet geen voorspelling over het daadwerkelijke Tibber-schema. Het dagoverzicht kan bij minstens 1 kW gemeten teruglevering en opwek een apparaat aanraden. Ontladen van de thuisaccu en ontbrekende vermogensmetingen sluiten die tip uit.
- **61.2** · Bij twee berekeningen voor hetzelfde vertrek en doel binnen tien minuten staat vanaf een kwartier verschuiving ook de vorige eindtijd in het energieplan. De toelichting noemt alleen zichtbare verschillen. Een gewijzigde laadlimiet gaat voor een verschil van minstens 0,5 kWh toegewezen zon. Geen verzonnen oorzaak bij voorlopige prijzen. De vorige tijd vervalt na een half uur of een onderbreking in de reeks.

## Inzichten → Je week in detail

- **61.3** · Open **Verwacht en gemeten**. Huisverbruik zonder auto en zon tellen alleen voor kwartieren met vóór aanvang opgeslagen verwachtingen en voldoende betrouwbare metingen. De gemiddelde absolute afwijking staat in watt. Voor de thuisaccu vergelijkt EMS het verwachte eindpercentage met de laatste meting binnen de laatste vijf minuten van het kwartier. Oude voorspellingen zonder eindpercentage blijven leeg.
- **61.5** · De terugblik loopt tot het laatste volledige kwartier. Een week eerder verschijnt alleen bij minstens 96 gekoppelde kwartieren én 90% dekking in beide perioden. Zelf gebruikte zonnestroom is opwek minus teruglevering en omvat ook opslag in huis. Geen percentage bij ontbrekende kwartieren, zonder opwek of bij onduidelijkheid door gelijktijdige ontlading en export. De tip houdt rekening met meetdekking, teruglevering, verbruik en tegenvallende zon.
- Bij **Laadsessie → Laadkosten van de auto** zijn de oorspronkelijke raming en de uit de gemeten stroom afgeleide extra netkosten inclusief gemiste teruglevering afzonderlijk zichtbaar. De laadvolumes kunnen verschillen. Deze bedragen zijn geen besparing. De bestaande vergelijking van de totale netkosten gebruikt een gelijk laadvolume. Joulo staat apart. De ZIP bevat ook `charge_estimate` en `charge_actual` in euro. Oudere en uitgesloten ritten krijgen geen achteraf ingevuld bedrag.

## Meldingen en hulp

- **61.4** · Alleen live. Bij een aangesloten auto en aangemelde Tibber-regie moet een tekort van minstens twee procentpunt binnen zes uur tot vertrek na drie tot elf minuten nog bestaan. Een veranderde vertrektijd begint opnieuw. Maximaal één waarschuwing per vertrektijd. De prijstip vraagt een complete volgende lokale dag met vier opeenvolgende negatieve kwartierprijzen inclusief ingestelde kosten. Tussen 17 en 21 uur vervangt hij de gewone prijsmelding voor die dag. De categorieën Auto en Tips volgen de bestaande pushvoorkeuren op de telefoon. Tijdens stille uren wordt de push overgeslagen. In de app blijft het bericht zichtbaar.
- **61.6** · Auto → Terugblik onderscheidt een ontbrekende koppeling van drie terugkerende meetproblemen bij dezelfde installatie in de laatste 28 dagen. Bij uitgeschakeld advies opent Auto rechtstreeks de instellingen. De bestaande toegangscontrole blijft van toepassing.

## Controle

Gebruik de gesimuleerde ritten in `test_phase61.py` en de web- en iOS-demotests. Controleer bij een praktijkproef of bewoners vertrekadvies, gemeten kosten en simulatie uit elkaar houden. Beoordeel meldingen pas achteraf met toestemming van de bewoner. Zie de [review](design/review-61.md).

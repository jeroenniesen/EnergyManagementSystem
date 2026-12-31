# Fase 65 en 66 · Leren en vergelijken

Deze lokale wijziging breidt de [proef van fase 63 en 64](phase-63-64.md) uit. De bestaande regelaar van de thuisaccu blijft actief. Bij Tibber Slim laden blijft Tibber de auto laden. De proef kan geen instellingen opslaan, apparaten bedienen of de laadregie overnemen.

## Voor bewoners

- **Mijn dag → Energieplan → Hoe verhouden de plannen zich?** toont bij voldoende metingen hoe ver de standaardraming en de persoonlijke raming gemiddeld van de meting afweken. Minder watt afwijking is beter. Huis en zon hebben elk hun eigen aantal kwartieren.
- **Auto → Terugblik → Hoe slim laden we? → Profielmetingen** toont na vijf bruikbare metingen het typische vermogen en het geschatte verlies bij het laden van de auto.
- **Vergelijk de kosten → Nieuwe laadplanning** toont de netkosten van het gemeten laadpatroon, het oorspronkelijke EMS-plan en het nieuwe proefplan voor dezelfde ritten. De teller geeft aan voor hoeveel van de vergelijkbare vertrekken de nieuwe proef bruikbaar was. Bij onvoldoende bewijs blijft de beoordeling open. Er verschijnt geen bedrag voor een ontbrekende proef.
- **Exporteer** bevat één ZIP met extra kolommen in vertrekken.csv en de nieuwe vensters in validatie.json. Bij een gekoppelde installatie bevat de ZIP ook prognoses.csv voor de huis- en zonramingen. Behandel tijden en verbruiksgegevens als privé.

## Rekenregels

De proef beoordeelt steeds een vooraf vastgelegde voorspelling tegen latere waarnemingen. Zie [Forecasting: Principles and Practice, tijdreeksvalidatie](https://otexts.com/fpptr/tscv.html).

1. Het huisprofiel gebruikt maximaal zes weken metingen zonder de auto. Minimaal vier verschillende datums met dezelfde lokale weekdag en hetzelfde kwartier zijn nodig. Een dubbel wintertijdkwartier krijgt één stem per datum. Ongeldige, dubbele UTC-metingen en kwartieren met minder dan 80% dekking vallen af. De mediaan weegt voor 50% mee, bij grote spreiding voor 20%. Deze gewichten zijn proefwaarden. Voor de vermogensruimte houdt EMS de hoogste van de twee ramingen aan.
2. De bestaande zoncorrectie per dagdeel vraagt vijf bruikbare dagen en geeft nooit extra zon. Het rendement van de thuisaccu is een indicatie uit een aaneengesloten meetreeks van 14 dagen. De simulaties gebruiken maximaal het ingestelde rendement. Voor de auto gelden de bestaande installatiegebonden drempels en bevestigde vermogenslimieten.
3. De eerste voorspelling 15 tot 30 minuten vóór een kwartier telt. Na afloop berekent EMS de gemiddelde absolute afwijking over dezelfde kwartieren binnen 14 dagen. Voor zon tellen standaardramingen vanaf 100 W. Het overzicht wordt ieder uur bijgewerkt. De ZIP berekent opnieuw op het exportmoment.
4. De twee volledige huisplannen zijn simulaties. De terugblik per vertrek toetst alleen het verschil in laadtijd van de auto bij gelijk overig huisverbruik. Het patroon onder Tibber is gemeten. Het interne Tibber-schema is onbekend. Het nieuwe plan ligt bij aansluiten vast, met dezelfde thuisaccureserveringen en hetzelfde laadvolume als het oorspronkelijke plan. Herstart bewaart beide. De bestaande bijgestelde variant blijft apart.
5. De kostenvergelijking over 28 dagen telt alleen een bevestigde vertrekstand, geldige tarieven, meetdekking en een passend laadvolume mee. De proef gebruikt dezelfde gemeten netbelasting zonder auto, inclusief thuisaccu. De bestaande controle op ontlading, netgrens en meetverschil blijft gelden. Het resultaat is exclusief ERE. Tel de simulaties nooit als gerealiseerde besparing bij elkaar op.

## Praktijkcontrole na uitrol

Toets op de Mini zowel een rustige nacht als een dag met wisselende zon. Controleer uitgesloten ritten en vergelijk de ZIP met de ritten in de app. Evalueer na ten minste vijf bruikbare profielmetingen en tien vergelijkbare vertrekken met beide plannen. Bekijk ook gemiste doelen, ontbrekende metingen en duurdere ritten. Een aparte beslissing blijft nodig voor iedere wijziging van de laadregie.

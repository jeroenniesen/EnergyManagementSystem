# Fase 68 en 69 · Teruglevering en de vergelijking met Tibber

## Wat je ziet

Ga op het web of op de iPhone naar **Inzichten → Je rekening**. Kies een
afgesloten periode. Onder **Volgens Tibber** staat het totaal dat Tibber voor
de beschikbare dagen rapporteert. Klap de vergelijking open om te zien wat
beide bronnen voor dezelfde dagen berekenen. De bedragen gaan over variabele
stroomkosten. Ze sluiten vaste kosten, gas en slijtage van de thuisaccu uit.

Een lagere EMS-schatting betekent dat EMS voor dezelfde periode lagere kosten
berekent. Hieruit volgt geen besparing door een ander laadplan. Als nog geen
dagen vergelijkbaar zijn, staat er een reden. Een dag zonder teruglevering
kan de afname toetsen. Voor een toets van de terugleververgoeding moeten
beide bronnen daadwerkelijk teruglevering hebben gemeten.

## Prijzen per kwartier

- De Nederlandse leveringsdag volgt Europe/Amsterdam. Vanaf 1 januari 2027
  rekent EMS voor dynamische teruglevering met de beursprijs zonder btw,
  verminderd met de ingestelde terugleverkosten. Ook nul en negatieve prijzen tellen.
  Zie [Tibber over de afrekening](https://tibber.com/nl/magazine/power-hacks/afrekening-na-salderen-2027)
  en de [prijsvelden in de API](https://developer.tibber.com/docs/reference).
- De Tibber-bron bewaart total, energy en tax apart in euro per kWh als de
  som klopt binnen € 0,0002 per kWh. Het veld tax is de uitsplitsing van de
  leverancier. Het is geen vervanging voor de energiebelasting in het contract.
  De publieke dagvooruitbron levert de beursprijs direct.
- Ontbreekt de uitsplitsing, dan kan EMS voor de Nederlandse voorbeeldberekening
  het afnametarief verminderen met energiebelasting en bekende inkoopopslag
  en delen door 1,21. Voor Tibber is dat de inkoopvergoeding van € 0,0248 inclusief
  btw, ook zonder gekozen leveranciersprofiel. Een ontbrekende opslag kan de uitkomst vertekenen.
  De uitkomst blijft een schatting. Daarmee start geen nieuwe handel in
  teruggeleverde stroom en zo'n dag met teruglevering telt niet als bewijs.
- Een vaste vergoeding gebruikt de afgesproken prijs min eventuele aparte
  terugleverkosten. Vul een al netto afgesproken prijs zonder extra aftrek in.
  In **Instellingen → Energiecontract** staat de inkoopopslag los van de
  terugleverkosten. Voor compatibiliteit met eerdere versies bevat het opgeslagen
  kostenveld bij een leveranciersprofiel nog de som van beide. Bij oude handmatige
  afwijkingen is de bedoeling niet altijd te reconstrueren. Controleer dan beide
  bedragen op het contract.
- Een wijziging van het contract bewaart de eerdere tarieven per lokale dag.
  Bij de jaarovergang blijft de oude waardering gelden tot middernacht. Eerder
  vastgelegde proefplannen blijven intact. Oude dagtotalen zonder herleidbare
  terugleverprijs doen bij teruglevering niet mee als bewijs. Voor datums vóór
  de eerste registratie is geen volledige geschiedenis van contractwissels beschikbaar.

## Praktijkcontrole op de Mac mini

1. Controleer na ten minste één afgesloten dag met teruglevering of de
   beschikbare dagen in **Inzichten** overeenkomen. Daggegevens van Tibber
   kunnen later beschikbaar zijn. Gebruik een bestaande beheersessie.
2. Vergelijk eerst de kWh afname en teruglevering. Kijk daarna apart naar
   afnamekosten en opbrengst. EMS telt per kwartier de teruggeleverde kWh
   maal het geldende tarief op. Het gewogen tarief is de totale opbrengst
   gedeeld door de totale teruggeleverde kWh, mits die groter zijn dan nul.
3. De vergelijking gebruikt definitieve dagen met minstens 95% meetdekking,
   volledige prijsdekking voor de metingen en bruikbare bedragen bij beide
   bronnen. Nul kWh met een lege opbrengst telt als nul euro. Een ontbrekende
   meterstand blijft onbekend. Dagafronding kan centverschillen geven.
4. Toets januari ook aan de afrekening van de leverancier. Let afzonderlijk
   op afwijkende contractkosten en eventuele belastingteruggave. Geef alleen
   de aantallen, kWh en bedragen door. Deel geen tokens of ruwe API-respons.

Tibber blijft de auto laden. **Elke nacht vol** blijft de thuisaccu bedienen
als die modus aanstaat. Het vergelijken van de kosten verandert geen instellingen.

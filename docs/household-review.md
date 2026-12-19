# Fase 33 en 34 · Terugblik en persoonlijk verbruiksprofiel

Open **Mijn dag → Gisteren → Terugblik** op web of iOS. Onder **Plan en metingen** zie je hoeveel kwartieren we konden vergelijken. De tijdlijn blijft ook zonder terugblik beschikbaar. Je hoeft geen instelling aan te zetten. De bestaande sturing blijft actief.

## Wat de cijfers betekenen

- **Kosten** vergelijkt je gemeten dag met een simulatie van de automatische batterijstand. De berekening gebruikt dezelfde tarieven, terugleververgoeding en slijtage als het financiële overzicht. De uitkomst kan ook duurder zijn. EMS laat het bedrag weg als er kwartieren, prijzen of benodigde metingen ontbreken of de prijsbron op het noodtarief draait.
- **Verbruik thuis en zonnestroom** vergelijken de vooraf vastgelegde verwachting met de meting over precies dezelfde kwartieren. Apart gemeten autoladen is al uit het huisverbruik gehaald. Bij een onvolledige dag zijn dit deeltotalen. Een afwijking van minstens 50 W krijgt een tijdstip bij het grootste verschil in huisverbruik.
- **Eerste laadkwartier** toont wanneer de thuisbatterij volgens de eerste voorspellingen zou laden en wanneer dat is gemeten. Een kwartier telt vanaf gemiddeld 150 W laadvermogen. Bij een volledig gemeten en voorspelde dag zie je ook of een verwachte lading uitbleef of een onverwachte lading plaatsvond. Een tijdsverschil op zichzelf zegt niets over de oorzaak of over de beste laadtijd.
- **Proefplan voor de auto** rekent bij één vergelijkbaar vertrek het oorspronkelijke autoadvies en de economische variant opnieuw door met het gemeten huisverbruik en de gemeten zon. Beide plannen gebruiken dezelfde hoeveelheid energie, reservering voor de thuisbatterij en oorspronkelijke tarieven, inclusief misgelopen terugleververgoeding. EMS toont de geschatte verschillen in kosten en gebruikte zonnestroom apart van de vergelijking met de automatische stand. Bij onzekere aansluiting, onvolledige prijzen, ontbrekende meetkwartieren of overschrijding van de bekende netlimiet vervalt de vergelijking. Ook zonder auto blijft de terugblik voor het huis werken.

## Hoe het profiel leert

Voor elk lokaal kwartier kijkt EMS maximaal 42 dagen terug. Werkdagen en weekenddagen krijgen een eigen profiel. Vanaf vier verschillende vergelijkbare dagen schat EMS het verbruik met de mediaan na filtering van uitschieters. Alleen afgeronde kwartieren van eerdere dagen tellen mee. Een kwartier heeft ten minste 80% meetdekking nodig. De dubbele kloktijd bij de overgang naar wintertijd telt per datum één keer mee voor het leren.

Vanaf 16 kwartieren met beide verwachtingen en een geldige meting toont EMS welk profiel gemiddeld dichter bij het gemeten verbruik lag. Beide fouten zijn gemiddelde absolute afwijkingen in watt. Eén goede dag leidt nooit tot het automatisch inschakelen van een ander profiel. Dit experiment geeft geen opdrachten aan de batterij, laadpaal of auto.

## Bewijs en bewaartermijn

De achtergrondtaak probeert elke vijf minuten de eerste beschikbare voorspelling voor toekomstige kwartieren vast te leggen. Dat gebeurt bij complete gegevens en zonder actieve handmatige sturing. Een nieuwe berekening overschrijft een eerdere voorspelling niet. De eerste bruikbare combinatie van twee laadplannen voor de auto blijft per vertrektijd bewaard. De lokale tabellen `household_forecasts` en `household_trips` volgen de bewaartermijn van de kwartiermetingen van 400 dagen.

Direct na de update kan EMS voor een dag zonder nieuwe voorspellingen de bestaande dagvooruitverwachtingen voor huis en zon gebruiken. Beide moeten hetzelfde uitgiftetijdstip hebben. Persoonlijke voorspellingen, laadplannen en besparingen worden nooit achteraf ingevuld als historische verwachtingen.

Het optionele veld `review` van `GET /api/battery-day?day=yesterday` levert de terugblik in het Nederlands of Engels. Het openen van de pagina schrijft geen proefgegevens weg. Oudere servers kunnen het veld weglaten.

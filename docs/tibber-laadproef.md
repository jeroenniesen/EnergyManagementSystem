# Fase 38 · Slim laden vergelijken

Laat Slim laden bij Tibber aanstaan. Kies in EMS hetzelfde vertrek en hetzelfde minimumpercentage. De instelling **Ik gebruik Slim laden via Tibber** legt vast wie volgens jou de auto aanstuurt. De accubron staat hier los van. EMS leest geen toekomstig schema van Tibber. De proef kan niets naar de laadpaal of auto schrijven en verandert de regeling van de thuisbatterij niet.

## Eenmalig verbinden

1. Configureer [de lokale uitleeskoppeling](peblar-commissioning.md) op de Mac mini. Gebruik bij voorkeur de leesmodus van de Peblar REST API. Zie [fase 39](fase-39-joulo.md) voor de expliciete toestemming via `EMS_PEBLAR_OBSERVE_READWRITE=1` bij ReadWrite. Vervang een eerder gedeeld token, bewaar het uitsluitend in de afgeschermde serviceconfiguratie en herstart de service. Laat de load balancing van de laadpaal actief.
2. Verbind één [automatische bron voor de accustand](vehicle-sources.md) op de Mac mini. Voor Tibber Data is de eenmalige OAuth-toestemming voor voertuigen nodig. De prijskoppeling is daarvoor onvoldoende. De webinterface en iOS krijgen geen toegangsgegevens.
3. Controleer in Mijn huis de hoofdzekering, de laadgroep en de aparte EV-meter. De stromen L1, L2 en L3 bij de laadpaal zijn laadstromen. Ze vertellen niet hoeveel stroom er nog voor het hele huis beschikbaar is.
4. Kies op web **Instellingen → Auto** of op iOS **Instellingen → Auto en laden**. Zet laadadvies aan, kies je accubron en bevestig dat je Slim laden via Tibber gebruikt. Sla op met een beheerdersaccount. Het kiezen van Tibber als bron alleen start geen vergelijking.
5. Controleer onder **Auto → Koppelen** het laatste contact en de laadpaal. Laat de auto tot het vertrekmoment aangesloten. Zet de bevestiging uit als je Slim laden uitzet. Er volgt nooit een automatische overname.

## De vergelijking lezen

De bestaande proef in Mijn dag rekent op de achtergrond. Vóór de eerste laadstap legt EMS bij een aangesloten, stilstaande auto één volledig economisch plan voor het vertrek vast. Een plan voor een al begonnen laadbeurt reconstrueren we niet achteraf. Een herstart wist het lopende plan. In de lokale runtime-opslag blijven maximaal vier afgesloten vergelijkingen bewaard.

EMS vervangt in de P1-meting alleen het vermogen van de aparte autometer door dat van het proefplan. Het vergelijkt de kosten voor het hele huis over dezelfde periode, met dezelfde kwartiertarieven, netto terugleverwaarde en gemeten thuisbatterij. De teller van de laadpaal is een onafhankelijke controle. Het zonnedeel is een schatting op basis van het overschot na huisverbruik. De bedragen zijn schattingen en bevatten geen vaste kosten.

De vergelijking gaat over laadtijden. Bij maximaal 5% verschil in kWh rekenen we met de kleinste hoeveelheid en verlagen we het grotere laadprofiel naar verhouding. We berekenen elk tijdvak opnieuw inclusief de overgang van teruglevering naar afname. Bij een groter verschil tonen we alleen beide hoeveelheden. In werkelijkheid zou de thuisbatterij zelf anders kunnen reageren.

Controleer de eerste drie vergelijkbare vertrekken. Zowel een duurdere als een goedkopere uitkomst is mogelijk. Kies een vertrek om de laadstart, energie, zonnestroom of de reden voor uitsluiting te zien. Verouderde gegevens, een losgenomen kabel, een gewijzigd doel, laadtijden buiten de bekende netgrens of onvoldoende overeenstemming tussen meters of geladen hoeveelheden kunnen een vergelijking blokkeren. Bij ontbrekende meetgegevens blijft het gewone laadadvies zelfstandig werken.

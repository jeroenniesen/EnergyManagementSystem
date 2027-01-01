# Slimme stekkers in EMS

## Je eerste apparaat

1. Open op je thuisnetwerk als beheerder **Instellingen → Mijn huis → Meter of apparaat toevoegen → Smart plug**. Sla eventuele wijzigingen in je huis eerst op. Gebruik in de app een lokale beheerlogin. Via een gekoppelde telefoon met alleen apparaattoegang of via de relay kun je metingen bekijken.
2. Kies één bron per stekker. Controleer of de naam en de meetwaarden passen bij het apparaat. Nul watt is een geldige meting. Een stekker die alleen de schakelstand doorgeeft, kun je niet toevoegen.
3. Kies uit 28 apparaattypen of **Ander apparaat**, geef het een herkenbare naam en vul eventueel de ruimte en tussenmeter in. Sla op. Gebruik bij twee dezelfde apparaten verschillende namen of ruimtes.
4. Open **Vandaag → Apparaten** voor een snelle blik of **Inzichten → Verbruik per apparaat** voor een dag, week, maand of jaar. Tik op een apparaat voor de verdeling en de waarde tegen het inkooptarief. Kies **Apparaat beheren** om het aan te passen of de stekker met zijn lokale meetgeschiedenis te verwijderen.

## Wat je nodig hebt

EMS gebruikt de live apparaatinstelling en de ingestelde P1-meter. Je kunt maximaal 32 stekkers vastleggen. EMS schakelt ze niet en gebruikt ze niet om de auto of thuisaccu aan te sturen.

- **HomeWizard Energy Socket**. De stekker moet de lokale API v2 ondersteunen en op het netwerk van de EMS-host vindbaar zijn via mDNS. Kies de stekker, druk op de fysieke knop wanneer EMS daarom vraagt en controleer binnen 30 seconden opnieuw. EMS controleert het apparaatcertificaat tegen de [HomeWizard CA](https://api-documentation.homewizard.com/docs/v2/authorization/) en het serienummer. Het lokale toegangstoken wordt versleuteld opgeslagen. Verwijderen in EMS wist de lokale gegevens. Ook na een afgebroken koppeling kan de gebruiker `local/ems-monitor` op de stekker blijven bestaan. Trek die zo nodig op het apparaat in. Opnieuw autoriseren onder dezelfde naam vervangt het eerdere token.
- **Aqara via Matter**. Voeg de stekker vooraf toe aan een Matter Server op dezelfde computer als EMS. De adapter leest beschikbare eindpunten via `ws://127.0.0.1:5580/ws`. EMS verzorgt geen Matter-koppeling met een QR-code. Controleer of het specifieke model via deze route werkelijk vermogen of cumulatieve energie meldt. De controller bepaalt hoe actueel zijn gegevens zijn.
- **Home Assistant**. Gebruik de bestaande Home Assistant-koppeling. Kies alleen een sensor die één apparaat meet. EMS accepteert watt, kilowatt en oplopende tellers in Wh of kWh. Meldingen ouder dan tien minuten vallen af. Sensoren met dezelfde basisnaam en de uitgangen `_power` en `_energy` verschijnen samen. Bij andere namen kies je één bron, bij voorkeur de teller.

## Zo lees je de cijfers

Een stekker verklaart een deel van het bestaande huisverbruik. Verbruik van auto en thuisaccu laden valt erbuiten. EMS telt stekkers nooit bij de hoofdmeter op. De tussenmeter is een aanduiding van de plek in huis. De uitsplitsing gebeurt op huisniveau. Een identieke bron kan maar één keer worden gekoppeld. Verschillende platformen kunnen dezelfde stekker onder andere namen tonen. Controleer bij de bevestiging dat je die stekker nog niet hebt toegevoegd.

EMS vraagt ongeveer elke minuut metingen op. De eerste tellerstand is het beginpunt. Als een stekker uitsluitend vermogen meldt, schat EMS het verbruik tussen opeenvolgende metingen. Bij meer dan 150 seconden ertussen laat EMS die schatting weg. Een teller kan een gat tot een dag overbruggen. Dan wordt het verschil naar tijd verdeeld en als schatting getoond, zonder tariefwaarde. Na een tellerreset of een langer gat begint de telling opnieuw. EMS bewaart de kwartieren maximaal 370 dagen.

**Overig in huis** bevat ook verbruik dat niet aan een stekker kan worden toegeschreven. Als de delen groter zijn dan het gemeten totaal, of als kwartieren van de huismeter ontbreken bij de stekkermetingen, verbergt EMS het restant en de verdelingsbalk. De tariefwaarde gebruikt de inkoopprijzen per kwartier. Eigen zonnestroom en de thuisaccu kunnen ervoor zorgen dat de werkelijke rekening afwijkt.

## Eerste praktijkcontrole

Vergelijk bij een aangesloten apparaat de start- en eindstand met de eigen app van de stekker over dezelfde periode. Controleer dat **Overig** mee verandert, het totaal gelijk blijft en een gemiste meting niet als nul verschijnt. Vergelijk ook een afgelopen dag op web en iOS. Voor een Matter-stekker is vooral van belang of het gemelde vermogen bij normaal gebruik werkelijk verandert.

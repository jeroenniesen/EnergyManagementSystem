# Slimme stekkers in EMS

## Je eerste apparaat

1. Open als beheerder **Instellingen → Mijn huis → Apparaat toevoegen**. Sla eventuele wijzigingen in je huis eerst op. Gebruik in de app een lokale beheerlogin of geef je gekoppelde beheerderstelefoon eenmalig **Volledig beheer in de app** via de lokale webinterface onder **Instellingen → Toegang op afstand → Telefoons**. Daarna kun je ook onderweg stekkers beheren. Zonder deze toestemming kun je via de relay de metingen bekijken.
2. Kies één bron per stekker. Controleer of de naam en de meetwaarden passen bij het apparaat. Nul watt is een geldige meting. Een stekker die alleen de schakelstand doorgeeft, kun je niet toevoegen.
3. Kies uit 28 apparaattypen of **Ander apparaat**, geef het een herkenbare naam en vul eventueel de ruimte en tussenmeter in. Sla op. Gebruik bij twee dezelfde apparaten verschillende namen of ruimtes.
4. Kijk op **Vandaag** bij **Waar gaat de energie heen?** voor een snelle blik of **Inzichten → Verbruik per apparaat** voor een dag, week, maand of jaar. Tik op een apparaat voor de verdeling en de waarde tegen het inkooptarief. Kies **Stekker beheren** om het aan te passen of de stekker met zijn lokale meetgeschiedenis te verwijderen.

## Wat je nodig hebt

EMS gebruikt de live apparaatinstelling en de ingestelde P1-meter. Je kunt maximaal 32 stekkers vastleggen. EMS schakelt nooit uit zichzelf en gebruikt stekkers niet om de auto of thuisaccu aan te sturen. Jij kunt een stekker wel met de hand schakelen, als je dat per stekker toestaat.

- **Shelly**. Tweede generatie en nieuwer, met vermogensmeting, zoals de Plug S Gen3. EMS vindt de stekker via mDNS en leest hem rechtstreeks via de lokale API. Stel hem eerst in met de Shelly-app en kies daar een wachtwoord. Nieuwe exemplaren kunnen zich kort na het inschakelen vergrendelen als je dat niet doet. EMS vraagt het wachtwoord één keer en bewaart het versleuteld. Gebruikt de stekker https, dan legt EMS zijn certificaat vast. Verandert dat certificaat of het wachtwoord, dan stopt EMS met lezen tot je de stekker opnieuw koppelt.
- **HomeWizard Energy Socket**. HomeWizard noemt de lokale API v2 voor deze stekker nog bèta. De stekker moet de lokale API v2 ondersteunen en op het netwerk van de EMS-host vindbaar zijn via mDNS. Kies de stekker, druk op de fysieke knop wanneer EMS daarom vraagt en controleer binnen 30 seconden opnieuw. EMS controleert het apparaatcertificaat tegen de [HomeWizard CA](https://api-documentation.homewizard.com/docs/v2/authorization/) en het serienummer. Het lokale toegangstoken wordt versleuteld opgeslagen. Verwijderen in EMS wist de lokale gegevens. Ook na een afgebroken koppeling kan de gebruiker `local/ems-monitor` op de stekker blijven bestaan. Trek die zo nodig op het apparaat in. Opnieuw autoriseren onder dezelfde naam vervangt het eerdere token.
- **Aqara via Matter**. Voeg de stekker vooraf toe aan een Matter Server op dezelfde computer als EMS. De adapter leest beschikbare eindpunten via `ws://127.0.0.1:5580/ws`. EMS verzorgt geen Matter-koppeling met een QR-code. Controleer of het specifieke model via deze route werkelijk vermogen of cumulatieve energie meldt. De controller bepaalt hoe actueel zijn gegevens zijn.
- **Home Assistant**. EMS zoekt Home Assistant zelf op je thuisnetwerk. Plak één keer een toegangscode, vink je stekkers aan en voeg ze samen toe. Naam en ruimte komen uit Home Assistant. Kies alleen een sensor die één apparaat meet. EMS accepteert watt, kilowatt en oplopende tellers in Wh of kWh. Stekkers staan bovenaan: sensoren waarvan de naam begint met die van een schakelaar. Elke stekker staat er één keer, met zijn meest volledige sensor. Ruimte en model verschijnen als het token van een beheerder is. Andere metingen, zoals een accu of prijssensor, staan ingeklapt daaronder. Home Assistant meldt een waarde vaak alleen als die verandert. Een stekker op 0 W blijft daarom beschikbaar, zolang Home Assistant hem niet als onbereikbaar meldt. Een ander vermogen toont EMS hooguit tien minuten na de laatste melding, en alleen als de stekker ook een teller heeft. Zonder teller is dat 2,5 minuut. EMS rekent nooit verbruik uit een oude waarde. Sensoren met dezelfde basisnaam en de uitgangen `_power` en `_energy` verschijnen samen. Bij andere namen kies je één bron, bij voorkeur de teller. Geeft Home Assistant een vermogen minder dan elke twee minuten door, gebruik die sensor dan niet voor zonnepanelen of de auto in de apparaatrollen. EMS ziet zo'n oude waarde als onbekend.

## Zo lees je de cijfers

Een stekker verklaart een deel van het bestaande huisverbruik. Verbruik van auto en thuisaccu laden valt erbuiten. EMS telt stekkers nooit bij de hoofdmeter op. De tussenmeter is een aanduiding van de plek in huis. De uitsplitsing gebeurt op huisniveau. Een identieke bron kan maar één keer worden gekoppeld. Verschillende platformen kunnen dezelfde stekker onder andere namen tonen. Controleer bij de bevestiging dat je die stekker nog niet hebt toegevoegd.

EMS vraagt ongeveer elke minuut metingen op. De eerste tellerstand is het beginpunt. Als een stekker uitsluitend vermogen meldt, schat EMS het verbruik tussen opeenvolgende metingen. Bij meer dan 150 seconden ertussen laat EMS die schatting weg. Een teller kan een gat tot een dag overbruggen. Dan wordt het verschil naar tijd verdeeld en als schatting getoond, zonder tariefwaarde. Na een tellerreset of een langer gat begint de telling opnieuw. EMS bewaart de kwartieren maximaal 370 dagen.

**Overig in huis** bevat ook verbruik dat niet aan een stekker kan worden toegeschreven. Als de delen groter zijn dan het gemeten totaal, of als kwartieren van de huismeter ontbreken bij de stekkermetingen, verbergt EMS het restant en de verdelingsbalk. De tariefwaarde gebruikt de inkoopprijzen per kwartier. Eigen zonnestroom en de thuisaccu kunnen ervoor zorgen dat de werkelijke rekening afwijkt.

## Eerste praktijkcontrole

Vergelijk bij een aangesloten apparaat de start- en eindstand met de eigen app van de stekker over dezelfde periode. Controleer dat **Overig** mee verandert, het totaal gelijk blijft en een gemiste meting niet als nul verschijnt. Vergelijk ook een afgelopen dag op web en iOS. Voor een Matter-stekker is vooral van belang of het gemelde vermogen bij normaal gebruik werkelijk verandert.

## Wat meet de stekker?

Kies bij het toevoegen **Een apparaat**, **Het laden van de auto** of **Zonnepanelen**. Alleen apparaten tellen mee in Verbruik per apparaat. Zo telt een auto of balkonpaneel aan een stekker niet dubbel.

Voor de berekening van autoladen of zonneproductie heeft EMS ook een meting in watt nodig. Een stekker die alleen kWh doorgeeft, kan wel het verbruik van een apparaat bijhouden. Als je een stekker voor een ander doel gaat gebruiken, blijven eerdere metingen bij hun oorspronkelijke doel staan.

Bij een bronwissel zie je op het web en op de iPhone welke bron nu meet en welke na de herstart gaat meten. Zolang een gekozen bron geen actuele meting levert, laat EMS een gat in de gezamenlijke verbruikshistorie. Herhaalde berichten van Home Assistant met dezelfde meettijd tellen maar één keer.

## Extra gegevens, instellingen en schakelen

**Instellingen → Mijn huis** toont alles wat EMS uitleest. Tik op een apparaat om het in te stellen. Onder *Alle metingen* staat wat de stekker verder meldt, zoals spanning, temperatuur en wifi-signaal. Die gegevens worden getoond, niet bewaard, en tellen nergens in mee.

| | Shelly | HomeWizard | Matter | Home Assistant |
|---|---|---|---|---|
| Aan en uit | ja | ja | ja | als de schakelaar dezelfde naam heeft of een stopcontact is |
| Na stroomuitval | ja | nee | als het model dat heeft | nee |
| Lampje | ja | laten knipperen | nee | nee |
| Vergrendeld op aan | nee | ja | nee | nee |

Je zet een stekker aan of uit met de schakelaar in **Mijn huis** of op **Vandaag**. De eerste keer vraagt EMS per stekker of dat mag. Daarna hangt het van het apparaat af:

- **Schakelt direct**, zoals een lamp. Je kunt het meteen ongedaan maken.
- **Vraagt eerst**, bij iets dat heet wordt zodra je het aanzet, of bij een programma of werk dat verloren gaat zodra je het uitzet. Ook bij *Ander apparaat*, omdat EMS dan niet weet wat eraan hangt.
- **Op slot in de lijst**, zoals een vriezer of router. Uitzetten kan alleen op de pagina van de stekker en vraagt altijd een bevestiging.

Je kiest dit per stekker zelf bij *De schakelaar*. Alleen een beheerder kan thuis schakelen. EMS schakelt nooit uit zichzelf. De toestemming geldt ook voor *Na stroomuitval* en *Vergrendeld op aan*, want die kunnen de stekker ook aan- of uitzetten. EMS legt schakelen en instellen vast in het logboek. Voor de extra gegevens en het schakelen via Home Assistant is een token van een beheerder nodig. Zonder dat token blijft het meten werken.

Na het terugzetten van een back-up blijven je meetbronnen als voorkeur bewaard. EMS gebruikt eerst de oorspronkelijke meters. Na een nieuwe proefweek kun je de andere bronnen opnieuw bevestigen. Controleer de aansluitingen en geef per stekker opnieuw toestemming als je die wilt bedienen.

## Opnieuw koppelen, vervangen en verwijderen

Herkent EMS een ander apparaat onder dezelfde naam, dan blokkeert het de koppeling. Controleer welke stekker het is en koppel hem opnieuw. Home Assistant moet bij elke schakelopdracht kunnen bevestigen dat de schakelaar nog bij de sensor hoort. Sommige apparaten geven geen hardwarecode door. Controleer bij die apparaten zelf op dubbele koppelingen.

- **Opnieuw koppelen of vervangen** geeft een stekker een nieuw wachtwoord of token, of zet een andere stekker op zijn plek. Naam en geschiedenis blijven. Bij een andere stekker begint de teller opnieuw en staat schakelen weer uit. Rekent EMS met die stekker, dan gaat EMS terug naar **Alleen meekijken** en telt de nieuwe stekker pas mee na een herstart.
- Bij **Verwijderen** kies je of de meetgeschiedenis blijft. Een stekker waarmee EMS rekent kun je pas verwijderen als je een andere bron hebt gekozen.
- Dezelfde stekker via twee platformen herkent EMS aan het hardwareadres. Kent een platform dat adres niet, dan vraagt EMS je om het te bevestigen.

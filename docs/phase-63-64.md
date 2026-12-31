# Fase 63 en 64 · Samen rekenen aan huis en auto

**31 december 2026 · Lokale implementatie.** De proef gebruikt de bestaande achtergrondtaak voor Mijn dag. Tibber blijft verantwoordelijk voor het autoladen. De huidige thuisaccuplanner, Peblar, de verdeling van de laadstroom en de Joulo-koppeling blijven ongewijzigd.

## Wat de bewoner ziet

Open **Mijn dag → Energieplan → Hoe verhouden de plannen zich?** na een geldige achtergrondberekening. Het overzicht vergelijkt twee EMS-simulaties voor dezelfde periode. Je ziet de tijd van de berekening, de meting van de netaansluiting, het netverbruik van het huis tijdens dure kwartieren, de laagste thuisaccustand en de teruglevering. Bij een bruikbaar vertrek komen de verwachte accustand en het aantal laadstarts erbij. Het werkelijke Tibber-schema is onbekend. De bestaande vergelijking met gemeten sessies blijft apart.

Bij onvoldoende gegevens, een handmatige overname of noodbedrijf kan het overzicht ontbreken. Bij een vast laaddoel blijft de proef voor dat doel achterwege. Zonder auto kan de huisproef zelfstandig draaien. Bij ingeschakeld autoadvies vraagt de vergelijking een gepland vertrek en een recente automatische accustand.

## Hotfix

- De keuze voor een terugleververgoeding staat op Vandaag en bij Energiecontract. ‘Weet ik nog niet’ toont tijdelijk de aanname en schrijft niets. Bij herladen kan de vraag terugkomen. Het wijzigen van de vergoeding blijft een webactie.
- Een berekende stand sinds een handmatige invoer wordt als schatting getoond. Alleen een recente automatische meting kan het vertrekdoel bevestigen. Bij een tekort verdwijnt de uitnodiging om eerder te vertrekken.
- Bij samengevoegde blokken blijft het gekozen tijdstip staan. Accustanden gebruiken de kwartiergrens wanneer bekend. Het vermogen blijft een blokgemiddelde. De piekmelding gebruikt de lokale datum en tijd, met een raming binnen het betreffende kwartier. Buiten de prognose volgt geen melding.

## Werking en beperkingen

1. **Belasting.** Een bestaande P1-meting bevat de auto al. Alleen een eventuele toename wordt bijgeteld. De proef gebruikt de hoogste gemeten fasestroom en rekent conservatief alsof extra vraag op die fase valt. Het ontbreken van complete fasestromen blijft zichtbaar. Toekomstige kwartieren gebruiken het totale vermogen, zonder een voorspelde faseverdeling. Een momentopname kan korte pieken missen en dient uitsluitend voor evaluatie.
2. **Thuisaccu.** De actuele prognose van het huis sluit de auto uit. Voor elk duur kwartier wordt de beschikbare energie tot dat tijdstip getoetst aan de reserve. Eerdere aankopen gebruiken alleen de resterende vermogensruimte en opslagruimte. De proef houdt rekening met rendement, slijtage, prijsplafond, risicomarge, dagbudget en cycli. De referentie modelleert wachtstand als nul vermogen. Controleer dit nog op de fysieke accu. De proef gebruikt voor de seizoensindicatie een volledig voortschrijdend etmaal, zonder de actieve seizoenskeuze te wijzigen.
3. **Auto.** De proef plant de eerstvolgende rit tot zeven dagen vooruit. Alleen het overschot na huis en gereserveerde thuisaccu krijgt de terugleverwaarde. Bij onbekende fasen rekent de proef met vast vermogen. Een ontbrekend tarief kan voorlopig worden geraamd met de mediaan van hetzelfde lokale uur plus 2 cent per kWh. Naburige blokken binnen 0,5 cent per kWh krijgen alleen voorkeur als ze minder starts geven, het doel behouden en de totale meerprijs hooguit 2 cent bedraagt. Deze bedragen zijn proefwaarden.
4. **Kosten.** De proef verbergt kosten bij ontbrekende gegevens, onbekende grenzen, overschrijdingen, ongelijke eindstanden of onvoldoende vergelijkbare ritten. Een modelbedrag is geen gemeten besparing. De bestaande weekplanner en actieve regeling gebruiken geen enkele proefuitkomst.
5. **Opslag.** Alleen de achtergrondtaak schrijft om de vijf minuten een afzonderlijk rapport in `household_replays`. Bij een nieuwe registratie worden rapporten ouder dan veertien dagen verwijderd. De app leest alleen een recente samenvatting. De proef schrijft geen instellingen, opdrachten, meldingen of trainingsgegevens.

## Praktijkcontrole na een aparte uitrol

Vergelijk gelijktijdige P1-, auto- en thuisaccumetingen bij normaal gebruik. Beoordeel een volle laadnacht, twee opeenvolgende avondpieken, uitblijvende zon, minder laadvermogen en een ontbrekende bron. Controleer dat de vertrekmeting het verwachte doel bevestigt en vergelijk alleen ritten met gelijk laadvolume. Gebruik de bestaande installatiecheck en de bestaande praktijkdrempels. Een eventuele overdracht van laadregie vereist een afzonderlijk besluit.

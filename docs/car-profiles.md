# Auto, laadgroep en hoofdzekering

## Instellen

1. Kies in de webinterface **Auto → Auto en weekschema** of in iOS **Instellingen → Auto en laden** je model. Controleer de bruikbare capaciteit en het totale nominale AC-vermogen van de laadpaal. Bij een afwijkende uitvoering kun je het model op handmatig zetten en je eigen waarden invullen. De [accubron](vehicle-sources.md) blijft onafhankelijk van het gekozen model.
2. Open **Mijn huis**. Kies op het web **Netaansluiting en laadgroep**. Tik op iOS op de hoofdmeter en daarna op **Hoofdzekering**. Controleer de aansluiting in de meterkast. Een wijziging van de hoofdzekering werkt ook door in de bestaande netlimiet voor de thuisbatterij. De eigen limiet in watt beschrijft alleen het totaal. Een onbekende laadgroep blijft op 0 A staan.
3. De aparte laadgroep geef je op in ampère per fase. Sla deze instellingen op. Kies bij de laadpaal in de huisindeling de gebruikte fase of L123 voor een driefasige aansluiting. Geef eventueel lagere grenzen in watt op bij de hoofdmeter of een bovenliggende tussenmeter. Controleer en bevestig de indeling. Concepten hebben geen invloed op het advies.

## Betekenis van de waarden

De [Peblar-uitleg over zonneladen](https://peblar.com/blog/how-does-solar-charging-work-with-peblar) noemt 6 A per actieve fase als ondergrens. Bij 230 V gebruikt EMS daarom 1,38 kW voor één fase en 4,14 kW voor drie fasen als rekenwaarden. Een specifieke auto kan meer nodig hebben om te beginnen of na een pauze te hervatten. De catalogus beschrijft Europese AC-uitvoeringen. Controleer bij twijfel het bouwjaar en de gekozen boordlader. Een ondersteund profiel geeft geen toestemming om te schakelen.

Het advies begrenst het vermogen op de instellingen van auto, laadpaal, bevestigde hoofdzekering, laadgroep en de meters op het pad van de laadpaal. Bij een eenfaseauto aan een expliciet driefasige paal telt maximaal een derde van het totale nominale paalvermogen mee. Bij onbekende faseverdeling laat EMS het aantal fasen open en rekent het met een opgegeven laadgroep als grens voor één fase. Een driefasenhoofdzekering alleen bewijst de bedrading van de paal niet. Als de bekende grenzen te laag zijn, kan het vertrekdoel onhaalbaar worden.

Dit is een statische bovengrens. Het werkelijke vermogen kan dalen door andere verbruikers en lokale load balancing. De [meerdaagse proef](joint-shadow.md) gebruikt de eigen geverifieerde vermogensstanden en metingen van het scenario. EMS stuurt via deze instellingen geen opdrachten naar de paal.

## Onderbouwing per uitvoering

De tabel volgt de AC-uitvoering in de EMS-catalogus. Bij opties zoals een boordlader van 11 of 22 kW kan het resultaat voor dezelfde modelnaam verschillen. De DOLPHIN van 44,9 kWh en de Spring van 26,8 kWh zijn hier respectievelijk begrensd op 7,4 en 6,6 kW. Voor de MG5 en de ID.4 Pro van 58 kWh is geen eenduidige overeenkomst met de opgeslagen uitvoering gevonden. Ze houden hun bestaande AC-limiet en krijgen geen faseprofiel.

| Model | Fasen | Bron |
| --- | --- | --- |
| Audi Q4 e-tron 40 | 1 en 3 | [EV Database](https://ev-database.org/car/1490/Audi-Q4-e-tron-40) |
| Audi Q4 e-tron 45 quattro | 1 en 3 | [EV Database](https://ev-database.org/car/2014/Audi-Q4-e-tron-45-quattro) |
| Audi Q8 e-tron 50 | 1 en 3 | [EV Database](https://ev-database.org/car/1769/Audi-Q8-SUV-e-tron-50-quattro) |
| BMW i4 eDrive40 | 1 en 3 | [EV Database](https://ev-database.org/car/1252/BMW-i4-eDrive40) |
| BMW iX1 xDrive30 | 1 en 3 | [EV Database](https://ev-database.org/car/1701/BMW-iX1-xDrive30) |
| BMW iX3 | 1 en 3 | [EV Database](https://ev-database.org/car/1535/BMW-iX3) |
| BYD Atto 3 | 1 en 3 | [EV Database](https://ev-database.org/car/1782/BYD-ATTO-3) |
| BYD Dolphin | 1 | [EV Database](https://ev-database.org/car/1918/BYD-DOLPHIN-449-kWh-Boost) |
| BYD Seal Design | 1 en 3 | [EV Database](https://ev-database.org/car/3515/BYD-SEAL-825-kWh-RWD-Design) |
| Cupra Born 58 kWh | 1 en 3 | [EV Database](https://ev-database.org/car/3511/CUPRA-Born-140-kW---58-kWh) |
| Cupra Born 77 kWh | 1 en 3 | [EV Database](https://ev-database.org/car/1518/CUPRA-Born-170-kW---77-kWh) |
| Dacia Spring | 1 | [EV Database](https://ev-database.org/car/1704/Dacia-Spring-Electric) |
| Fiat 500e 24 kWh (11 kW option) | 1 en 3 | [EV Database](https://ev-database.org/car/1327/Fiat-500e-Hatchback-24-kWh) |
| Fiat 500e 42 kWh | 1 en 3 | [EV Database](https://ev-database.org/car/1285/Fiat-500e-Hatchback-42-kWh) |
| Ford Mach-E Standard Range | 1 en 3 | [EV Database](https://ev-database.org/car/1242/Ford-Mustang-Mach-E-SR-RWD) |
| Ford Mach-E Extended Range | 1 en 3 | [EV Database](https://ev-database.org/car/3188/Ford-Mustang-Mach-E-ER-RWD) |
| Hyundai Kona Electric | 1 en 3 | [EV Database](https://ev-database.org/car/3463/Hyundai-Kona-Electric-648-kWh) |
| Hyundai Ioniq 5 (58 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1476/Hyundai-IONIQ-5-Standard-Range-2WD) |
| Hyundai Ioniq 5 (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1662/Hyundai-IONIQ-5-Long-Range-2WD) |
| Hyundai Ioniq 6 (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1718/Hyundai-IONIQ-6-Long-Range-2WD) |
| Kia e-Niro (64 kWh) | 1 | [EV Database](https://ev-database.org/car/1260/Kia-e-Niro-64-kWh) |
| Kia EV6 (58 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1480/Kia-EV6-Standard-Range-2WD) |
| Kia EV6 (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1481/Kia-EV6-Long-Range-2WD) |
| Kia EV3 (81.4 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/2212/Kia-EV3-Long-Range) |
| Kia Niro EV | 1 en 3 | [EV Database](https://ev-database.org/car/1666/Kia-Niro-EV) |
| Mercedes-Benz EQA 250 | 1 en 3 | [EV Database](https://ev-database.org/car/1147/Mercedes-Benz-EQA-250) |
| Mercedes-Benz EQB 250 | 1 en 3 | [EV Database](https://ev-database.org/car/1664/Mercedes-Benz-EQB-250) |
| MG MG4 Electric (51 kWh) | 1 | [EV Database](https://ev-database.org/car/1707/MG-MG4-Electric-51-kWh) |
| MG MG4 Electric (64 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1708/MG-MG4-Electric-64-kWh) |
| MG MG5 Electric | Onbekend | Uitvoering onvoldoende duidelijk |
| Mini Cooper SE | 1 en 3 | [EV Database](https://ev-database.org/car/1163/Mini-Cooper-SE) |
| Nissan Leaf (40 kWh) | 1 | [EV Database](https://ev-database.org/car/1656/Nissan-LEAF-40-kWh) |
| Nissan Leaf e+ (62 kWh) | 1 | [EV Database](https://ev-database.org/car/1657/Nissan-LEAF-eplus-62-kWh) |
| Nissan Ariya (63 kWh) | 1 | [EV Database](https://ev-database.org/car/1301/Nissan-Ariya-63kWh) |
| Opel Corsa-e | 1 en 3 | [EV Database](https://ev-database.org/car/1192/Opel-Corsa-e) |
| Opel Mokka-e | 1 en 3 | [EV Database](https://ev-database.org/car/1278/Opel-Mokka-e) |
| Peugeot e-208 | 1 en 3 | [EV Database](https://ev-database.org/car/1583/Peugeot-e-208) |
| Peugeot e-2008 | 1 en 3 | [EV Database](https://ev-database.org/car/1206/Peugeot-e-2008) |
| Polestar 2 LR Single Motor | 1 en 3 | [EV Database](https://ev-database.org/car/1487/Polestar-2-Long-Range-Single-Motor) |
| Polestar 2 LR Dual Motor | 1 en 3 | [EV Database](https://ev-database.org/car/2227/Polestar-2-Long-Range-Dual-Motor) |
| Renault Zoe R110/R135 (ZE50) | 1 en 3 | [EV Database](https://ev-database.org/car/1164/Renault-Zoe-ZE50-R110) |
| Renault Megane E-Tech | 1 en 3 | [EV Database](https://ev-database.org/car/1521/Renault-Megane-E-Tech-EV60-220hp) |
| Skoda Enyaq 60 | 1 en 3 | [EV Database](https://ev-database.org/car/3569/Skoda-Enyaq-60) |
| Skoda Enyaq 80 | 1 en 3 | [EV Database](https://ev-database.org/car/1280/Skoda-Enyaq-iV-80) |
| Tesla Model 3 RWD | 1 en 3 | [Tesla](https://www.tesla.com/nl_NL/support/charging/wall-connector) |
| Tesla Model 3 Long Range | 1 en 3 | [Tesla](https://www.tesla.com/nl_NL/support/charging/wall-connector) |
| Tesla Model Y RWD | 1 en 3 | [Tesla](https://www.tesla.com/nl_NL/support/charging/wall-connector) |
| Tesla Model Y Long Range | 1 en 3 | [Tesla](https://www.tesla.com/nl_NL/support/charging/wall-connector) |
| Toyota bZ4X | 1 en 3 | [EV Database](https://ev-database.org/car/1564/Toyota-bZ4X-FWD) |
| Volkswagen ID.3 Pro (58 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1531/Volkswagen-ID3-Pro) |
| Volkswagen ID.3 Pro S (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/1533/Volkswagen-ID3-Pro-S---4-Seats) |
| Volkswagen ID.4 Pro (58 kWh) | Onbekend | Uitvoering onvoldoende duidelijk |
| Volkswagen ID.4 Pro (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/3875/Volkswagen-ID4-Pro-77-kWh) |
| Volkswagen ID.7 Pro (77 kWh) | 1 en 3 | [EV Database](https://ev-database.org/car/3256/Volkswagen-ID7-Pro) |
| Volvo EX30 Single Motor | 1 en 3 | [EV Database](https://ev-database.org/car/1909/Volvo-EX30-Single-Motor) |
| Volvo XC40 Recharge | 1 en 3 | [EV Database](https://ev-database.org/car/1593/Volvo-XC40-Recharge-Twin-Pure-Electric) |

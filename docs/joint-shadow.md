# Fase 28 · Eén vertrekdoel, meerdere dagen zonnestroom

De [terugblik en het persoonlijke verbruiksprofiel](household-review.md) beschrijven hoe EMS de proef later met metingen vergelijkt.

De bewoner kiest hoeveel energie de auto bij vertrek nodig heeft. EMS vergelijkt laadstrategieën zonder de bewoner een Peblar-modus te laten kiezen. Deze proef draait lokaal met vaste kwartieren. Ze schrijft niets naar apparaten, instellingen of de database.

De [roadmap voor één auto en één paal](2026-12-18-peblar-business.md) beschrijft de stap naar praktijkmetingen. De [accubron en stekkerherinnering](vehicle-sources.md) horen bij het bestaande laadadvies. De meerdaagse vergelijking hieronder draait apart.

## Een zomerweek proberen

Gebruik vanuit de projectmap de Python-omgeving van EMS.

```sh
python -m ems.shadow_sim --scenarios
python -m ems.shadow_sim --summer | python -m ems.shadow_sim --stdin
python -m ems.shadow_sim --example | python -m ems.shadow_sim --stdin
```

De tweede opdracht toont het volledige plan voor een fictieve rit op zaterdag om 07.00 uur in Nederland. De auto staat vanaf maandag thuis, heeft 53% van 60 kWh en moet naar 80%. De thuisbatterij moet maandag al van 2 naar 3,5 kWh. Beide laadprofielen, de fasevolgorde, alle prijzen en de verwachte zon zijn in deze proef bekend. Het referentieplan laadt de auto in de laatste goedkope nacht.

| Dagen met zon | Gekozen fasen | Zon naar auto | Net naar auto | Kostenverschil met referentie |
| --- | ---: | ---: | ---: | ---: |
| 5 | 1 | 16,875 kWh | 0 kWh | € 0,84 goedkoper |
| 2 | 1 | 6,75 kWh | 10,125 kWh | € 0,34 duurder |
| 0 | 3 | 0 kWh | 16,875 kWh | gelijk |

De auto ontvangt 16,2 kWh na de veronderstelde 4% laadverliezen. In de eerste proef daalt de teruglevering van 16,875 naar 0 kWh. Dit lukt alleen bij voldoende ruimte in de accu, geschikte laadstanden en beschikbare laadtijd. In de tweede proef past de resterende energie op één fase niet in alle goedkope kwartieren samen. Zoveel mogelijk zonnestroom gebruiken kan dus duurder uitvallen. De proef past geen extra belasting of vaste terugleverboete toe. Gebruik de werkelijke inkoopprijs en netto terugleverwaarde uit het contract.

## Hoe de keuze tot stand komt

1. De [gezamenlijke planner](joint-charging.md) respecteert de doelen, reserve, autorisatie, aansluitgrenzen, rusttijden en het effectieve vermogen. De batterij mag de auto niet voeden. Zonder bruikbare auto of laadpaal blijft de onafhankelijke planning gelden.
2. De proef kijkt tot zeven dagen vooruit, met ruimte voor het extra uur bij de overgang naar wintertijd. Ze kiest bij haalbare doelen eerst de minste netafname voor het hele huis, daarna de laagste netkosten en bij gelijke uitkomst de eerdere zonnestroom. De standaardberekening van fase 27 houdt de oorspronkelijke prijsvolgorde en horizon.
3. Bij een stilstaande, aangesloten auto met bevestigd driefasenprofiel kan EMS ook een apart geverifieerd eenfaseprofiel doorrekenen. Het profiel blijft de hele simulatie gelijk. Een bevestigd haalbaar plan gaat vóór een voorwaardelijk plan. De proef wisselt geen fasen tijdens het laden.
4. Het plan gebruikt alleen de verwachting. Beide schema’s worden daarna op dezelfde waarnemingen gecontroleerd. De proef laat een afgekeurd laadkwartier weg en meldt de reden. Ze vult achteraf geen tekorten op met kennis van de toekomst. Een afwijking op een onderliggende groep kan zo een gepland kwartier blokkeren. De proef zoekt in dat geval geen nieuwe verdeling.
5. Bij botsende doelen toont de prognose beide prioriteiten en hun resterende tekorten. Een financieel verschil verschijnt alleen bij twee uitvoerbare, geprijsde plannen met gelijke eindenergie. Een positief verschil betekent dat het gezamenlijke plan goedkoper is.

## Gegevens van één proef

Gebruik de JSON uit `--example` als sjabloon. Voer een sessie als JSON in via `--stdin` (maximaal 4 MB). Bewaar echte meetgegevens buiten Git.

- `now` en alle tijdstempels hebben een UTC-offset. Elke rij bevat hetzelfde kwartier in `forecast` en `observed`. Lever aaneengesloten kwartieren aan tot beide deadlines. Het referentieadvies in `advice_car_w` en `advice_home_w` bevat de vooraf geplande AC-laadvermogens in hele watt. Het korte voorbeeld gebruikt het bestaande autoadvies en een vast thuisplan.
- `car` en `battery` bevatten opgeslagen energie, doel en capaciteit in Wh, rendement in duizendsten en geverifieerde vermogens per fase. De optionele lijst `verified_single_phase` vraagt apart bewijs dat auto én laadpaal dit met de opgegeven fasevolgorde ondersteunen. De actieve limiet van `connection` mag hierdoor nooit worden verruimd.
- `house` is de belasting zonder auto en batterij. Geef `solar`, `house`, `phase_limits` en vaste levering `discharge` op in W in de volgorde L1, L2, L3. Gebruik `car_limit_w` en `home_limit_w` voor de resterende geverifieerde apparaatruimte. Een gedeelde groep vereist een expliciete grens. Bij afwezigheid van de auto is haar laadruimte nul. Tarieven `buy` en `sell` zijn micro-euro per kWh. Een onbekende inkoopprijs is null en blokkeert extra netafname.
- Geef bij een `layout` de bijbehorende gelijktijdige `meters` mee. Import is positief en batterijlading negatief. De balanscontrole trekt de primaire EV-meting precies eenmaal af. De controlemeting telt niet op. Voor begrensde tussenmeters bevat `branch_base_w` per knooppunt de getekende fasevermogens zonder auto en thuisbatterij. Een afwijking van meer dan 50 W in de reconstructie blokkeert de vergelijking. Zonder configuratie blijft de meetbalans ongecontroleerd.
- `forecast_strategy` beschrijft wachten, eigen zon, gemengd laden of netladen. Zonnestroom wordt voor deze uitsplitsing eerst aan huis en gelijktijdige thuislading toegerekend. `existing` en `joint` geven de gesimuleerde resultaten op de meetreeks. `phase_peak_w` is het hoogste absolute kwartiergemiddelde per fase. Met `voltage` in V is `phase_estimated_a` een indicatie uit W/V. Werkelijke stroompieken vragen afzonderlijke metingen.

## Fase 31 en 32 · Je energieplan in Mijn dag

Bij een draaiende EMS-host met historie rekent de proef elke vijf minuten mee. Bij het openen van Mijn dag kan de host ook direct rekenen. De proef leest de bestaande thuisplanning, het eerstvolgende vertrek, de gekozen accubron, de laadgrens en de prijs- en zonverwachting. De uitkomst blijft in het geheugen. De proef stuurt geen opdrachten, wijzigt geen instellingen en verstuurt geen meldingen. Een herstart wist de eerdere schatting.

Web en iOS gebruiken hetzelfde optionele veld `household` van `GET /api/battery-day?day=today`. Selecteer een dag en een moment om de verwachte stromen in het huis te bekijken. De vermogens en prijs zijn gemiddelden over dat tijdvak. De percentages beginnen bij de start van het tijdvak. De tijdlijn toont ook de verwachte eindstand. De dagweergave en historie blijven toegankelijk als de host dit veld weglaat. Bij handmatige overname, een veiligheidspauze of verouderde thuisgegevens verschijnt geen proefplan.

### Wat de vergelijking betekent

- **Slim combineren**, **Eerst zon** en **Zo snel mogelijk** gebruiken hetzelfde vertrekdoel. Een keuze geldt alleen voor de geopende weergave. Bij hetzelfde resultaat kunnen de bedragen gelijk zijn.
- De proef telt netafname voor de auto en de misgelopen opbrengst van eigen zonnestroom bij elkaar op. Een negatieve terugleverprijs kan de uitkomst verlagen. Bij onvergelijkbare doelen, een onzekere energiebron of onvolledige gegevens verschijnt geen kostenbelofte.
- De tweede berekening gebruikt de lage zonverwachting (P10) per kwartier. Als die ontbreekt, gebruikt de proef 60% van de normale verwachting. Dit is een gevoeligheidstest met het bestaande huisplan. Kwartieren waarin minder zon een nieuw tekort kan veroorzaken worden vrijgehouden.
- De auto wacht tijdens gepland ontladen van de thuisbatterij en buiten de bekende thuisplanning. Dit kan afwijken van het bestaande advies bij Auto. Bij een verschuiving van minstens een kwartier voor dezelfde rit blijft de vorige eindtijd maximaal een half uur zichtbaar.
- Zonder bruikbare autogegevens blijft het thuisplan zelfstandig beschikbaar. Zonder bevestigde laadpaalmeting is het autodeel een schatting. De proef verandert de laadmodus, het aantal fasen en de lokale vermogensregeling van de laadpaal nooit.

### Afzonderlijke proef met bevestigde fasegegevens

De online proef gebruikt het totale beschikbare vermogen en laat de bestaande thuisplanning vaststaan. De uitgebreidere vergelijking van twee flexibele apparaten vereist een gecontroleerd profiel per fase. Deze offline vergelijking accepteert een sessie met maximaal zeven dagen kwartieren. Alleen de verwachting bepaalt het plan. Gemeten waarden komen pas in de terugblik aan bod.

```sh
python -m ems.shadow_sim --summer | python -m ems.shadow_sim --household
```

Controleer bij een praktijktest de voorspelde eindtijd, het werkelijk bereikte percentage, netafname en teruglevering tegenover het bestaande advies. De proef geeft geen toestemming om de aansturing over te nemen.

## Van proef naar bediening

De lokale [REST-interface](https://developer.peblar.com/local-rest-api/openapi.bundled.yaml) en [Modbus-interface](https://developer.peblar.com/) beschrijven onder meer de effectieve stroomgrens en de bron van een beperking. De melding Solar charging zegt op zichzelf niets over de exacte zonnemodus. [Pure, Smart en Fast Solar](https://support.peblar.com/hc/en-gb/articles/35164992901650-My-Peblar-charger-doesn-t-start-charging-in-smart-solar-mode) gaan verschillend om met overschot en netstroom. [Firmware 1.10](https://peblar.com/blog/firmware-1.10) beschrijft ook Custom Solar en configuratie via OCPP voor de beheerpartij. Beschikbaarheid op de bestelde Business moet nog worden vastgesteld.

Voor fase 29 moeten we vaststellen welke partij mag regelen, welke instellingen terug te lezen zijn en wat er bij uitval gebeurt. Gebruik per sessie één bevoegde regelaar. Laat dynamische load balancing en de groepsbeveiliging actief. Als een native zonnemodus een gepland netkwartier verhindert, meld het risico voor het vertrekdoel. Veronderstel geen netruimte op basis van een onzekere moduswissel.

De volgende stap is invoer uit echte laadsessies met actuele fasestromen, eerder opgeslagen adviezen en de destijds bekende prognose. De bestaande totaalmeterhistorie alleen is hiervoor onvoldoende. Bij nieuwe metingen moet EMS opnieuw rekenen vanaf de gemeten accustand en de resterende tijd. Een herstartproef met hetzelfde JSON-bestand controleert reproduceerbaarheid. Een praktijkproef met een uitgevallen regelaar moet nog volgen.

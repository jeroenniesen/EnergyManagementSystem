# Een dag thuis · ontwerpreview van fase 55–57

[Open het klikbare ontwerp](ems-persoonlijk.html) in een browser. Kies een situatie en schermstand boven het voorbeeld. De demo gebruikt vaste voorbeeldgegevens en stuurt geen opdrachten. De vier knoppen bovenin dienen om de ontwerpvarianten te bereiken. De definitieve navigatie van EMS staat hier los van. In het product hoort Uiterlijk onder Mijn huis.

De beoordeling bestaat uit een ontwerpinspectie en een taakdoorloop door de ontwerper. Er zijn nog geen bewoners geobserveerd. De hoofdvraag is of iemand direct kan beslissen wat er vandaag van hem of haar verwacht wordt.

## UI/UX en visuele hiërarchie

| Scherm | Waarneming en risico | Aanpassing en hertest |
|---|---|---|
| Vandaag op iPhone | Bij een oude meting stond de uitleg onder de illustratie. Een gehaaste bewoner moest eerst langs het huis. | De opdracht om de Tesla-app te controleren en het moment van de laatste meting staan boven het huis. De volgorde is op de telefoonbreedte gecontroleerd. |
| Mijn dag | De grafiek benadrukte 13.00 uur terwijl het aangepaste advies 18.00 uur zei. | Alleen het zonneadvies toont de zonnepiek. Bij een late thuiskomst verdwijnt de grafiek. De browserproef controleert dit. |
| Uiterlijk | Een vinkje verschoof de overige kleuren. Bij scrollen kon het resultaat buiten beeld staan. | De gekozen kleur heeft een vaste ring en een naam. Het voorbeeld blijft op langere schermen in beeld. Bewaren en annuleren zijn apart getest. Controleer de definitieve illustraties nog met echte energiestromen. |
| Auto in boekstand | De huidige toestand en de verkende situatie konden door elkaar lopen. | Links staat de meting, rechts de berekening. De gekozen tijd blijft staan bij wisselen van schermbreedte. De pagina meldt dat de bewoner het vertrek zelf in Tibber wijzigt. |

## Taakdoorloop als bewoner

| Situatie | Verwachte beslissing | Uitkomst in het ontwerp |
|---|---|---|
| Ik moet zo weg | Is het doel gehaald? | Om 07.14 uur is 82% gemeten bij een doel van 80%. De uitleg beperkt de bevestiging tot het accudoel. |
| Het is 07.15 uur en de meting komt van 05.10 uur | Kan ik op het getoonde percentage vertrouwen? | De kop meldt dat de stand onbekend is. De oude stand staat alleen in de toelichting met de tijd. Het vertrekadvies vervalt. |
| Morgen wil ik om 06.30 uur weg | Is de nieuwe vertrektijd nu ingesteld? | Kies Avond → Auto → 06.30 uur. De geschatte start verschuift naar 04.30 uur. Het geplande vertrek blijft 08.00 uur. De berekening kan vermogensbegrenzing onderschatten. |
| Ik kom pas om 18.00 uur thuis | Welk advies past bij mij en wat levert het op? | De schatting daalt van € 0,38 naar € 0,09 ten opzichte van 20.00 uur. Het verschil volgt uit de voorbeeldprijzen voor één was van 1 kWh. De uitleg noemt de aannames. Bij afwezigheid vervalt het advies. |
| Ik wil een ander huis en een blauwe auto | Wijzigt dit mijn installatie? | De demo wijzigt de tekening. Annuleren behoudt het eerder bewaarde uiterlijk. Zonder auto vervallen de auto, de autokeuzes en de bijbehorende pagina. |

## Bewijs en grenzen

- In Chromium zijn tien schermvarianten, twee tekstgroottes, vier situaties en de toepasselijke pagina’s gecontroleerd. In 300 combinaties was geen horizontale overloop in de gecontroleerde onderdelen. De zes woningen en vier autoformaten zijn in alle 24 combinaties doorlopen.
- Een automatische axe-controle op Vandaag, de oude meting en Uiterlijk gaf geen meldingen voor de geselecteerde WCAG 2 A/AA- en 2.1 AA-regels. Handmatige controle met VoiceOver en native bediening blijft open.
- De schermen zijn responsieve voorbeelden in een browser. Ze simuleren breedtes en paneelindeling. Native iOS, echte scharnierposities, beweging, haptiek, alle vertalingen, echte prijzen en meetupdates moeten na de bouw worden getoetst.
- Nog te beoordelen in de [verkoopproef](../phase-54-pilot.md) zijn begrip binnen vijf seconden, zelfstandig herstel, prijsbegrip en terugkeer na een week. Laat de deelnemer vooraf voorspellen wat 06.30 uur kiezen doet. Als die een echte wijziging verwacht, herzie de bediening en probeer de taak opnieuw.

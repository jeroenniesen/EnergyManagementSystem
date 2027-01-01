# Fase 70.1–70.5 · De auto uitlezen en de laadproef controleren

Tibber regelt het laden. EMS observeert en rekent parallel. De proef verandert
geen laadmodus, laadgrens, toestemming, thuisaccuplan of instelling voor Elke nacht vol.

## 70.1 en 70.2 · Controle op de Mini

Gebruik vanuit de productiecheckout de lokale controle van v0.47.0 of hoger.

```sh
.venv/bin/python -B -m ems.learning_audit ems/data/ems.sqlite
```

De opdracht leest SQLite zonder schrijftoegang. Controleer na een update ook
de versie van het draaiende proces en de twee healthroutes. De nieuwe sectie
`configuration` verschijnt pas met fase 70. Daar staan de aanwezigheid van de
zekering- en limietinstelling, de effectieve aansluiting, het aantal laadpalen in
de actieve indeling, fasen, groepswaarde, begrensd adviesvermogen en het aantal
ingeschakelde weekdagen. Een eenmalige rit telt niet als weekdag.

Een oudere installatie met alleen 17.250 W kan effectief 3×25 A hebben.
Een expliciet onbekende zekering blijft onbekend. Bij `wiring_issue=circuit`
controleer je de aparte groepsautomaat of het installatieverslag. Ga naar
**Mijn huis → Netaansluiting en laadgroep → Laadgroep per fase** en sla de
bevestigde waarde in ampère per fase op. De softwarelimiet van de lader kan
afwijken. Een lege `wiring_issue` zegt uitsluitend iets over de configuratie.

## 70.3 en 70.4 · Wat deelt Tibber?

Ga na installatie van de nieuwe code als lokale beheerder naar **Auto en laden
→ Autoaccu → Wat deelt Tibber?** in de Tibber-koppeling. Wacht zo nodig op de
volgende normale uitlezing. Het veldrapport komt uit dezelfde apparaatuitlezing
als de accustand. De status opvragen doet geen extra verzoek bij Tibber. De
bestaande knop om de verbinding te testen kan dat wel doen.

De diagnose gebruikt alleen het geselecteerde apparaat. Na een bronwissel,
een mislukte netwerkaanvraag of meer dan 15 minuten zonder controle is er geen
actueel rapport. Het rapport staat in het geheugen. Alleen de lokale
beheerroute kan het teruggeven. De bestaande, versleutelde opslag van de
accustand blijft gelijk. Deel zo nodig alleen de inhoud van het veldrapport
op het web. Deel nooit de volledige koppelrespons.

- Een ontbrekend veld, een ontbrekende lijst, een lege waarde, een dubbele
  sleutel en een echte nul zijn verschillende uitkomsten. De typen beschrijven
  de JSON-waarde. Een percentage kan als tekenreeks aankomen.
- Alleen bekende technische namen en eenheden verschijnen. Overige velden
  worden geteld. De telling van datumvelden is een herkenningshulp. Afwezigheid
  in dit rapport bewijst niet dat een functie bij Tibber ontbreekt.
- De ouderdom betreft contact met het apparaat. De opgegeven intervallen en
  bewaartermijn zeggen niets over de feitelijke dekking van de historie.
- Vergelijk bij normaal gebruik een losgekoppelde auto, aangesloten auto en
  laadmoment. Een laadgrens is geen bevestigd vertrekdoel. Een stekkerstatus
  bewijst geen thuislocatie. Een tijdveld vraagt afzonderlijke verificatie.
  EMS gebruikt alleen de bestaande accustand, eigen ritten en het weekschema.

## 70.5 · Praktijkcontrole

Kies een echt vertrek waarvoor nog moet worden geladen. Laat de Mini eerst
een losgekoppelde auto waarnemen. Controleer na aansluiten en vóór de eerste
laadstroom de kaart **Hoe slim laden we?**. Het opslaan van een rit of relevante
instelling en herstel van een nog verse accustand kunnen de bestaande
achtergrondtaak wekken. Een voorvertoning doet dit niet. Een deel van de
prijzen bekend tot een bepaald tijdstip geeft `horizon`. Een gat of een geheel
ontbrekende prijsreeks geeft `prices`. Ontbrekende prijzen blijven onbekend.

Een opgeslagen proefplan staat in `stored_checkpoint` als `single` of `both`.
Na vertrek zijn `stored_departures` en de beoordeling van de meetkwaliteit
relevant. Een lege teller voor gemiste starts bewijst geen succes. Bij een
al begonnen sessie, een laadpauze of een onbekende voorgeschiedenis wordt
geen plan achteraf toegevoegd. Laat Tibber de volgende gewone sessie regelen.

**Uitleg bij afwijkingen.** Het veldrapport kan een ontbrekende of dubbele
accustand verklaren, ook als de uitlezing daardoor ongeldig is. Het blijft
mogelijk dat langere ritvoorbereidingen minder vaak in de vergelijking terechtkomen
omdat prijzen nog ontbreken bij de eerste laadstroom. Rapporteer gemiste
laadstarts daarom altijd naast de vergelijkbare vertrekken.

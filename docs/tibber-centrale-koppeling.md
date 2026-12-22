# Fase 43.7 · Eén Tibber-koppeling voor meerdere huishoudens

**Besluit voor de voertuigkoppeling** — Vraag Tibber om één publieke OAuth-client per omgeving. Elk huishouden geeft met het eigen Tibber-account toestemming aan de eigen Mini. Alleen de client-ID is gemeenschappelijk. De centrale optie blijft uit tot Tibber dit model schriftelijk bevestigt en de proef hieronder slaagt. De [eigen client](vehicle-sources.md#tibber) blijft beschikbaar. De GraphQL-koppeling voor prijzen en facturen blijft apart.

## Eerst afstemmen met Tibber

De [Data Act Policy](https://tibber.com/en/terms/data-act) en het [ontwikkelaarsportaal](https://developer.tibber.com/) verwijzen derden naar hello@tibber.com. [Zelf een client registreren](https://data-api.tibber.com/docs/managing-clients/) geeft geen uitsluitsel over gebruik door andere klanten.

- De [authenticatiehandleiding](https://data-api.tibber.com/docs/auth/) laat met PKCE het `client_secret` weg bij zowel inwisselen als vernieuwen. De [FAQ](https://data-api.tibber.com/docs/further-reading/faq/) sluit publieke clients zonder geheim uit. Als een gedeeld geheim verplicht is, vervalt dit ontwerp. Een geheim op alle Mini’s is uitleesbaar en een centrale tokenservice zou toegang krijgen tot tokens. Behoud de eigen client en vraag Tibber naar afzonderlijke registratie per installatie.
- Gebruik voor de accustand de [gedocumenteerde basisrechten](https://data-api.tibber.com/docs/scopes/) en leestoegang voor woningen en voertuigen. Dat geeft `openid profile email offline_access data-api-user-read data-api-homes-read data-api-vehicles-read`. Licht de rechten toe en vraag Tibber of `profile` en `email` mogen vervallen. EMS heeft de profielgegevens en het e-mailadres zelf niet nodig.

## Van toestemming tot ontkoppelen

1. De lokale beheerder kiest **Verbind met Tibber** op web of iOS. Bij een actieve relay gebruikt de Mini de goedgekeurde client-ID zonder invoerveld. De [Mini](../ems/web/routes/vehicle_link.py) bindt de poging aan de beheersessie en maakt een PKCE-verificatiesleutel. Alleen de S256-challenge en client-ID gaan in het ondertekende startverzoek.
2. De bewoner vergelijkt de zes cijfers, bevestigt in de browser en geeft bij Tibber toestemming. Registreer voor productie exact `https://relay.smart-energy-manager.com/v1/tibber/return`. De [relay](../relay/ems_relay/tibber.py) controleert `state` en de browsercookie. Alleen de startende Mini kan de code ophalen met een ondertekend verzoek. Bij een onderbroken overdracht accepteert de relay tot de ontvangstbevestiging alleen hetzelfde ontvangstkenmerk. Alles blijft in werkgeheugen, maximaal tien minuten per poging en daarbinnen maximaal twee minuten na terugkeer.
3. De Mini wisselt de code rechtstreeks bij Tibber in met de verificatiesleutel. De bewoner kiest de auto en de Mini controleert de accustand. [Voertuigen kunnen bij meerdere woningen verschijnen](https://data-api.tibber.com/docs/). Gebruik de bevestigde voertuig-ID binnen deze toestemming voor verdere metingen.
4. De [lokale lezer](../ems/sources/vehicle_tibber.py) bewaart client-ID, woning, auto en tokens versleuteld in `secrets/tibber-vehicle.json` en vervangt vernieuwde tokens atomair. Alleen de Mini vraagt gegevens op en vernieuwt tokens. Sluit callback-URL’s, headers en inhoud uit van proxylogs en diagnostiek. Controleer vóór de proef of de [privacyverklaring](privacy-policy.md) ook de gedeelde registratie dekt.
5. **Ontkoppel** stopt het lezen en verwijdert de lokale toestemming. Leg ook uit hoe de bewoner toegang bij Tibber intrekt. Verwijder hiervoor nooit de centrale client. Dat blokkeert vernieuwing voor alle huishoudens en bestaande toegangstokens blijven geldig tot ze verlopen.

## Capaciteit en vrijgave

Bij één meting per vijf minuten vragen 1.000 Mini’s gemiddeld 200 metingen per minuut, exclusief koppelen en vernieuwen. Tibber publiceert op de [limietpagina](https://data-api.tibber.com/docs/api-usage/rate-limiting/) geen vast quotum. Spreid aanvragen, stuur een [User-Agent met versie](https://data-api.tibber.com/docs/api-usage/requirements/) en respecteer bij `429` de wachttijd in `Retry-After`. Gebruik anders bij tijdelijke fouten begrensde exponentiële wachttijden met willekeurige spreiding. Toets de verwachte piekbelasting aan de afgesproken limieten.

**Acceptatieproef vóór uitrol** · Nog niet uitgevoerd

| Proef met twee Mini’s en twee onafhankelijke testaccounts | Vereiste uitkomst |
|---|---|
| Koppel A en B tegelijk via dezelfde testclient in aparte browsers. Wissel sessies om en probeer een code tweemaal te gebruiken. | Alleen de oorspronkelijke Mini kan de code gebruiken. A en B zien uitsluitend hun eigen auto. |
| Vernieuw beide toestemmingen zonder geheim, herstart beide Mini’s en onderbreek de relay. | Beide blijven rechtstreeks lezen. Geen tokens of verificatiesleutels op de relay of in logs. |
| Laat een nieuwe poging verlopen en weiger een tweede. Trek daarna A bij Tibber in, test vernieuwing en ontkoppel A lokaal. | Mislukte pogingen behouden de bestaande koppeling. Na intrekking faalt vernieuwing voor A. Ontkoppelen wist lokaal de tokens. B blijft lezen en vernieuwen. |

Activeer eerst voor de proefgroep en daarna stapsgewijs voor nieuwe koppelingen. Behoud bestaande toestemmingen met hun oorspronkelijke client-ID. Stop bij verwisseling, aanhoudende limietfouten of mislukte vernieuwing. Schakel nieuwe centrale koppelingen uit en bied **Eigen Tibber-client** aan, ook via localhost zonder relay. Wisselen vereist opnieuw toestemming. Bij verwisseling ook de betrokken koppelingen direct blokkeren en intrekking met Tibber regelen.

## Conceptmail aan hello@tibber.com · Niet verzonden

**Subject — Third-party onboarding for local EMS controllers using the Tibber Data API**

Hello Tibber team,

We would like to let households read their vehicle’s battery level on a local EMS controller. Each customer would consent separately. Our HTTPS relay would briefly forward the authorization code to the originating controller. Only that controller would hold the PKCE verifier, exchange the code, store and refresh tokens, and call the Data API.

1. Can one public client per environment serve unrelated customers? What onboarding, review, privacy documentation and test accounts are available?
2. Can each controller use PKCE S256 without a client secret for both exchange and refresh? If a secret is mandatory, do you support per-installation registration?
3. Can we register `https://relay.smart-energy-manager.com/v1/tibber/return` and omit profile and email for read-only vehicle access? How can one customer revoke access independently?
4. What quotas apply per client, customer and IP address, including token requests? We expect one vehicle read every five minutes per household.

Thank you,

The EMS team

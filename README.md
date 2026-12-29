# SlimLaden

Dagoverzicht van dynamische stroomprijzen (Nederland) via de publieke
[EnergyZero API](https://api.energyzero.nl), met het goedkoopste uur en slimme
laaduren over vandaag en morgen.

## Functies

- Uurprijzen per dag, all-in inclusief btw, met een **datumnavigator** (◀ ▶)
  over de beschikbare dagen en een duidelijke **vandaag**-markering.
- **Verschuifbare tijdlijn** van gisteren t/m morgen: altijd 24 uur in beeld;
  sleep met de muis of swipe op een telefoon, de datumpijlen centreren
  gisteren, vandaag of morgen.
- Staafdiagram met **y-as schaal** (rasterlijnen in €/kWh) en een kleurschaal
  van groen (goedkoop) naar rood (duur).
- Actuele uur gemarkeerd met **nu**.
- **Actuele prijs** in een venstertje boven het overzicht, ververst elke minuut.
- **Energiebelasting en opslag** invulbaar (inclusief btw), zodat het overzicht
  overeenkomt met je jaareindafrekening. De waarden worden bewaard in je
  browser.
- Samenvattingskaarten: gemiddelde, laagste uur, hoogste uur van de gekozen dag
  en het **goedkoopste uur** over vandaag en morgen vanaf het huidige uur.
- Duidelijke melding als de prijzen van morgen nog niet gepubliceerd zijn.
- **Installeerbaar als app (PWA)**: op Android via Chrome-menu "App installeren"
  of "Toevoegen aan startscherm"; opent daarna fullscreen zonder adresbalk met
  eigen icoon en werkt offline opgestart.

## Live

De app staat online via GitHub Pages:
<https://gijs1976.github.io/Stroomprijzen/>.

## Tesla-koppeling

De statuskaart (soc, bereik, laadstatus) en de laadknoppen werken via de
Tesla Fleet API. Eenmalige setup:

1. **Domeinregistratie** (al gedaan): workflow "Tesla domeinregistratie";
   de publieke sleutel staat op de profiel-site onder
   `/.well-known/appspecific/com.tesla.3p.public-key.pem`.
2. **Toestemming**: lokaal `scripts/tesla_oauth.py` draaien met
   `TESLA_CLIENT_ID` en `TESLA_CLIENT_SECRET` in de omgeving; inloggen in de
   browser en de callback-URL plakken. Het verkregen refresh-token zetten als
   secret `TESLA_REFRESH_TOKEN`.
3. **Secrets**: `TESLA_CLIENT_ID`, `TESLA_CLIENT_SECRET`,
   `TESLA_REFRESH_TOKEN` en `TESLA_GH_PAT` (classic PAT met repo-scope, zodat
   geroteerde refresh-tokens automatisch teruggezet worden in het secret). Voor de Leapmotor-commando's is daarnaast `LEAPMOTOR_PIN` nodig
   (het voertuig-PIN uit de Leapmotor-app; vereist voor remote-commando's).

**Beveiliging van het app-token:** het GitHub-token dat je in de app plakt
(voor workflow-dispatches en het lezen van status-JSON's) wordt bewaard in
`localStorage` van je browser. Dat is een bewuste keuze (er is geen server
nodig), maar het betekent dat een XSS-kwetsbaarheid in de pagina het token
zou kunnen uitlezen. Gebruik daarom een fine-grained PAT met alleen toegang
tot deze repository en alleen de benodigde permissies (Actions: read and
write, Contents: read).

De status-workflows "Tesla status" (`tesla-status.yml`) en "Leapmotor status"
(`leapmotor-status.yml`) draaien alleen op handmatige trigger
(workflow_dispatch): vanuit de app (bolletje) of handmatig in Actions. Bij
openen van de app worden alleen de JSON-statusbestanden gelezen (geen run).
Tijdens actief slim laden publiceert de workflow "Slim laden"
(`slim-charging.yml`, elke 15 minuten) de status van de actieve auto's
automatisch mee. "Tesla commando" (`tesla-command.yml`) en "Leapmotor commando"
(`leapmotor-command.yml`) versturen `charging-start`,
`charging-stop` of `set-charging-limit`; bij Tesla via de REST Fleet API (de Model S is
een legacy-voertuig en ondersteunt het ondertekende commandoprotocol niet).
## Tesla token (refresh-serialisatie)

"Tesla token" (`tesla-token.yml`, groep `tesla-token`) is de énige workflow die
het refresh-token gebruikt/roteert; draait elke 6 uur + handmatig en slaat het
access-token op in de Actions-cache. "Tesla status", "Tesla commando" en
"Slim laden" hebben elk een eigen concurrency-groep, lezen het access-token uit
die cache en refreshen alléén via "Tesla token" als het ontbreekt/verlopen is.

Zet bij het developer-app op developer.tesla.com de allowed origin
`https://gijs1976.github.io` en de redirect URI
`https://gijs1976.github.io/Stroomprijzen/`.

## Slim laden

Elke auto-tegel heeft een **slim laden**-toggle. Uit (standaard): de auto laadt
meteen bij het aansluiten. Aan: de workflow "Slim laden" (`slim-charging.yml`, elke 15 minuten, en direct bij het
aanzetten van de toggle) zorgt dat er alleen in de **goedkoopste uren** geladen wordt tot het
ingestelde doel-SOC. De kleuren: toggle donkergrijs = uit, lichtgrijs = aan
maar laadt nog niet, groen = aan en aan het laden; het laadvakje wordt alleen
groen bij handmatig laden (tik op het vakje), wat de slim-toggle meteen op
uit zet. De benodigde laadtijd wordt berekend uit de
doel-SOC, de actuele SOC, de accucapaciteit en het laadvermogen; de auto
laadt dan precies zoveel **losse uren** (geen aaneengesloten blok) met de
laagste prijs vanaf nu. Alleen als de benodigde laadtijd niet berekend kan
worden (bijv. geen SOC bekend), dan worden er geen laaduren gekozen:

- Binnen een slim uur: laden gestart (een slapende auto wordt gewekt).
- Buiten de slimme uren: laden gestopt (nooit gewekt; status-controle wekt de
  Tesla niet).
- Onderweg, niet aangesloten of doel bereikt: niets gedaan.

De gekozen uren staan in de grafiek gemarkeerd (kleurrijk blokje onder de staaf:
blauw = C10, geel = Max); de regel eronder noemt per auto het aantal uren.
Is er een eindtijd ingesteld en past de benodigde laadtijd niet vóór die
tijd, dan verschijnt de vraag of de **eindtijd** of de **laadtijd** voorgang
heeft: bij eindtijd-voorgang wordt alleen tot de eindtijd geladen, bij
laadtijd-voorgang laadt de auto door ook voorbij de eindtijd. De keuze wordt
per auto bewaard.

De stand van de toggles, de eindtijden en de keuze worden via
het GitHub-token uit de app in `slim-state.json` bewaard, zodat de workflow ze
kent. Daarnaast staat daar
de accucapaciteit (C10: 28,4 kWh, Tesla: 65 kWh) en het laadvermogen (C10:
3,2 kW, Tesla: 6,5 kW); het werkelijk gemeten vermogen wordt per laadsessie
teruggeschreven (`powerGemeten`) als kalibratie.

## E-mailwaarschuwing

De workflow "Mail waarschuwing" (`mail-waarschuwing.yml`, elke 15 minuten) stuurt een e-mail als **alle**
onderstaande voorwaarden gelden:

- een auto (C10 of Max) is aan het laden **buiten een slimme laadsessie** om;
- het huidige uur is duurder dan **dagminimum + 10%**;
- de thuisaccu kan de auto **niet vullen tot het doel-SOC**: de benodigde energie
  (doel − huidig SOC) × accucapaciteit van de auto is groter dan het **huidige**
  bruikbare accu-vermogen: 48,2 kWh nominaal × 90% (verlies batterij/omvormer)
  × (huidige accu-SOC − 5%) = maximaal 43,38 kWh bij 100% SOC. De accu-status mag
  daarvoor niet ouder dan 60 minuten zijn.

Dezelfde condities tonen live een rode waarschuwing in de app, onder de
thuisaccu-tegel (status via de workflow "Accu status", `accu-status.yml`,
elke 15 minuten naar `accu-status.json`).

De mail wordt edge-triggered verstuurd: één keer per episode, pas opnieuw nadat de
situatie eerst is opgeheven (state in `mail-state.json`). De afzender en
ontvangers komen uit repo-secrets:

- `SMTP_HOST`, `SMTP_PORT` (standaard 587; bij 465 wordt SSL gebruikt), `SMTP_USER`, `SMTP_PASS`
- `MAIL_FROM` (afzender) en `MAIL_TO` (kommagescheiden privé-adressen, bijv. `jij@voorbeeld.nl,partner@voorbeeld.nl`)

Voorbeeld (Gmail): `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER` = je
Gmail-adres, `SMTP_PASS` = een app-wachtwoord (niet je gewone wachtwoord), `MAIL_FROM` = je Gmail-adres.

## Gebruik

De app is een statische pagina zonder dependencies en build-stap. Omdat de
JavaScript als ES-module geladen wordt, moet hij via een webserver geopend
worden (niet via `file://`):

```bash
python3 -m http.server 8000
```

Daarna openen: <http://localhost:8000>.

De pagina kan ook direct gehost worden, bijvoorbeeld via GitHub Pages.

## Hoe het werkt

- Eén request naar `https://api.energyzero.nl/v1/energyprices` met
  `interval=4` (uurprijzen), `usageType=1` (elektriciteit) en `inclBtw=true`.
- De tijdzone `Europe/Amsterdam` wordt in de browser berekend, inclusief
  zomer- en wintertijd; het API-venster loopt van lokale middernacht vandaag
  tot lokale middernacht overmorgen.
- De prijzen worden per lokale dag gegroepeerd; voor het slimme laden worden
  per auto de goedkoopste losse uren gekozen (niet per se aaneengesloten).

## Ontwikkelen

De rekenlogica staat in `js/prices.js` en wordt getest met de ingebouwde
Node-testrunner:

```bash
node --test
```

### C10 desired-state backend en app

De nieuwe C10-communicatie staat in
[`docs/desired-state-model.md`](docs/desired-state-model.md). De app leest de
C10-status uit `actual/c10.json` en het doel uit `desired/c10.json`. Het
statusbolletje dispatcht `c10-driver.yml`; een doelwijziging gebruikt
`c10-desired.yml`, die desired eerst committeert en daarna pas de driver start.

Tesla en de nog niet gemigreerde C10-acties wekken, handmatig laden en slim
laden gebruiken tijdelijk de oude workflows. Die workflows dispatchen daarna de
nieuwe C10-driver, zodat de app één C10-statusbron houdt; `leap-status.json`
wordt niet meer door de app gelezen. Voor de slim-weergave leest de driver tijdens
deze bridge de actuele toggle uit `slim-state.json`.

- Dispatch **C10 driver** voor een read-only statusmeting of reconciliatie.
- **C10 desired** persisteert eerst `desired/c10.json` en dispatcht daarna pas.
  Deze laatste workflow kan een **echt doel-SOC-commando naar de auto versturen**
  en is daarom niet bedoeld voor read-only tests.

```bash
python3 test/test_c10_goal.py
python3 test/test_c10_adapter.py
python3 test/test_c10_driver.py
node --test test/car-state.test.mjs
node --test test/c10-app-state.test.mjs
```

### Tijdelijke bridge en overige commando's

Het oude commando- en statusmodel staat beschreven in
[`docs/command-status-model.md`](docs/command-status-model.md). Tesla en de nog
niet gemigreerde C10-acties gebruiken deze route nog; C10-status en doel-SOC
zijn al gemigreerd. De acceptatietests voor de race tussen een handmatige
doelwijziging en een oude slim-cap draaien volledig met mocks:

```bash
python3 test/race_goal_vs_slim.py
```

### Versiebeheer

De app-versie heeft één bron van waarheid: het bestand `VERSION` in de
repo-root. Verhoog de versie met één commando:

```bash
python3 scripts/bump_version.py        # verhoog met 1
python3 scripts/bump_version.py v430   # of zet expliciet een versie
```

Dat werkt `VERSION` bij én alle verwijzingen erin: de footer-versie in
`js/app.js`, de service-worker-cache in `sw.js` en alle `?v=`-cache-busters
in `js/app.js`, `sw.js`, `index.html` en `manifest.json`. Controleer daarna
dat alles consistent is:

```bash
python3 test/test_version_consistency.py
```

## SolarEdge-koppeling

De tegel "SolarEdge" toont huidig vermogen, energie van vandaag en lifetime
van de omvormer via de **Monitoring API V2** (V1 is sinds 2026-11-03
gepensioneerd). Authenticatie: **Site Access (OAuth2)**.

Setup:

1. Maak een developer-account op [developer.solaredge.com](https://developer.solaredge.com/)
   (Free tier: 2.000 credits/maand, 10 calls/min) en registreer een
   Site Access-app met redirect URI `http://localhost:8080/oauth/callback`
   en scopes `SITE_DATA DEVICE_DATA`. Noteer Client ID en Client Secret.
2. Eenmalige consent: lokaal `scripts/solaredge_oauth.py` draaien met
   `SOLAREDGE_CLIENT_ID` en `SOLAREDGE_CLIENT_SECRET` in de omgeving; de
   geprinte authorize-URL openen, inloggen en de callback-URL plakken.
   Het geprinte refresh-token zet je in stap 3 als secret.
3. Secrets in `Settings > Secrets and variables > Actions`:
   `SOLAREDGE_CLIENT_ID`, `SOLAREDGE_CLIENT_SECRET`, `SOLAREDGE_REFRESH_TOKEN`,
   `SOLAREDGE_SITE_ID` en `SOLAREDGE_GH_PAT` (classic PAT met repo-scope;
   geroteerde refresh-tokens worden automatisch teruggezet in het secret,
   net als bij Tesla. Een refresh-token verloopt na 14 dagen ongebruik).

De workflow "SolarEdge status" (`solaredge-status.yml`) start je **alleen handmatig**
(workflow_dispatch, bv. via het SolarEdge-bolletje in de app) — expres geen cron,
om de free-tier API-credits (2.000/maand) te sparen. De workflow publiceert
`solaredge-status.json`; de app leest dat bestand als tegel. Bij 401 ververst
`scripts/solaredge_status.py` het access token 1x en probeert opnieuw.

## Bron

Prijzen komen van de EnergyZero API. SolarEdge-data komt van de Monitoring
API V2 (zie "SolarEdge-koppeling" hierboven). Met `inclBtw=true` geeft de API de
marktprijs × 1,21 terug: alleen btw, **zonder** energiebelasting (geverifieerd
door de ratio per uur te controleren). De app telt daarom zelf de
energiebelasting (standaard €0,13413/kWh incl. btw, aanpasbaar) en eventuele
leveranciersopslag op; vul beide in zoals ze op je afrekening staan (incl.
btw). Netbeheerkosten zitten sowieso niet in de uurprijzen.

# Stroomprijzen

Dagoverzicht van dynamische stroomprijzen (Nederland) via de publieke
[EnergyZero API](https://api.energyzero.nl), met het goedkoopste aaneengesloten
blok (duur instelbaar) over vandaag en morgen.

## Functies

- Uurprijzen per dag, all-in inclusief btw, met een **datumnavigator** (◀ ▶)
  over de beschikbare dagen en een duidelijke **vandaag**-markering.
- **Verschuifbare tijdlijn** van gisteren t/m morgen: altijd 24 uur in beeld;
  sleep met de muis of swipe op een telefoon, de datumpijlen centreren
  gisteren, vandaag of morgen.
- Staafdiagram met **y-as schaal** (rasterlijnen in €/kWh) en een kleurschaal
  van groen (goedkoop) naar rood (duur).
- Actuele uur gemarkeerd met **nu**.
- **Slider (2–8 uur)** waarmee de duur van het te zoeken blok ingesteld wordt.
- **Actuele prijs** in een venstertje boven het overzicht, ververst elke minuut.
- **Energiebelasting en opslag** invulbaar (inclusief btw), zodat het overzicht
  overeenkomt met je jaareindafrekening. De waarden worden bewaard in je
  browser.
- Samenvattingskaarten: gemiddelde, laagste uur, hoogste uur van de gekozen dag
  en het **goedkoopste blok** over vandaag en morgen vanaf het huidige uur
  (start, eind en gemiddelde prijs).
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
   (het voertuig-PIN uit de Leapmotor-app; required voor remote-commando's).

De workflow "Tesla status" haalt elke 30 minuten de laadstatus op en schrijft
`tesla-status.json`; "Tesla commando" verstuurt `charging-start`,
`charging-stop` of `set-charging-limit` via de REST Fleet API (de Model S is
een legacy-voertuig en ondersteunt het ondertekende commandoprotocol niet).
Zet bij het developer-app op developer.tesla.com de allowed origin
`https://gijs1976.github.io` en de redirect URI
`https://gijs1976.github.io/Stroomprijzen/`.

## Slim laden

Elke auto-tegel heeft een **slim laden**-toggle. Uit (standaard): de auto laadt
meteen bij het aansluiten. Aan: de workflow "Slim laden" (elke 15 minuten)
zorgt dat er alleen in het **goedkoopste blok** geladen wordt tot het
ingestelde doel-SOC. De blokduur is de **echt benodigde laadtijd**: uit de
doel-SOC, de actuele SOC, de accucapaciteit en het laadvermogen. Alleen als
bewust "duur voorgang" is gekozen, of als de benodigde laadtijd niet
berekend kan worden, geldt de duur van de slider:

- Binnen het blok: laden gestart (een slapende auto wordt gewekt).
- Buiten het blok: laden gestopt (nooit gewekt; status-controle wekt de
  Tesla niet).
- Onderweg, niet aangesloten of doel bereikt: niets gedaan.

Per auto wordt ook de **echt benodigde laadtijd** berekend uit de doel-SOC,
de actuele SOC, de accucapaciteit en het laadvermogen. De berekende
laadperiode staat onder de slider (alleen bij auto's met slim laden aan, ook
voor auto's die niet aangesloten zijn)
en wordt in de grafiek gemarkeerd (streepje onder de staaf: blauw = C10,
geel = Max). Is de benodigde laadtijd langer dan de blokduur van de slider,
of past het blok niet vóór de gewenste eindtijd, dan verschijnt bij de slider
de vraag of **SOC** of **duur** voorgang heeft; de keuze wordt per auto
bewaard.

De stand van de toggles, de blokduur, de eindtijden en de keuze worden via
het GitHub-token uit de app in `slim-state.json` bewaard, zodat de workflow ze
kent. Daarnaast staat daar
de accucapaciteit (C10: 28,4 kWh, Tesla: 65 kWh) en het laadvermogen (C10:
3,2 kW, Tesla: 6,5 kW); het werkelijk gemeten vermogen wordt per laadsessie
teruggeschreven (`powerGemeten`) als kalibratie.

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
- De prijzen worden per lokale dag gegroepeerd; het goedkoopste blok is een
  schuivend venster van aaneengesloten uren (stelbaar via de slider) met het
  laagste gemiddelde.

## Ontwikkelen

De rekenlogica staat in `js/prices.js` en wordt getest met de ingebouwde
Node-testrunner:

```bash
node --test
```

## Bron

Prijzen komen van de EnergyZero API. Met `inclBtw=true` geeft de API de
marktprijs × 1,21 terug: alleen btw, **zonder** energiebelasting (geverifieerd
door de ratio per uur te controleren). De app telt daarom zelf de
energiebelasting (standaard €0,13413/kWh incl. btw, aanpasbaar) en eventuele
leveranciersopslag op; vul beide in zoals ze op je afrekening staan (incl.
btw). Netbeheerkosten zitten sowieso niet in de uurprijzen.

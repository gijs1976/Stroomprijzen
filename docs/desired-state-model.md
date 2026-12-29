# Desired-state-model voor C10-communicatie

## Status en scope

Dit document beschrijft de volledige C10-route via GitHub Actions:

- `scripts/c10_adapter.py` bevat de Leapmotor-adapter, alle auto-acties en de beveiligde sessiecache;
- `scripts/c10_driver.py` leest remote state, publiceert observaties en voert commando's geserialiseerd uit;
- `scripts/c10_goal.py` bevat het desired/actual-model en de actie-specifieke bevestigingsregels;
- `scripts/c10_slim.py` berekent de C10-slimbeslissing met de bestaande prijs- en SOC-logica;
- `.github/workflows/c10-driver.yml` draait elke 15 minuten en op handmatige trigger;
- `.github/workflows/c10-desired.yml` persisteert een nieuwe actie vóór de driver start.

De app gebruikt deze route voor C10-status, doel-SOC, wekken, handmatig laden en
slim laden. De oude Leapmotor-status- en commando-workflows zijn verwijderd.
`slim-charging.yml` is alleen nog voor Tesla. Tesla gebruikt nog het model uit
`command-status-model.md`.

**Beide C10-workflows kunnen echte auto-commando's veroorzaken.** `c10-driver.yml`
is niet read-only wanneer slim aan staat of een desired-commando openstaat.
Gebruik voor lokale tests de fake adapter, niet een productierun.

## Architectuur

```text
App of schedule
  ├─ c10-desired.yml: valideer + commit desired/c10.json
  │                    └─ dispatch c10-driver.yml
  └─ c10-driver.yml (concurrency: c10-driver, cancel-in-progress: false)
       ├─ lees desired, actual en instellingen uit slim-state.json
       ├─ meet de auto en publiceer actual/c10.json
       ├─ bereken zo nodig een slim-actie
       ├─ commit die actie eerst als nieuwe desired-versie
       ├─ publiceer running vóór het auto-commando
       ├─ voer de actie uit met dezelfde adapter/sessie
       └─ publiceer confirmed of failed na een verse readback

actual/c10.json
  ├─ volledige C10-status en commandouitslag
  └─ slimDecision: laadblokken, SOC/limiet en reden voor de app
```

Een geannuleerde desired-run laat hoogstens een al gecommitte desired-staat
achter. Een latere run reconcilieert die staat. Een mislukte desired-publicatie
blokkeert het auto-commando.

## Workflows

### `c10-driver.yml`

De driver voert één serialized proces uit:

1. Lees desired, actual en de actuele instellingen.
2. Bij een openstaand commando: reconcilieer dat commando.
3. Anders: meet de auto en publiceer een nieuwe observatie.
4. Bij slim aan en geen openstaand commando: bereken de slimbeslissing.
5. Als die beslissing een actie vraagt: commit eerst desired en voer daarna pas uit.

De workflow heeft een optionele boolean `forceLogin`. Die is uitsluitend bedoeld
voor een expliciete eenmalige volledige login en sessievervanging. Zonder deze
optie volgt na een tokenfout hoogstens één refresh, geen automatische volledige login.

Met de optionele string `cacheKey` herstelt de workflow één exacte Actions-cache in
plaats van de nieuwste sessiecaches. Alleen keys met prefix `c10-session-` zijn
toegestaan. Bij een ontbrekende exacte key stopt de workflow vóór de adapter, zodat
deze herstelroute nooit stilletjes een volledige login start. Een lege `cacheKey`
behoudt het standaardgedrag. Bij `forceLogin` krijgt de client een nieuwe device-id,
zoals bij de eerdere losse loginroute; alleen sessieherstel hergebruikt de bestaande id.

### `c10-desired.yml`

De workflow accepteert:

- `commandId`: uniek ID, of leeg voor automatische generatie;
- `action`: `set-goal`, `wake`, `charging-start`, `charging-stop` of `cap-limit`;
- `goalSoc`: integer 50 t/m 100, verplicht bij `set-goal`; gebruik `0` bij andere acties;
- `capSoc` en `baseChargeLimit`: integers 50 t/m 100, verplicht bij `cap-limit`; gebruik `0` bij andere acties.
  De workflow geeft alleen de velden voor de gekozen actie door; `0` wordt bij een verplichte actie geweigerd;
- `commandSource`: `manual` of `slim`;
- `requestedAt`: ISO-tijd, of leeg voor nu.

De volgorde is verplicht: desired valideren en committen, pushen, en pas daarna
de driver dispatchen. De desired-workflow heeft eigen concurrency `c10-desired`.
Push-conflicten stoppen de run in plaats van een andere desired-staat te overschrijven.

## Sessie en geheimen

De adapter gebruikt `leapmotor-api==0.6.0`. Het certificaatarchief `v1.0.0.zip`
wordt gecontroleerd met SHA-256:
`8aa7fa9a56ca3d53e21301a57604b450bee75b3aafd06cd3492ee09dfc87b6cc`.

De Actions-cache staat buiten de repository in:

- `/tmp/stroomprijzen-c10-session` voor de cache;
- `/tmp/stroomprijzen-c10-work` voor tijdelijke werkkopieën;
- `/tmp/stroomprijzen-c10-certs` voor de statische app-certificaten.

De cache bevat access- en refresh-tokens, sign-materiaal en het accountcertificaat
met privésleutel. Deze bestanden staan buiten Git en Pages, hebben modus `600`
en worden niet in status-JSON of logs geprint.

Bij een geldige cache herstelt de adapter token, device-id, sign-materiaal en
accountcertificaat. Een tokenfout geeft één expliciete refresh en één nieuwe
poging. Een mislukte refresh wordt niet door een blind loginretry gemaskeerd.
Bij de standaardroute start een ontbrekende/ongeldige cache of expliciete
`forceLogin` een volledige login. Na een succesvolle login of refresh slaat de adapter
de nieuwe sessie onmiddellijk op, omdat een refresh token roteert; de workflow uploadt
die sessie ook als een latere stap faalt. Een mislukte login of refresh wordt nooit
opgeslagen. Zonder zo’n tussentijdse authenticatiewijziging slaat de workflow de sessie
alleen op na een afgerond proces zonder exception en zonder `failed` of `stale`.
Bij fouten logt de driver alleen het API-label, numerieke HTTP-/API-codes en een
allowlist- of categorietekst; raw response-body’s en credentials worden niet gelogd.

## Gegevensmodel

### Desired

```json
{
  "car": "c10",
  "desiredVersion": 2,
  "target": {
    "goalSoc": 97,
    "source": "manual",
    "updatedAt": "2026-12-29T12:00:00+00:00"
  },
  "manual": {
    "commandId": "slim-cap-1",
    "action": "cap-limit",
    "capSoc": 94,
    "baseChargeLimit": 97,
    "requestedAt": "2026-12-29T12:05:00+00:00",
    "source": "slim",
    "baseStatusVersion": 8
  },
  "slim": {
    "enabled": true
  }
}
```

- `target` is het persistente doel en verandert alleen bij `set-goal`.
- `manual` bevat het actieve commando. Na afronding blijft het als historie staan;
  `completedDesiredVersion` voorkomt opnieuw uitvoeren.
- Bij oude doelcommando's zonder `action` geldt `set-goal` als default.
- `commandId` is uniek. Een exacte retry is idempotent; hergebruik voor een andere
  actie of waarde wordt geweigerd.
- `desiredVersion` stijgt per nieuwe aanvraag; een oudere `requestedAt` wordt geweigerd.
- `baseStatusVersion` is de actual-versie waarop de aanvraag is gebaseerd.
- `select_goal()` kiest `target`, daarna een handmatig doel en pas daarna slim.

### Actual

Naast de volledige statuspayload bevat actual onder andere:

```json
{
  "statusVersion": 10,
  "sourceRunId": "123456789",
  "lastCommandId": "slim-cap-1",
  "commandStatus": "confirmed",
  "commandAction": "cap-limit",
  "completedDesiredVersion": 2,
  "chargeLimit": 97,
  "rawChargeLimit": 94,
  "slimDecision": {
    "enabled": true,
    "updatedAt": "2026-12-29T12:05:10+00:00",
    "laadblokken": { "uren": [1735032000000], "melding": "", "nodig": 1 },
    "action": "cap-limit",
    "reason": "limiet preventief op 95% (buiten slim uur)",
    "commandId": "slim-cap-1",
    "commandStatus": "confirmed"
  }
}
```

`rawChargeLimit` is altijd de ruwe autowaarde en wordt voor bevestiging gebruikt.
`chargeLimit` mag de persistente doelweergave zijn. `dataTimestamp` is de meettijd
van de auto; `updatedAt` is de readback-tijd. `statusVersion` is monotoon en
`sourceRunId` maakt de writer traceerbaar.

`slimDecision` is de enige bron voor dynamische C10-laadblokken in de app.
`slim-state.json` blijft de bron voor toggles, eindtijden, prioriteiten, min-SOC,
capaciteit en vermogen. De Tesla-workflow schrijft die dynamische C10-velden niet meer.

Bij een terminale observatie verhuizen actieve commandovelden naar `lastCommand`
en wordt `completedDesiredVersion` gezet. `merge_actual()` weigert lagere/gelijke
versies en oudere meet- of readback-tijden. Bij een adapterfout wordt alleen de
exception-klassenaam opgeslagen.

## Commandostaat en bevestiging

Python en JavaScript gebruiken dezelfde kernregels:

| Situatie | Resultaat |
| --- | --- |
| Geen actief commando of afgeronde desired-versie | `idle` |
| Actual-versie is niet nieuwer dan `baseStatusVersion` | `pending` |
| Passend command-ID met `running` | `pending` |
| Passend command-ID met `failed` | `failed` |
| Passend command-ID, `confirmed`, verse readback en passende actiestatus | `confirmed` |
| Passend command-ID, `confirmed`, verse readback en afwijkende actiestatus | `failed` |
| Oude of ontbrekende readback-tijd | `pending` |
| Onafhankelijke verse meting met passende actiestatus | `confirmed` |
| Onafhankelijke meting met afwijkende of oude status | `pending` |

De actiestatus is:

| Actie | Bevestigd wanneer |
| --- | --- |
| `set-goal` | `rawChargeLimit == goalSoc` |
| `cap-limit` | `rawChargeLimit == capSoc` |
| `charging-start` | `charging == true` |
| `charging-stop` | `charging == false` |
| `wake` | `asleep == false` |

Voor een passend command-ID is de readback vers als `updatedAt >= requestedAt`.
Voor een onafhankelijke meting geldt `dataTimestamp >= requestedAt`. Dispatch,
HTTP-succes en Pages zijn geen voertuigbevestiging.

## Driver- en publicatievolgorde

Bij een openstaand commando:

1. Controleer de remote desired-versie.
2. Lees de auto en maak `running`.
3. Bij `cap-limit`: controleer opnieuw de basislimiet én de uit SOC afgeleide cap.
   Bij een wijziging publiceert de driver een verse `failed` actual met `cap stale`;
   er gaat geen auto-commando uit en een latere observatie kan opnieuw beslissen.
4. Controleer desired opnieuw.
5. **Commit en push `running` vóór het auto-commando.** Als dit mislukt, volgt geen commando.
6. Voer de actie uit en poll tot bevestiging of de actie-time-out.
7. Controleer desired nogmaals; een wijziging geeft `stale` en geen eindbevestiging.
8. Publiceer `confirmed` alleen bij een bevestigende meting, anders `failed`.

De time-out is 30 seconden voor goal, wake, start en cap, en 360 seconden voor stop.
De running-time-out voor herstel is 900 seconden; concurrency blijft daarvoor nodig.

Bij een slimbeslissing publiceert de driver eerst de observatie. Daarna commit hij
eventueel een nieuwe desired-versie vóór `running` en het commando. `ActualPublisher`
gebruikt fetch/rebase bij een afgewezen push. `DesiredPublisher` en `c10-desired.yml`
controleren eerst de remote `desiredVersion`: een tussentijdse desired-wijziging stopt de
publicatie; rebase is alleen toegestaan als die basis ongewijzigd is.

## Tests en live validatie

```bash
python3 test/test_c10_goal.py
python3 test/test_c10_adapter.py
python3 test/test_c10_driver.py
python3 test/test_c10_slim.py
python3 test/race_goal_vs_slim.py
node --test test/car-state.test.mjs
node --test test/c10-app-state.test.mjs
```

De tests gebruiken fake clients en adapters. Ze dekken onder andere:

- sessiesave/-restore, modus 600 en geen secrets in summary of status;
- één refresh zonder blind loginretry, onmiddellijke save na succesvolle login/refresh
  en geen save na een mislukte authenticatie;
- alle acties en hun eigen bevestigingsvoorwaarde;
- cap-weigering bij een gewijzigde basislimiet of SOC;
- observatie en desired-publicatie vóór ieder auto-commando;
- remote guards, monotone versies en weigering van late status;
- slimbeslissingen voor cap, start, stop en slim uit;
- app-overgangen pending/confirmed/failed/idle en `slimDecision` in de laadblokken.

Eerder is een echt doel-SOC-commando via deze route live bevestigd, inclusief
running-publicatie en sessiehergebruik. De nieuw toegevoegde wake/start/stop/cap-
acties en de driver-slimketen zijn tot nu toe met fakes getest en vragen nog
een gecontroleerde live validatie vóór ze als bewezen productieroute gelden.

## Huidige invarianten

| Invariant | Status |
| --- | --- |
| Desired vóór ieder auto-commando | Verplicht en getest |
| Alle auto-communicatie via één driver | Geïmplementeerd; oude C10-workflows verwijderd |
| C10-verkeer serialiseren | Concurrency `c10-driver`, geen cancel-in-progress |
| Handmatig vóór slim | Openstaand commando blokkeert een nieuwe slimbeslissing |
| Sessie en device-id hergebruiken | Geïmplementeerd en eerder live bewezen |
| Geen blind loginretry | Eén refresh; volledige login alleen expliciet |
| Eén actual-writer | `actual/c10.json` alleen via `c10-driver.yml` |
| C10-slimstatus zonder gedeelde-schrijfrace | `slimDecision` in actual |
| Running vóór commando publiceren | Verplicht en getest |
| Late status wint niet | Merge, versies, meettijden en remote guards |
| Bestaande app gebruiken | Alle C10-acties gekoppeld |
| Nieuwe acties live bewezen | Nog niet: gecontroleerde validatie blijft nodig |

## Vervolg

Valideer wake, start, stop, cap en de slimketen gecontroleerd met expliciete
actie- en slim-keuze. Migreer daarna Tesla afzonderlijk. `command-status-model.md`
blijft het legacy-model voor Tesla en de historie van de C10-fasen beschrijven.

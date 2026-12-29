# Desired-state-model voor C10-communicatie

## Status en scope

Dit document beschrijft de echte **backend-slice voor C10-status en handmatig
doel-SOC** via GitHub Actions:

- `scripts/c10_adapter.py` bevat de Leapmotor-adapter en beveiligde sessiecache;
- `scripts/c10_driver.py` leest remote state, reconcilieert en publiceert actual;
- `scripts/c10_goal.py` bevat het desired/actual-model en de fake adapter;
- `.github/workflows/c10-driver.yml` pollt en reconcilieert;
- `.github/workflows/c10-desired.yml` persisteert een nieuw doel en dispatcht daarna.

De app is gekoppeld voor C10-status en doel-SOC. `js/app.js` importeert
`js/car-state.js`, leest `actual/c10.json` en `desired/c10.json` samen en
bevestigt een doel via de commandostaat. Het statusbolletje dispatcht
`c10-driver.yml`; een doelwijziging dispatcht `c10-desired.yml`.

Tesla en de C10-acties wekken, handmatig laden en slim laden gebruiken tijdelijk
de oude workflows. Deze bridge dispatcht na de oude actie ook de nieuwe driver,
zodat de app niet langer `leap-status.json` leest en er één C10-statusbron is.
Voor de doelweergave leest de driver tijdens de bridge de actuele slim-toggle uit
`slim-state.json`; die overschrijft de bij initialisatie vastgelegde desired-waarde.
De oude Leapmotor-status- en commando-workflows delen de concurrency-groep
`c10-driver`; `slim-charging.yml` heeft nog een eigen groep.

## Geïmplementeerde architectuur

```text
Handmatige Actions-dispatch
  └─ c10-desired.yml
       ├─ valideer en commit desired/c10.json
       ├─ push desired vóór dispatch
       └─ dispatch c10-driver.yml
                              │
Schedule elke 15 min of handmatige dispatch
                              ▼
                       c10-driver.yml
       concurrency: c10-driver; cancel-in-progress: false
                              │
              ┌───────────────┴────────────────┐
              ▼                                ▼
     Actions-cache buiten de repo       actual/c10.json
     tokens + accountcertificaten       enige writer binnen dit model
              │                                │
              └──────── C10-adapter ───────────┘
                              │
                    raw GitHub / de PWA
```

Een geannuleerde desired-run laat hoogstens een al gecommitte desired-staat achter.
Een latere scheduled run reconcilieert die staat. Een mislukte dispatch na de
desired-push is daarom niet het einde van de aanvraag.

## Workflows

### `c10-driver.yml`

Draait elke 15 minuten en handmatig. Zonder pending doel voert hij een read-only
statusmeting uit. Met een pending handmatig doel reconcilieert hij dat doel.

Voor een read-only livetest dispatch je alleen deze workflow. Er is daarvoor geen
`goalSoc` of commando-input nodig.

### `c10-desired.yml`

Deze handmatige workflow accepteert:

- `commandId`: uniek ID, of leeg voor automatische generatie;
- `goalSoc`: integer 50 t/m 100;
- `requestedAt`: ISO-tijd, of leeg voor nu.

**Deze workflow kan een echt doel-SOC-commando naar de C10 versturen.** Hij wordt
niet gebruikt voor read-only tests. De volgorde is verplicht:

1. desired valideren en lokaal schrijven;
2. desired committen en naar `main` pushen;
3. pas daarna `c10-driver.yml` dispatchen.

De desired-workflow heeft eigen concurrency `c10-desired`. Bij een afgewezen push
volgt fetch en rebase, maximaal drie pushpogingen. Een conflict stopt de workflow
in plaats van een andere desired-staat stilzwijgend te overschrijven.

## Sessie en geheimen

De adapter gebruikt `leapmotor-api==0.6.0`. Het certificaatarchief `v1.0.0.zip`
wordt gecontroleerd met SHA-256:
`8aa7fa9a56ca3d53e21301a57604b450bee75b3aafd06cd3492ee09dfc87b6cc`.

De Actions-cache staat op het runner-bestandssysteem in:

- `/tmp/stroomprijzen-c10-session` voor de cache;
- `/tmp/stroomprijzen-c10-work` voor tijdelijke werkkopieën;
- `/tmp/stroomprijzen-c10-certs` voor de statische app-certificaten.

De cache bevat access- en refresh-tokens, sign-materiaal en het accountcertificaat
met privésleutel. Deze bestanden:

- staan buiten de repository en worden niet gecommit;
- komen niet in GitHub Pages of status-JSON;
- hebben modus `600`;
- worden nooit in logs geprint.

Cachekeys bevatten `github.run_id` en `github.run_attempt`; restore gebruikt de
prefix `c10-session-`. Bij een geldige cache herstelt de adapter token,
device-id, sign-materiaal en accountcertificaat zonder volledige login. De
bibliotheek kan bij tokenverloop de refresh-token gebruiken. Bij een doelcommando
volgt na een tokenfout één expliciete refresh en één nieuwe poging; een mislukte
refresh wordt niet door een blind loginretry gemaskeerd.

Een beschadigde of onvolledige cache wordt niet gebruikt en kan een nieuwe login
vereisen. De oude workflows gebruiken deze cache niet. Die kunnen de sessie nog
steeds verstoren en `slim-charging.yml` kan nog overlappen; volledige
sessieserialisatie voor alle C10-verkeer is pas na de latere migratie bereikt.

## Gegevensmodel

### Desired

```json
{
  "car": "c10",
  "desiredVersion": 1,
  "target": {
    "goalSoc": 100,
    "source": "manual",
    "updatedAt": "2026-12-29T11:59:00+00:00"
  },
  "manual": {
    "commandId": "manual-100",
    "goalSoc": 100,
    "requestedAt": "2026-12-29T11:59:00+00:00",
    "source": "manual",
    "baseStatusVersion": 4
  },
  "slim": {}
}
```

- `target` is het persistente doel en blijft ook na commando-afronding bestaan.
  Bij initialisatie zonder commando is `manual` leeg; er wordt dan geen nepcommando
  bevestigd.
- `manual` bevat het actuele commando. `completedDesiredVersion` in actual voorkomt
  dat een afgerond commando bij iedere poll opnieuw wordt uitgevoerd.
- `commandId` is uniek. Een exacte retry is idempotent; hergebruik voor een ander
  doel wordt geweigerd.
- `goalSoc` is een integer van 50 t/m 100.
- `desiredVersion` stijgt bij elke nieuwe handmatige aanvraag.
- Een oudere `requestedAt` wordt geweigerd.
- `baseStatusVersion` is de actual-versie waarop de aanvraag is gebaseerd.
- `select_goal()` kiest `target`, daarna een nog actief handmatig doel en pas daarna
  slim. De bridge voor oude slim-runs gebruikt dezelfde keuze.

### Actual

```json
{
  "car": "c10",
  "statusVersion": 6,
  "sourceRunId": "123456789",
  "lastCommandId": "manual-100",
  "commandStatus": "confirmed",
  "completedDesiredVersion": 1,
  "lastCommand": {
    "commandId": "manual-100",
    "commandStatus": "confirmed"
  },
  "chargeLimit": 100,
  "rawChargeLimit": 100,
  "soc": 90,
  "charging": false,
  "plugged": true,
  "dataTimestamp": "2026-12-29T12:00:05+00:00",
  "updatedAt": "2026-12-29T12:00:06+00:00"
}
```

Naast de protocolvelden bewaart actual de volledige statuspayload, zoals SOC,
laadstatus, vermogen, bereik en slaapstatus. `dataTimestamp` is de meettijd van de
auto en kan bij cached of slapende data oud zijn. `updatedAt` is de tijdaanduiding
van de geslaagde status-readback; zonder die tijd valt de driver terug op de
run-tijd. `statusVersion` is monotoon en `sourceRunId` maakt de writer traceerbaar.
`rawChargeLimit` is altijd de ruwe autolimiet en wordt voor goalbevestiging gebruikt.
`chargeLimit` mag daarnaast de doelweergave voor de app zijn; die twee waarden
worden nooit door elkaar gehaald.

`lastCommandId`, `commandStatus` en `error` zijn optioneel. Bij een terminale
observatie verhuizen ze naar `lastCommand` en wordt `completedDesiredVersion` gezet.
Daarna is de commandostaat `idle`, terwijl `target` en de historische uitslag
bewaard blijven. Een nieuwe `desiredVersion` start een nieuw commando.

Bij een adapterfout wordt alleen de exception-klassenaam opgeslagen, niet de ruwe
foutmelding. `merge_actual()` weigert lagere/gelijke versies, oudere meettijden en
oudere readback-tijden.

## Commandostaat

Python en JavaScript gebruiken dezelfde kernregels:

| Situatie | Resultaat |
| --- | --- |
| Geen handmatig doel | `idle` |
| `completedDesiredVersion >= desiredVersion` | `idle` |
| Actual-versie is niet nieuwer dan `baseStatusVersion` | `pending` |
| Passend command-ID met `running` | `pending` |
| Passend command-ID met `failed` | `failed` |
| Passend command-ID, `confirmed`, verse readback en juiste limiet | `confirmed` |
| Passend command-ID, `confirmed`, verse readback en afwijkende limiet | `failed` |
| Passende bevestiging met oude of ontbrekende readback-tijd | `pending` |
| Ander command-ID, nieuwere versie en verse auto-meting met juiste limiet | `confirmed` |
| Ander command-ID met afwijkende limiet of oude auto-meting | `pending` |

Voor een passend command-ID is de readback vers als `updatedAt >= requestedAt`.
Die tijd komt uit de geslaagde statusreadback ná `set_goal()`, niet uit de mogelijk
oude `collectTime` van de auto. Voor een onafhankelijke meting zonder passend
command-ID blijft de regel `dataTimestamp >= requestedAt`. Zo bevestigt cached
auto-data een expliciet commando niet op basis van haar oude meettijd, maar kan
een geslaagde readback dat commando wél bevestigen. Voor iedere bevestiging of
fout moet `statusVersion > baseStatusVersion` gelden. Dispatch, HTTP-succes en
Pages zijn geen voertuigbevestiging.

## Driver- en publicatievolgorde

De driver leest desired en actual via `git ls-tree` en `git show` van `origin/main`.
Alleen een werkelijk ontbrekend bestand krijgt een lege default; een Git- of
JSON-fout stopt de run.

Bij een pending doel:

1. Controleer de remote desired-versie.
2. Lees de auto en maak `running`.
3. Controleer desired opnieuw.
4. **Commit en push `running` vóór `set_goal()`.** Als dit mislukt, volgt geen
   autocommando.
5. Zet het doel en lees de auto opnieuw.
6. Controleer desired nogmaals; een wijziging geeft `stale` en geen eindbevestiging.
7. Publiceer `confirmed` alleen bij een bevestigende meting, anders `failed`.

De running-publicatie voorkomt dat een cancel direct tot een dubbel commando leidt.
Een volgende run ziet `running` en wacht; na 900 seconden is herstel mogelijk. Die
timeout is geen bewijs dat een oude run gestopt is, daarom blijft concurrency nodig.

Zonder pending commando—of na een eerdere bevestiging/fout—voert de driver een
read-only observatie uit. `ActualPublisher` commit en pusht actual met fetch/rebase
bij een afgewezen push. De nieuwe concurrency-groep en het enkele actual-bestand
vormen de writer-grens; externe handmatige wijzigingen vallen buiten dat contract.

## Tests

```bash
python3 test/test_c10_goal.py
python3 test/test_c10_adapter.py
python3 test/test_c10_driver.py
python3 test/test_c10_bridge.py
node --test test/car-state.test.mjs
node --test test/c10-app-state.test.mjs
```

De tests gebruiken fake clients en adapters. Ze dekken onder andere:

- sessiesave/-restore zonder nieuwe login en met bestandsmodus 600;
- geen wachtwoord of PIN in de cache en geen secrets in de summary;
- tokenrefresh zonder blind loginretry;
- read-only observaties en behoud van een eerdere commandouitslag;
- remote desired-guards en weigering van late status;
- verse readback bij oude auto-data en weigering van een oude readback;
- persistent target, commando-afronding en raw/display-scheiding;
- running-publicatie vóór het commando en blokkade bij een mislukte push;
- desired-commit vóór dispatch en gedeelde concurrency met oude C10-runs;
- app-overgangen pending/confirmed/failed/idle, raw-weergave bij een fout en
  het wachten op verse actual na wekken.

De bestaande fake-CLI blijft beschikbaar:

```bash
python3 scripts/c10_goal.py desired \
  --desired-file /tmp/c10-desired.json \
  --actual-file /tmp/c10-actual.json \
  --command-id manual-100 \
  --goal-soc 100 \
  --requested-at 2026-12-29T11:59:00Z

python3 scripts/c10_goal.py run \
  --desired-file /tmp/c10-desired.json \
  --actual-file /tmp/c10-actual.json \
  --source-run-id fake-run
```

## Invarianten en huidige grenzen

| Invariant | Status |
| --- | --- |
| Desired vóór dispatch persisteren | Geïmplementeerd in `c10-desired.yml` |
| Desired-updates serialiseren | Eigen concurrency plus push/rebase; conflicten stoppen |
| Handmatig vóór slim | Desired-target en active-command guard actief; oude slim-bridge blijft |
| Eén driver per auto | Nieuwe driver voor status/doel; overige C10-acties vormen een tijdelijke bridge |
| Alle C10-verkeer serialiseren | Nog niet: slim heeft een eigen groep |
| Sessie en device-id hergebruiken | Geïmplementeerd voor de nieuwe driver |
| Geen login per poll | Nieuwe driver herstelt de cache; oude workflows doen nog volledige logins |
| Eén actual-writer | `actual/c10.json` alleen via `c10-driver.yml` |
| Monotone versie en traceerbare bron | Aanwezig en getest |
| Running vóór commando publiceren | Verplicht en getest |
| Late status wint niet | Merge, versies, meettijden en remote guards |
| Echte doelcommando's | Via `c10-desired.yml` live bevestigd, inclusief sessiehergebruik |
| Bestaande app gebruiken | C10-status en doel gekoppeld; overige acties via de bridge |

## Vervolg

De volgende stap is migratie van de overige C10-acties en slim laden naar de
nieuwe driver. Pas daarna kunnen de oude C10-workflows en bridge worden
verwijderd; Tesla volgt afzonderlijk. `docs/command-status-model.md` beschrijft
het oude model en de tijdelijke bridge.

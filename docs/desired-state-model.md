# Desired-state-model voor auto-communicatie

## Status en scope

Dit document beschrijft de nieuwe richting voor betrouwbare auto-communicatie via
GitHub. De huidige implementatie is een **geïsoleerde verticale slice voor het
handmatige doel-SOC van de C10**:

- `scripts/c10_goal.py` bevat het desired/actual-model, de reconciliatie en een
  fake adapter;
- `js/car-state.js` bevat dezelfde commandostaat-regels voor een latere UI-koppeling;
- `test/test_c10_goal.py` en `test/car-state.test.mjs` testen het model zonder auto-API.

De slice is **niet** gekoppeld aan `js/app.js`, bestaande workflows of GitHub Pages.
Er is geen echte C10-adapter en geen nieuwe workflow actief. Bestaande polling,
Tesla, slim laden, wekken en handmatig laden blijven ongewijzigd. Er worden door
deze code geen echte auto-commando's verstuurd.

## Beoogde GitHub-architectuur

```text
PWA
  └─ gewenste staat persisteren
       └─ desired/c10.json
              │
              ▼
       dispatch c10-driver
              │
              ▼
       c10-driver.yml
       concurrency: c10-driver
              │
              ├─ herbruikbare sessie en device-id
              ├─ C10-adapter
              └─ actual/c10.json ← enige statuswriter voor C10
              │
GitHub Pages / raw GitHub ◄── PWA
```

De gewenste staat wordt vóór de dispatch opgeslagen. Een geannuleerde, late of
mislukte driver-run verandert die aanvraag niet; een latere run kan opnieuw
reconciliëren. Handmatige gewenste staat heeft voorrang op slim gewenste staat,
onafhankelijk van de volgorde waarin workflows starten.

Dit is het doelbeeld. De huidige slice implementeert de lokale state-overgangen en
fake driver, maar nog niet de dispatch, Actions-concurrency, sessiecache of
definitieve GitHub-publicatie.

## Gegevensmodel

### Desired

```json
{
  "car": "c10",
  "desiredVersion": 1,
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

- `commandId` identificeert één aanvraag en moet uniek zijn. Een exacte retry
  geeft dezelfde desired-state terug; hergebruik voor een ander doel wordt geweigerd.
- `goalSoc` is een integer van 50 t/m 100.
- `requestedAt` is een ISO-tijd met tijdzone; een naïeve tijd wordt als UTC gelezen.
- `desiredVersion` wordt bij elke nieuwere handmatige aanvraag verhoogd.
- Een aanvraag met een oudere `requestedAt` dan het huidige handmatige doel wordt
  geweigerd.
- `baseStatusVersion` is de actual-versie waarop de aanvraag is gebaseerd.
- `select_goal()` kiest een handmatig doel vóór een ingeschakeld slim doel.

### Actual

```json
{
  "car": "c10",
  "statusVersion": 6,
  "sourceRunId": "123456789",
  "lastCommandId": "manual-100",
  "commandStatus": "confirmed",
  "chargeLimit": 100,
  "soc": 90,
  "dataTimestamp": "2026-12-29T12:00:05+00:00",
  "updatedAt": "2026-12-29T12:00:06+00:00",
  "error": "optioneel"
}
```

- `statusVersion` is monotoon binnen de enige gezaghebbende C10-statuswriter.
- `sourceRunId` maakt de publicerende driver-run traceerbaar.
- `dataTimestamp` is de meettijd van de auto, niet de publicatietijd.
- `updatedAt` is het moment waarop de driver de actual-state bijwerkte.
- `lastCommandId` en `commandStatus` koppelen de meting aan een commando.
- `commandStatus` is `running`, `confirmed` of `failed`.
- Bij een adapterfout wordt alleen de exception-klassenaam opgeslagen, niet de
  ruwe foutmelding. Die kan gevoelige sessiedetails bevatten.

`merge_actual()` weigert een kandidaat met een lagere of gelijke `statusVersion`
en een kandidaat met een oudere `dataTimestamp`. Het lokale schrijven gebeurt via
een tijdelijke file en `os.replace()`. Dit is nog geen gedistribueerde
compare-and-swap: definitieve veiligheid vereist één writer en geserialiseerde
GitHub-publicatie.

## Commandostaat

Zowel Python als JavaScript gebruiken dezelfde regels voor `goalCommandState()` /
`evaluate_command()`:

| Situatie | Resultaat |
| --- | --- |
| Geen handmatig doel | `idle` |
| Actual-versie is niet nieuwer dan `baseStatusVersion` | `pending` |
| Passend command-ID met `running` | `pending` |
| Passend command-ID met `failed` | `failed` |
| Passend command-ID, `confirmed`, verse meting en juiste limiet | `confirmed` |
| Passend command-ID, `confirmed`, verse meting en afwijkende limiet | `failed` |
| Passende bevestiging met oude of ontbrekende meettijd | `pending` |
| Ander command-ID, nieuwere versie en verse meting met juiste limiet | `confirmed` |
| Ander command-ID met afwijkende limiet of oude meting | `pending` |

Een meting is vers als `dataTimestamp >= requestedAt`. Voor iedere bevestiging of
fout moet `statusVersion > baseStatusVersion` gelden. Zo kan een late publicatie
met het juiste command-ID toch niet als nieuwe bevestiging verschijnen.

Een geslaagde workflow-dispatch, een HTTP-succes van GitHub of een bereikbare
Pages-pagina is nooit een voertuigbevestiging. Alleen een gezaghebbende actual-
meting kan `confirmed` opleveren.

## Driver-gedrag in de slice

`run_c10_goal()` weigert eerst een online snapshot die ouder is dan
`baseStatusVersion`. Daarna voert hij voor een handmatig C10-doel deze stappen uit:

1. Stop als de commandostaat al `confirmed` of `failed` is.
2. Bij een passende `running`-status jonger dan 900 seconden: geen nieuw commando.
3. Controleer met `desired_guard()` of de desired-versie nog actueel is.
4. Lees de auto en maak een `running`-actual.
5. Controleer de desired-guard opnieuw vóór `set_goal()`.
6. Zet het doel en lees de auto opnieuw.
7. Controleer de desired-guard nogmaals vóór de definitieve publicatie.
8. Publiceer `confirmed` alleen als de nieuwe meting het doel bevestigt; anders
   `failed`.

Als de desired-versie onderweg wijzigt, is het resultaat `stale` en wordt geen
definitieve bevestiging gepubliceerd. Het commando kan op dat moment al bij de auto
zijn aangekomen; een latere driver moet daarom de nieuwste desired-state opnieuw
reconciliëren. De running-timeout is herstel na een vastgelopen run, geen bewijs
dat een oude run werkelijk gestopt is. Actions-concurrency blijft nodig om twee
actieve drivers te voorkomen.

De slice verwerkt alleen `manual.goalSoc`. `slim` blijft in het desired-document
bewaard en de prioriteit is getest, maar slim-reconciliatie is nog niet gebouwd.

## Fake adapter en lokale acceptatie

De CLI gebruikt uitsluitend `FakeAdapter`:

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

De run print expliciet `fake adapter`. Exitcode 0 betekent `confirmed` of
`pending`; 1 betekent `failed` of een ontbrekend desired-doel; 2 betekent `stale`.
Een `failed`-actual wordt vóór exitcode 1 nog wel opgeslagen. Omgevingsvariabelen
voor tests:

- `FAKE_CHARGE_LIMIT` zet de beginlimiet, standaard 95;
- `FAKE_NO_CHANGE=1` laat de auto het doel niet overnemen;
- `FAKE_FAIL_READ=1` simuleert een leesfout;
- `FAKE_FAIL_SET=1` simuleert een commando-fout.

Draai de acceptatietests met:

```bash
python3 test/test_c10_goal.py
node --test test/car-state.test.mjs
```

Een ontbrekend JSON-bestand mag als lege staat beginnen. Beschadigde JSON geeft
een fout en wordt niet stilzwijgend door een lege staat vervangen.

## Invarianten en implementatiegrens

| Invariant | In deze slice |
| --- | --- |
| Desired vóór dispatch persisteren | CLI scheidt beide stappen; dispatch ontbreekt nog |
| Desired-updates serialiseren | Versie en guard aanwezig; gedistribueerde CAS ontbreekt |
| Handmatig vóór slim | Keuzehelper en test aanwezig; slim-driver ontbreekt |
| Eén driver per auto | Nog niet afgedwongen; vereist Actions-concurrency |
| Sessie en device-id hergebruiken | Nog niet geïmplementeerd |
| Eén actual-writer per auto | Merge-helper aanwezig; GitHub-writer ontbreekt |
| Monotone statusversie en traceerbare bron | Aanwezig en getest |
| Dispatch is geen bevestiging | Aanwezig in model en documentatie |
| Pages is geen bewijs | Nieuwe helper leest alleen expliciete actual-state |
| Late status wint niet | Merge- en state-regels getest; publicatie-CAS ontbreekt |
| Echte auto-commando's | Volledig buiten scope en niet aanwezig |

## Vervolg na afzonderlijke goedkeuring

Pas na een nieuwe expliciete keuze kunnen de volgende stappen volgen:

1. een echte C10-adapter met stabiele sessie en device-id;
2. één geserialiseerde C10-driver en gezaghebbende publicatie;
3. koppeling van de bestaande UI aan deze commandostaat;
4. migratie van C10-polling en daarna Tesla en slim laden;
5. verwijderen van oude commando-, watch- en publicatieworkarounds.

Tot die tijd blijft `docs/command-status-model.md` de beschrijving van het
bestaande productiesysteem.

# Commando- en statusmodel SlimLaden

## Status van dit document

Dit document beschrijft het **oude app-model**, de fase 2 voor het
goal-SOC-/cap-scenario en de tijdelijke C10-bridge. De nieuwe desired-state-backend
staat in [`desired-state-model.md`](desired-state-model.md). C10-status en
doel-SOC gebruiken die backend al in de app; Tesla en de overige C10-acties
gebruiken het hieronder beschreven systeem nog. De oude Leapmotor-status- en
commando-workflows delen de concurrency-groep `c10-driver` met de nieuwe driver
en dispatchen daarna de nieuwe driver voor `actual/c10.json`.

## Architectuur en risico's

De app communiceert niet rechtstreeks met de auto's. De browser start
GitHub-workflows; die workflows roepen de auto-API's aan en publiceren JSON in
de repository. De app leest die JSON vervolgens via de GitHub API, raw GitHub
of GitHub Pages.

Daar zitten vier verschillende tijden en waarheden tussen:

1. de browser vraagt een commando aan;
2. GitHub accepteert en uitvoert de workflow;
3. de auto bevestigt of weigert de gewenste staat;
4. de app leest een gepubliceerde status.

Vóór fase 2 waren die stappen niet aan één command-ID gekoppeld. Daarnaast
schreven meerdere workflows naar dezelfde bestanden:

- `js/app.js` serialiseerde alleen commando's die vanuit de browser komen;
- `scripts/slim_charging.py` voerde via `voer_commando()` ook zelf commando's uit;
- `leapmotor-command.yml`, `tesla-command.yml`, `slim-charging.yml` en de
  statusworkflows publiceerden status- en state-bestanden;
- de publicatie gebruikt nog steeds git-pushes, waardoor een late, oudere
  statusrun een nieuwere stand kan overschrijven.

`pasChargeLimitMonotoon()` in `js/app.js` beschermt alleen `chargeLimit` op de
resterende legacy-route voor Tesla en alleen in de browser. Het beschermt niet
de andere statusvelden en niet de publicatie zelf. `updatedAt` is bovendien de
tijd van een fetch/publicatie, niet noodzakelijk het moment waarop de auto de
waarde bevestigde. Voor C10 levert de nieuwe driver inmiddels één
gezaghebbende, geversionerde `actual/c10.json`; voor Tesla blijft die migratie
nodig.

## Begrippen

### Commandostaat

Elke commando-aanvraag krijgt een uniek `commandId` en doorloopt bij voorkeur
deze staten:

- `requested`: de aanvraag is door de browser of slim-logica gedaan;
- `accepted`: GitHub heeft de workflow geaccepteerd;
- `running`: de workflow voert het commando uit;
- `confirmed`: de auto heeft de gewenste staat gemeld;
- `failed`: de workflow, de auto of een time-out heeft het commando laten
  mislukken.

`accepted` is nooit hetzelfde als `confirmed`. Een HTTP 204 van een dispatch
bewijst alleen dat GitHub de aanvraag heeft aangenomen.

### Statusstaat

Een statuspublicatie krijgt een eigen, monotone `statusVersion` en een
`sourceRunId`. De status bevat waar mogelijk ook `lastCommandId`, zodat de app
kan zien welk commando door deze meting is bevestigd.

- `dataTimestamp`: het moment waarop de auto de gegevens heeft gegenereerd;
- `updatedAt`: het moment waarop de status is opgehaald of gepubliceerd;
- `statusVersion`: de volgorde waarin de gezaghebbende schrijver publiceert.

Een nieuwere `updatedAt` alleen is geen bewijs dat een publicatie nieuwer is
dan een andere run. Ook een Pages-cache mag nooit als bevestiging worden
geïnterpreteerd.

## Invarianten

1. **Eén gezaghebbende commandowachtrij per auto.** Browser en slim-logica
   mogen niet onafhankelijk commando's voor dezelfde auto uitvoeren.
2. **Handmatig heeft voorrang.** Zolang een handmatig commando `requested`,
   `accepted` of `running` is, start slim geen tegenstrijdig commando en
   publiceert slim geen oudere override over dat commando.
3. **Alleen de auto bevestigt.** Een geslaagde dispatch of workflow is op
   zichzelf geen bevestiging van de gewenste autostaat.
4. **Bevestiging is traceerbaar.** De app bevestigt een doel alleen via een
   status met het bijbehorende `commandId`, of via een aantoonbaar latere
   onafhankelijke meting die de gewenste waarde bevestigt.
5. **Publicatie is monotoon.** Een publicatie met een lagere `statusVersion`
   mag een hogere versie niet overschrijven, ook niet als haar git-push later
   aankomt.
6. **De UI volgt de commandostaat.** Het statusbolletje knippert alleen bij
   `requested`, `accepted` of `running`; bij `confirmed` of `failed` stopt het.
7. **Onbekend is niet bevestigd.** Als geen verse status beschikbaar is, toont
   de app een fout of `onbekend`; verouderde Pages-data wordt niet als succes
   gepresenteerd.
8. **Gelijk gedrag, verschillende adapters.** C10 en Tesla delen de
   commandostaat en UI-regels. Auto-specifieke API-verschillen blijven in de
   respectieve commando- en statusadapters.

## Geïmplementeerd in fase 2

- De browser geeft handmatige commando's een unieke `commandId`, `commandSource`
  en `requestedAt`. De pending doelstatus in de app bevat dezelfde commandId;
  de Actions-runnaam maakt die ook zichtbaar.
- Slim dispatcht via `scripts/command_queue.py` naar dezelfde
  `leapmotor-command.yml`- of `tesla-command.yml`-workflow als de browser en
  wacht op de specifieke run. De bestaande concurrency-groep serialiseert
  browser en slim per auto.
- Een niet-afgeronde handmatige run blokkeert een slim-actie. Als de pending
  status niet kan worden gelezen, wordt de slim-actie uit veiligheid overgeslagen.
- Een C10-cap krijgt de limiet mee waarop de slim-beslissing is gebaseerd. Vlak
  voor het commando wordt de werkelijke auto-limiet opnieuw gelezen; bij een
  afwijkende of onbekende waarde volgt geen cap.
- De slim-workflow blijft periodieke auto-status publiceren, maar alleen via een
  merge-guard: een meting die niet nieuwer is dan de online status wint niet.
  Bij `slim-state.json` wint daarnaast de online `limietHerstel`, zodat een oude
  slim-run die niet over een nieuwer handmatig doel heen zet.
- De C10-UI bevestigt een doel nu via `desiredVersion`, `lastCommandId` en de
  commandostaat in `actual/c10.json`, en stopt bij confirmed of failed. Tesla
  gebruikt nog de oude bevestiging via een verse status met de gewenste waarde.
  Een latere slim-cap is voor de C10 geen nieuwe commando-fout: `rawChargeLimit`
  en de persistente doelweergave blijven gescheiden.

## Eerste race-scenario: handmatig doel versus slim cap

### Uitgangspositie

- De C10 heeft SOC 90% en een oude limiet van 95%.
- Slim laden staat aan en het actuele uur valt buiten een slim blok.
- De auto is thuis, aangesloten, wakker en laadt niet.
- De gebruiker zet handmatig de doel-SOC op 98%.

### Mogelijke volgorde vóór fase 2

| Tijd | Actor | Gebeurtenis |
| --- | --- | --- |
| t0 | browser | `set-charging-limit 98` wordt aangevraagd; commando is pending |
| t1 | slim-run | leest de oude status met limiet 95% |
| t2 | slim-run | `beslis()` kiest `cap-limit` op SOC 90% |
| t3 | browser/commando | de auto bevestigt de handmatige limiet 98% |
| t4 | browser/commando | publiceert limiet 98% |
| t5 | oude slim-run | publiceert haar latere, verouderde cap van 90% |

De publicatie vóór fase 2 kent geen command- of statusversie. Daardoor kan de
uiteindelijke JSON op 90% eindigen, terwijl de gebruiker 98% heeft gevraagd en
de app dat mogelijk al als bevestigd heeft getoond.

### Gewenst gedrag

- De slim-run ziet het pending handmatige commando en wacht; of
- een reeds gestarte oude slim-actie wordt bij publicatie afgewezen omdat een
  nieuwer handmatig commando bestaat.

In beide gevallen blijft 98% de gezaghebbende doelwaarde. De app toont
`pending` tot de auto 98% bevestigt en toont een fout als dat niet lukt.

### Acceptatietest

Voer vanuit de repository-root uit:

```bash
python3 test/race_goal_vs_slim.py
```

Het script gebruikt de echte beslissings-, commando- en publicatiehelpers. Alle
GitHub- en auto-API-calls zijn gemockt. Exitcode 0 betekent dat de geteste
invarianten gehouden worden: pending handmatige runs blokkeren slim, een late
cap wordt overgeslagen, Tesla gebruikt zijn eigen gedeelde workflow en de
publicatie-merges bewaren de nieuwere herstel-limiet en auto-status.

## Voorstel voor het gegevensmodel

Dit is een illustratie voor fase 3. `commandId` en `requestedAt` zijn al in
gebruik; de onderstaande statusvelden zijn nog niet geïmplementeerd:

```json
{
  "statusVersion": 42,
  "sourceRunId": 123456789,
  "lastCommandId": "manual-98",
  "dataTimestamp": "2026-12-29T12:00:00+00:00",
  "updatedAt": "2026-12-29T12:00:02+00:00",
  "soc": 90,
  "chargeLimit": 98
}
```

De commandostaat hoort in een apart, expliciet beheerd commandoregister met
eén schrijver of een atomische update. Het huidige `slim-state.json` wordt door
meerdere workflows geschreven en is zonder aanvullende afspraken geen direct
geschikt register.

## Implementatie in kleine fasen

1. **Document en race** — afgerond; het reproductiescript is nu een
   acceptatietest.
2. **Correlatie en serialisatie** — afgerond voor het eerste scenario:
   `commandId`, logging, gedeelde commando-concurrency per auto en handmatige
   prioriteit.
3. **Gezaghebbende publicatie** — open: `statusVersion`, `sourceRunId`,
   `lastCommandId` en centrale weigering van verouderde publicaties.
4. **Gedeelde UI-state-machine** — open: eerst wekken, daarna doel-SOC,
   handmatig laden en slim laden; verwijder pas daarna overbodige watches en
   fallbacklogica.

Een centrale commandobroker wordt pas geïntroduceerd als fase 2 en 3
aantoonbaar niet voldoende zijn. Zo voorkomen we een big-bang-refactor.

## Acceptatiecriteria voor het eerste scenario

- Slim start geen cap terwijl een handmatig doel pending is.
- Een late cap-publicatie kan de nieuwere handmatige waarde niet overschrijven.
- De app markeert de handmatige waarde pas als bevestigd nadat de auto die
  waarde heeft gemeld.
- Bij een mislukt commando stopt het knipperen en verschijnt een fout.
- Hetzelfde model werkt voor Tesla via zijn eigen commando-adapter.

## Buiten scope van deze eerste stap

- Geen wijziging aan prijsberekening, styling of dark mode.
- Geen big-bang-refactor van alle workflows.
- Geen echte auto-commando's als test zonder expliciete toestemming.

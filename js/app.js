import {
  TZ,
  addDays,
  cheapestBlock,
  groupByDay,
  hourLabel,
  localDateKey,
  mapPubliekePrijzen,
  niceScale,
  zonedTimeToUtcMs,
} from "./prices.js?v=449";
import { commandState, goalCommandState, goalTarget } from "./car-state.js?v=449";

const PUBLIC_API_URL = "https://public.api.energyzero.nl/public/v1/prices";
const HOUR_MS = 3600000;
// Stale-drempel van de bolletjes: synchroon met de slim-laden cron (elke 15 min)
const STATUS_STALE_MS = 15 * 60 * 1000;
const CHART_HEIGHT = 162; // moet gelijk zijn aan .bars/.y-axis hoogte in css (10% lager dan 180px)
const ZOOM_LEVELS = [6, 12, 24, 48, 72]; // zichtbare uren per zoomstap (x-as schaal)
const VISIBLE_HOURS_KEY = "stroomprijzen.zoom-hours.v1";
let visibleHours = 24;
try {
  const z = Number(localStorage.getItem(VISIBLE_HOURS_KEY));
  if (ZOOM_LEVELS.includes(z)) visibleHours = z;
} catch {}
const EBT_KEY = "stroomprijzen.energiebelasting.v3";
const OPSLAG_KEY = "stroomprijzen.opslag.v3";
const EBT_AAN_KEY = "stroomprijzen.energiebelasting-aan.v1";
const OPSLAG_AAN_KEY = "stroomprijzen.opslag-aan.v1";
const LEAP_PAT_KEY = "stroomprijzen.github-pat.v1";
const LEAP_DISPATCH_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/c10-driver.yml/dispatches";
const LEAP_DESIRED_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/c10-desired.yml/dispatches";
const LEAP_STATUS_FILE = "actual/c10.json";
const LEAP_DESIRED_FILE = "desired/c10.json";
const ACCU_DISPATCH_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/accu-status.yml/dispatches";
const SOLAREDGE_DISPATCH_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/solaredge-status.yml/dispatches";
const SOLAR_FORECAST_DISPATCH_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/solar-forecast.yml/dispatches";
const TESLA_STATUS_DISPATCH_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/tesla-status.yml/dispatches";
const TESLA_COMMAND_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/tesla-command.yml/dispatches";
const LEAP_SLIM_KEY = "stroomprijzen.leap-slim.v1";
const TESLA_SLIM_KEY = "stroomprijzen.tesla-slim.v1";
const LEAP_WASLADEN_KEY = "stroomprijzen.leap.wasladen.v1";
const TESLA_WASLADEN_KEY = "stroomprijzen.tesla.wasladen.v1";
const LEAP_APPLADEN_KEY = "stroomprijzen.leap.appladen.v1";
const TESLA_APPLADEN_KEY = "stroomprijzen.tesla.appladen.v1";
const LEAP_THUIS_KEY = "stroomprijzen.leap.thuis.v1";
const TESLA_THUIS_KEY = "stroomprijzen.tesla.thuis.v1";
const LEAP_DOEL_KEY = "stroomprijzen.leap-doel.v1";
const TESLA_DOEL_KEY = "stroomprijzen.tesla-doel.v1";
const LEAP_TIJD_KEY = "stroomprijzen.leap-tijd.v1";
const TESLA_TIJD_KEY = "stroomprijzen.tesla-tijd.v1";
const MIN_SOC_KEYS = { leap: "stroomprijzen.min-soc-leap.v1", tesla: "stroomprijzen.min-soc-tesla.v1" };
const MIN_SOC_DEFAULTS = { leap: 50, tesla: 20 }; // C10 min. 50% (kan niet stoppen lager), Max default 20
const LEAP_COMMAND_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/c10-desired.yml/dispatches";
const SLIM_INSTELLINGEN_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows/slim-instellingen.yml/dispatches";
const REPO_CONTENTS_URL = "https://api.github.com/repos/gijs1976/Stroomprijzen/contents";
const REPO_RAW_URL = "https://raw.githubusercontent.com/gijs1976/Stroomprijzen/main";
const DEFAULT_EBT = 0.11085;
const DEFAULT_OPSLAG = 0.02;

const DATE_LABEL_FORMAT = new Intl.DateTimeFormat("nl-NL", {
  timeZone: TZ,
  weekday: "long",
  day: "numeric",
  month: "short", // 3 letters (bv. "dec")
});

const state = {
  days: new Map(),
  selected: null,
  ebt: DEFAULT_EBT,
  opslag: DEFAULT_OPSLAG,
  ebtAan: true,
  opslagAan: true,
  accuHistory: [], // [[t_ms, soc_pct], ...] uit accu-history.json
  accuHistorieAan: true,
  solarForecast: null, // solar-forecast.json (Open-Meteo/pvlib uurprognose zon)
  solaredgeHistory: [], // [[t_ms, kWh], ...] uit solaredge-history.json (gemeten PV per uur)
  pvHistoryAan: true, // gemessen PV-lijn in grafiek
  pvForecastAan: true, // prognoselijn in grafiek
};
const PV_HISTORY_KEY = "stroomprijzen.pv-history.v1";
const PV_FORECAST_KEY = "stroomprijzen.pv-forecast.v1";
const ACCU_HISTORIE_KEY = "stroomprijzen.accu-historie.v1";

let pendingScrollDay = null;

const slimCentraal = {
  slim: { leap: false, tesla: false },
  eindtijd: { leap: "", tesla: "" },
  prioriteit: { leap: "soc", tesla: "soc" },
  powerKw: { leap: 3.5, tesla: 6.5 },
  capKwh: { leap: 28.4, tesla: 65 },
  laatsteSoc: { leap: null, tesla: null },
  laatsteLimiet: { leap: null, tesla: null },
  laatsteSlimStop: { leap: null, tesla: null },
  laatsteSlimStopSoc: { leap: null, tesla: null },
  appLaden: { leap: false, tesla: false },
  teLangzaam: { leap: "", tesla: "" },
  minSoc: { leap: 50, tesla: 20 }, // C10 kan niet stoppen onder 50%; Max default 20
  laadblokken: { leap: null, tesla: null },
  updatedAt: "",
  c10DecisionUpdatedAt: "",
};

const laadBlokken = { leap: null, tesla: null };
const blokFlipTijd = { leap: 0, tesla: 0 };
const doelTijdPending = { leap: null, tesla: null }; //gewijzigde eindtijd, wacht op opslaan-knop
let chartHandtekening = "";
let nowBar = null; // huidige-uur staaf (voor positie 'nu'-label)
let lastLeapData = null;
let lastTeslaData = null;
let lastC10Desired = null;
let lastC10Actual = null;
const LEAP_SOC_KEY = "stroomprijzen.leap-soc.v1";
const TESLA_SOC_KEY = "stroomprijzen.tesla-soc.v1";

// tri-state read voor laatst bekende thuis-status (null = nooit bekend)
function leesThuisKey(key) {
  try {
    const v = localStorage.getItem(key);
    if (v === "1") return true;
    if (v === "0") return false;
  } catch {}
  return null;
}

const el = {
  prevDay: document.getElementById("prev-day"),
  nextDay: document.getElementById("next-day"),
  dateText: document.getElementById("date-text"),
  dateChip: document.getElementById("date-chip"),
  ebt: document.getElementById("energiebelasting"),
  opslag: document.getElementById("opslag"),
  ebtAan: document.getElementById("ebt-aan"),
  opslagAan: document.getElementById("opslag-aan"),
  ebtVeld: document.getElementById("ebt-veld"),
  opslagVeld: document.getElementById("opslag-veld"),
  nowPrice: document.getElementById("now-price"),
  error: document.getElementById("error"),
  installKnop: document.getElementById("install-knop"),
  appRefresh: document.getElementById("app-refresh"),
  installHint: document.getElementById("install-hint"),
  leapStatus: document.getElementById("leap-status"),
  leapText: document.getElementById("leap-text"),
  leapDot: document.getElementById("leap-dot"),
  leapToken: document.getElementById("leap-token"),
  leapPat: document.getElementById("leap-pat"),
  leapPatSave: document.getElementById("leap-pat-save"),
  leapTokenMsg: document.getElementById("leap-token-msg"),
  leapSlim: document.getElementById("leap-slim"),
  teslaSlim: document.getElementById("tesla-slim"),
  leapSlimMsg: document.getElementById("leap-slim-msg"),
  teslaSlimMsg: document.getElementById("tesla-slim-msg"),
  leapMeter: document.getElementById("leap-meter"),
  leapMeterFill: document.getElementById("leap-meter-fill"),
  leapSoc: document.getElementById("leap-soc"),
  teslaMeter: document.getElementById("tesla-meter"),
  teslaMeterFill: document.getElementById("tesla-meter-fill"),
  teslaSoc: document.getElementById("tesla-soc"),
  leapCharge: document.getElementById("leap-charge"),
  leapWake: document.getElementById("leap-wake"),
  leapDoelNu: document.getElementById("leap-doel-nu"),
  leapDoelInput: document.getElementById("leap-doel-input"),
  leapDoelOpslaan: document.getElementById("leap-doel-opslaan"),
  teslaDoelNu: document.getElementById("tesla-doel-nu"),
  teslaDoelInput: document.getElementById("tesla-doel-input"),
  teslaDoelOpslaan: document.getElementById("tesla-doel-opslaan"),
  leapDoelTijd: document.getElementById("leap-doel-tijd"),
  teslaDoelTijd: document.getElementById("tesla-doel-tijd"),
  minSocLeapInput: document.getElementById("min-soc-leap-input"),
  minSocTeslaInput: document.getElementById("min-soc-tesla-input"),
  minSocLeapOpslaan: document.getElementById("min-soc-leap-opslaan"),
  minSocTeslaOpslaan: document.getElementById("min-soc-tesla-opslaan"),
  minSocLeapDefault: document.getElementById("min-soc-leap-default"),
  minSocTeslaDefault: document.getElementById("min-soc-tesla-default"),
  grafiekInfo: document.getElementById("grafiek-info"),
  chartLegend: document.getElementById("chart-legend"),
  settingsKnop: document.getElementById("settings-knop"),
  instellingenDialog: document.getElementById("instellingen-dialog"),
  instellingenSluit: document.getElementById("instellingen-sluit"),
  instellingenKlaar: document.getElementById("instellingen-klaar"),
  teslaCharge: document.getElementById("tesla-charge"),
  teslaWake: document.getElementById("tesla-wake"),
  teslaStatus: document.getElementById("tesla-status"),
  teslaText: document.getElementById("tesla-text"),
  teslaDot: document.getElementById("tesla-dot"),
  summary: document.getElementById("summary"),
  accuStatus: document.getElementById("accu-status"),
  accuDot: document.getElementById("accu-dot"),
  accuHistorie: document.getElementById("accu-historie"),
  accuMeterFill: document.getElementById("accu-meter-fill"),
  accuSoc: document.getElementById("accu-soc"),
  accuPower: document.getElementById("accu-power"),
  accuWaarschuwing: document.getElementById("accu-waarschuwing"),
  accuMarkerDoel: document.getElementById("accu-marker-doel"),
  solaredgeStatus: document.getElementById("solaredge-status"),
  solaredgeCredits: document.getElementById("solaredge-credits"),
  solaredgeWaarschuwing: document.getElementById("solaredge-waarschuwing"),
  solaredgeDot: document.getElementById("solaredge-dot"),
  solaredgeSun: document.getElementById("solaredge-sun"),
  solaredgeText: document.getElementById("solaredge-text"),
  solaredgeForecastText: document.getElementById("solaredge-forecast-text"),
  pvHistoryToggle: document.getElementById("pv-history-toggle"),
  pvForecastToggle: document.getElementById("pv-forecast-toggle"),
  chart: document.getElementById("chart"),
  nowLabel: document.getElementById("now-label"),
  empty: document.getElementById("empty"),
  updated: document.getElementById("updated"),
};

function dayKeys() {
  return [...state.days.keys()].sort();
}

function formatEur(value) {
  return `€${value.toFixed(3).replace(".", ",")}`;
}

function formatClock(utcMs) {
  return hourLabel(utcMs, TZ);
}

function isCurrentHour(point, dayKey) {
  const now = Date.now();
  return dayKey === localDateKey(now, TZ)
    && now >= point.start
    && now < point.start + HOUR_MS;
}

function prijsReeks() {
  const today = localDateKey(Date.now(), TZ);
  const now = Date.now();
  const series = [];
  for (const key of dayKeys()) {
    if (key < today) continue;
    for (const point of state.days.get(key)) {
      if (point.start + HOUR_MS > now) {
        series.push({
          start: point.start,
          price: point.price + state.ebt + state.opslag,
        });
      }
    }
  }
  series.sort((a, b) => a.start - b.start);
  return series;
}

function findCheapestHour() {
  return cheapestBlock(prijsReeks(), 1);
}

function prijsBereik() {
  let maxPrice = 0;
  let minPrice = Infinity;
  for (const key of dayKeys()) {
    for (const point of state.days.get(key)) {
      const allIn = point.price + state.ebt + state.opslag;
      maxPrice = Math.max(maxPrice, allIn);
      minPrice = Math.min(minPrice, allIn);
    }
  }
  return { maxPrice, minPrice, span: Math.max(maxPrice - minPrice, 0.0001) };
}

function staafRatio(point, bereik) {
  const allIn = point.price + state.ebt + state.opslag;
  return Math.min(1, Math.max(0, (allIn - bereik.minPrice) / bereik.span));
}

function rawPunt(startMs) {
  const key = localDateKey(startMs, TZ);
  return (state.days.get(key) ?? []).find((p) => p.start === startMs) ?? null;
}

function volgendeEindtijdMs(tijd, nowMs) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(tijd || "");
  if (!match) return null;
  const uur = Number(match[1]);
  const minuut = Number(match[2]);
  if (uur > 23 || minuut > 59) return null;
  const dagKey = localDateKey(nowMs, TZ);
  const label = `${String(uur).padStart(2, "0")}:${String(minuut).padStart(2, "0")}:00`;
  for (let dag = 0; dag <= 1; dag++) {
    const ms = zonedTimeToUtcMs(`${addDays(dagKey, dag)}T${label}`, TZ);
    if (ms > nowMs) return ms;
  }
  return null;
}

function benodigdeUur(naam) {
  const data = naam === "leap" ? lastLeapData : lastTeslaData;
  const socKey = naam === "leap" ? LEAP_SOC_KEY : TESLA_SOC_KEY;
  let soc = data ? data.soc : null;
  if (soc === null || soc === undefined) {
    soc = slimCentraal.laatsteSoc?.[naam];
  }
  if (soc === null || soc === undefined) {
    try {
      soc = Number(localStorage.getItem(socKey));
    } catch {
      soc = NaN;
    }
  }
  const cap = slimCentraal.capKwh?.[naam];
  // Zelfde effectieve power als in de conflict-projectie (blokVoorAuto):
  // reëel vermogen tijdens laden, anders ingestelde powerKw. Anders krijg je
  // tegenstrijdige meldingen (nodig X uur obv nominaal, maar Y% obv reëel).
  let power = slimCentraal.powerKw?.[naam];
  if (data && data.charging === true && Number(data.powerKw) > 0) power = Number(data.powerKw);
  let doel = data ? data.chargeLimit : null;
  if (doel === null || doel === undefined) {
    doel = slimCentraal.laatsteLimiet?.[naam];
  }
  if (doel === null || doel === undefined) {
    try {
      doel = Number(naam === "leap" ? localStorage.getItem(LEAP_DOEL_KEY) : localStorage.getItem(TESLA_DOEL_KEY));
    } catch {
      doel = NaN;
    }
  }
  if (soc === null || soc === undefined || !Number.isFinite(soc) || !Number.isFinite(doel) || !cap || !power || power <= 0) return null;
  const nodig = ((doel - soc) / 100) * cap / power;
  if (!Number.isFinite(nodig)) return null;
  return Math.max(0, Math.ceil(nodig));
}

function updateGrafiekInfo(leapInfo, teslaInfo) {
  const prijzen = new Map();
  for (const punten of state.days.values()) {
    for (const punt of punten) prijzen.set(punt.start, punt.price);
  }
  const items = [];
  for (const [naam, label] of [["leap", "C10"], ["tesla", "Max"]]) {
    if (!slimCentraal.slim?.[naam]) continue;
    const info = naam === "leap" ? leapInfo : teslaInfo;
    const nodig = info ? info.nodigUur : null;
    const power = slimCentraal.powerKw?.[naam];
    if (!power) continue;
    const kW = String(power).replace(".", ",");
    const duur = nodig !== null && nodig !== undefined ? ` · ±${nodig} uur` : "";
    let gem = "";
    if (info && info.uren.length > 0) {
      const totaal = info.uren.reduce((som, start) => som + (prijzen.get(start) ?? 0), 0);
      const gemWaarde = (totaal + (state.ebt + state.opslag) * info.uren.length) / info.uren.length;
      const kosten = gemWaarde * power * info.uren.length;
      const eur = (waarde) => `€${(Math.round(waarde * 100) / 100).toFixed(2).replace(".", ",")}`;
      gem = ` (${eur(gemWaarde)}/kWh → ${eur(kosten)})`;
    }
    items.push(
      `<span class="ginfo"><span class="swatch ${naam}"></span>${label}: ${kW} kW${duur}${gem}</span>`
    );
    const langzaam = slimCentraal.teLangzaam?.[naam];
    if (langzaam) {
      items.push(`<span class="ginfo waarschuwing">⚠ ${label}: ${langzaam}</span>`);
    }
  }
  el.grafiekInfo.hidden = items.length === 0;
  el.grafiekInfo.innerHTML = items.join("");
}

function goedkopeUren(reeks, aantal) {
  return reeks
    .slice()
    .sort((a, b) => a.price - b.price)
    .slice(0, aantal)
    .map((p) => p.start)
    .sort((a, b) => a - b);
}

function blokVoorAuto(naam) {
  if (!slimCentraal.slim?.[naam]) {
    return { uren: [], duur: 0, nodigUur: benodigdeUur(naam), conflict: false, eindTijd: slimCentraal.eindtijd?.[naam] || "", serverMelding: "", vanServer: false };
  }
  const eindTijd = slimCentraal.eindtijd?.[naam] || "";
  const server = slimCentraal.laadblokken?.[naam];
  const serverTijd = naam === "leap"
    ? slimCentraal.c10DecisionUpdatedAt || slimCentraal.updatedAt
    : slimCentraal.updatedAt;
  const serverMs = Date.parse(serverTijd || "");
  const gebruikServer = server
    && Array.isArray(server.uren)
    && Number.isFinite(serverMs)
    && (!blokFlipTijd[naam] || serverMs >= blokFlipTijd[naam]);
  if (gebruikServer) {
    return {
      uren: server.uren,
      duur: server.uren.length,
      nodigUur: Number.isFinite(server.nodig) ? server.nodig : benodigdeUur(naam),
      conflict: Boolean(server.melding),
      eindTijd,
      serverMelding: server.melding || "",
      vanServer: true,
    };
  }
  const nu = Date.now();
  const reeks = prijsReeks().filter((p) => p.start + HOUR_MS > nu);
  const eindMs = volgendeEindtijdMs(eindTijd, nu);
  const binnen = eindMs ? reeks.filter((p) => p.start + HOUR_MS <= eindMs) : reeks;
  const windowUur = binnen.length;
  const nodig = benodigdeUur(naam);

  let duur = nodig !== null ? nodig : 0;
  let conflict = false;
  if (eindMs && windowUur < duur) {
    conflict = true;
    duur = windowUur; // altijd stoppen op de gekozen eindtijd
  }
  // Y% = verwachte SOC op de eindtijd (reëel vermogen tijdens laden, anders ingestelde powerKw)
  let verwachtSoc = null;
  if (conflict && nodig !== null) {
    const data = naam === "leap" ? lastLeapData : lastTeslaData;
    const power = (data && data.charging && data.powerKw > 0) ? data.powerKw : (slimCentraal.powerKw?.[naam] || 0);
    const socNow = (data && data.soc !== null && data.soc !== undefined) ? data.soc : (slimCentraal.laatsteSoc?.[naam] ?? null);
    const cap = slimCentraal.capKwh?.[naam];
    if (socNow !== null && cap && power > 0) {
      verwachtSoc = Math.max(0, Math.min(100, Math.round(socNow + (duur * power / cap) * 100)));
    }
  }
  // Altijd binnen het eindtijd-venster: laden stopt op de gekozen eindtijd.
  const uren = duur > 0 ? goedkopeUren(binnen, Math.min(duur, binnen.length)) : [];
  return { uren, duur: uren.length, nodigUur: nodig, conflict, eindTijd, serverMelding: "", verwachtSoc, vanServer: false };
}

function renderDateNav() {
  const today = localDateKey(Date.now(), TZ);
  el.dateText.textContent = DATE_LABEL_FORMAT.format(new Date(`${state.selected}T12:00:00Z`));
  if (state.selected === today) {
    el.dateChip.textContent = "vandaag";
    el.dateChip.hidden = false;
  } else if (state.selected === addDays(today, 1)) {
    el.dateChip.textContent = "morgen";
    el.dateChip.hidden = false;
  } else if (state.selected === addDays(today, -1)) {
    el.dateChip.textContent = "gisteren";
    el.dateChip.hidden = false;
  } else {
    el.dateChip.hidden = true;
  }
  el.prevDay.disabled = !state.days.has(addDays(state.selected, -1));
  el.nextDay.disabled = !state.days.has(addDays(state.selected, 1));
}

function goToDay(delta) {
  const target = addDays(state.selected, delta);
  if (!state.days.has(target)) return;
  state.selected = target;
  pendingScrollDay = target;
  chartHandtekening = "";
  renderDateNav();
  render();
}

function renderSummary() {
  const block = findCheapestHour();
  el.summary.innerHTML = "";

  let blockLabel = "GOEDKOOPSTE";
  let blockValue = "–";
  if (block) {
    const blockStart = block.start;
    const blockEnd = blockStart + HOUR_MS;
    const morgen = localDateKey(blockStart, TZ) > localDateKey(Date.now(), TZ);
    blockLabel = `GOEDKOOPSTE (${formatClock(blockStart)} – ${formatClock(blockEnd)}${morgen ? " m" : ""})`;
    blockValue = `${formatEur(block.avg)}/kWh`;
  }

  const cards = [
    {
      label: blockLabel,
      value: blockValue,
      highlight: true,
    },
  ];

  let blockHue = null;
  let blockRatio = null;
  if (block) {
    const punt = rawPunt(block.start);
    if (punt) {
      const ratio = staafRatio(punt, prijsBereik());
      blockHue = 120 - ratio * 120;
      blockRatio = ratio.toFixed(3);
    }
  }

  for (const card of cards) {
    const div = document.createElement("div");
    div.className = "card" + (card.highlight ? " highlight" : "");
    if (card.highlight && blockHue !== null) {
      div.style.setProperty("--hue", String(blockHue));
      div.style.setProperty("--ratio", blockRatio);
    }
    const label = document.createElement("div");
    label.className = "card-label";
    label.textContent = card.label;
    const value = document.createElement("div");
    value.className = "card-value";
    value.textContent = card.value;
    div.append(label, value);
    el.summary.appendChild(div);
  }
}

function zoomChart(richting) { // -1 = inzoomen (minder uren zichtbaar), +1 = uitzoomen
  const idx = ZOOM_LEVELS.indexOf(visibleHours);
  const base = idx === -1 ? ZOOM_LEVELS.indexOf(24) : idx;
  const nieuw = ZOOM_LEVELS[Math.min(ZOOM_LEVELS.length - 1, Math.max(0, base + richting))];
  if (nieuw === visibleHours) return;
  visibleHours = nieuw;
  try { localStorage.setItem(VISIBLE_HOURS_KEY, String(nieuw)); } catch {}
  render();
  // na zoom de 'nu'-staaf weer in het midden zetten
  requestAnimationFrame(() => {
    const sc = el.chart.querySelector(".scroller");
    const nb = el.chart.querySelector(".bar.now");
    if (sc && nb) sc.scrollLeft = nb.offsetLeft - (sc.clientWidth - nb.offsetWidth) / 2;
  });
}

function renderChart() {
  const prevScroller = el.chart.querySelector(".scroller");
  const prevScroll = prevScroller ? prevScroller.scrollLeft : null;

  el.chart.innerHTML = "";
  el.chart.appendChild(el.nowLabel); // label was kind van #chart: na legen weer terugplaatsen
  // SOC-historie-lijn aan? -> klasse op de grafiek zet een witte waas over de
  // staven (zie CSS), zodat de paarse lijn beter afsteekt.
  el.chart.classList.toggle("historie-aan", state.accuHistorieAan);
  const keys = dayKeys();
  if (keys.length === 0) {
    laadBlokken.leap = null;
    laadBlokken.tesla = null;
    el.grafiekInfo.hidden = true;
    return;
  }

  const leapBlokInfo = blokVoorAuto("leap");
  const teslaBlokInfo = blokVoorAuto("tesla");
  laadBlokken.leap = leapBlokInfo;
  laadBlokken.tesla = teslaBlokInfo;
  updateGrafiekInfo(leapBlokInfo, teslaBlokInfo);

  const nuUur = Math.floor(Date.now() / HOUR_MS);
  let prijsSom = 0;
  let prijsMin = Infinity;
  let prijsMax = 0;
  for (const key of keys) {
    for (const punt of state.days.get(key)) {
      const allIn = punt.price + state.ebt + state.opslag;
      prijsSom += allIn;
      prijsMin = Math.min(prijsMin, allIn);
      prijsMax = Math.max(prijsMax, allIn);
    }
  }
  const handtekening = JSON.stringify([
    keys,
    nuUur,
    Math.round(prijsSom * 10000),
    prijsMin,
    prijsMax,
    leapBlokInfo.uren,
    teslaBlokInfo.uren,
    slimCentraal.prioriteit,
    slimCentraal.powerKw,
  ]);
  if (handtekening === chartHandtekening && el.chart.querySelector(".scroller")) return;
  chartHandtekening = handtekening;

  let maxPrice = 0;
  let minPrice = Infinity;
  let totalSlots = 0;
  for (const key of keys) {
    for (const point of state.days.get(key)) {
      const allIn = point.price + state.ebt + state.opslag;
      maxPrice = Math.max(maxPrice, allIn);
      minPrice = Math.min(minPrice, allIn);
      totalSlots += 1;
    }
  }
  const { yMax, step } = niceScale(maxPrice);
  const span = Math.max(maxPrice - minPrice, 0.0001);

  const yAxis = document.createElement("div");
  yAxis.className = "y-axis";
  const divisions = Math.round(yMax / step);
  for (let n = 0; n <= divisions; n++) { // inclusief n=0: de 0-lijn krijgt een label
    const value = Number((n * step).toFixed(2));
    const label = document.createElement("span");
    label.className = "gridline-label";
    label.style.bottom = `${(value / yMax) * 100}%`; // zelfde %-basis als de gridlines in .bars
    label.textContent = `€${value.toFixed(2).replace(".", ",")}`;
    yAxis.appendChild(label);
  }

  const scroller = document.createElement("div");
  scroller.className = "scroller";
  const inner = document.createElement("div");
  inner.className = "chart-inner";
  inner.style.width = `${(totalSlots / visibleHours) * 100}%`;

  const bars = document.createElement("div");
  bars.className = "bars";
  nowBar = null;
  for (let n = 1; n <= divisions; n++) {
    const value = Number((n * step).toFixed(2));
    const line = document.createElement("div");
    line.className = "gridline";
    line.style.bottom = `${(value / yMax) * 100}%`;
    bars.appendChild(line);
  }

  const hours = document.createElement("div");
  hours.className = "hours";

  const days = document.createElement("div");
  days.className = "days";

  const dayStartSlots = new Map();
  const dayBoundarySlots = [];
  let slotIndex = 0;
  for (const key of keys) {
    dayStartSlots.set(key, slotIndex);
    if (slotIndex > 0) dayBoundarySlots.push({ key, slot: slotIndex });
    for (const point of state.days.get(key)) {
      const adjusted = point.price + state.ebt + state.opslag;
      const ratio = Math.min(1, Math.max(0, (adjusted - minPrice) / span));
      const bar = document.createElement("div");
      bar.className = "bar";
      const leapIn = leapBlokInfo.uren.includes(point.start);
      const teslaIn = teslaBlokInfo.uren.includes(point.start);
      if (leapIn) bar.classList.add("blok-leap");
      if (teslaIn) bar.classList.add("blok-tesla");
      if (isCurrentHour(point, key)) {
        bar.classList.add("now");
        nowBar = bar;
      }
      bar.style.setProperty("--height", `${Math.min(100, Math.max(0, (adjusted / yMax) * 100))}%`);
      bar.style.setProperty("--hue", `${120 - ratio * 120}`);
      bar.style.setProperty("--ratio", ratio.toFixed(3));

      const fill = document.createElement("div");
      fill.className = "bar-fill";
      const blokLabels = [];
      if (leapIn) blokLabels.push("C10");
      if (teslaIn) blokLabels.push("Max");
      const blokTekst = blokLabels.length ? `\nLaadblok: ${blokLabels.join(" + ")}` : "";
      const tooltip = `${formatClock(point.start)} – ${formatClock(point.start + HOUR_MS)}\n${formatEur(adjusted)}/kWh${blokTekst}`;
      bar.title = tooltip;
      bar.setAttribute("aria-label", tooltip);
      const priceTag = document.createElement("span");
      priceTag.className = "price-tag";
      priceTag.textContent = formatEur(adjusted);
      bar.append(fill, priceTag);
      bars.appendChild(bar);

      const hour = document.createElement("div");
      hour.className = "hour-label";
      if ((point.start / 60000) % 60 === 0) {
        hour.textContent = formatClock(point.start).slice(0, 2);
      }
      hours.appendChild(hour);

      const daySlot = document.createElement("div");
      daySlot.className = "day-slot";
      if (slotIndex === dayStartSlots.get(key)) {
        daySlot.classList.add("day-label");
        daySlot.textContent = `${key.slice(8, 10)}/${key.slice(5, 7)}`;
      }
      days.appendChild(daySlot);
      slotIndex += 1;
    }
  }

  // SOC-historie van de thuisaccu als lijn door de staven (rechteras = 0-100% SOC)
  let socGetekend = false;
  if (state.accuHistorieAan && state.accuHistory.length > 1 && totalSlots > 0) {
    const baseMs = state.days.get(keys[0])[0].start;
    const pts = state.accuHistory
      .filter(([t]) => t >= baseMs && t <= baseMs + totalSlots * HOUR_MS)
      .map(([t, s]) => `${((t - baseMs) / HOUR_MS).toFixed(3)},${(100 - Math.max(0, Math.min(100, Number(s)))).toFixed(2)}`);
    if (pts.length > 1) {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("class", "soc-line");
      svg.setAttribute("viewBox", `0 0 ${totalSlots} 100`);
      svg.setAttribute("preserveAspectRatio", "none");
      const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      poly.setAttribute("points", pts.join(" "));
      svg.appendChild(poly);
      bars.appendChild(svg);
      socGetekend = true;
    }
  }

  // Gedeelde kW-schaal voor zon-prognose én gemeten PV: max over beide bronnen,
  // netjes afgerond op halve kW (min 0,5). Rechteras = dual use: % (SOC) + kW (PV).
  let pvMaxKw = null;
  {
    let maxKw = 0;
    let heeft = false;
    const prognoseUren0 = state.solarForecast && state.solarForecast.prognoseUren;
    if (Array.isArray(prognoseUren0)) {
      for (const p of prognoseUren0) {
        if (Array.isArray(p) && Number.isFinite(p[3])) { maxKw = Math.max(maxKw, p[3]); heeft = true; }
      }
    }
    if (Array.isArray(state.solaredgeHistory)) {
      for (const p of state.solaredgeHistory) {
        if (Array.isArray(p) && Number.isFinite(p[1])) { maxKw = Math.max(maxKw, p[1]); heeft = true; }
      }
    }
    if (heeft) pvMaxKw = Math.max(0.5, Math.ceil(maxKw * 2) / 2);
  }

  // Verwachte zon-opbrengst als uurprognose-lijn (solar-forecast.json,
  // Open-Meteo weersverwachting via pvlib): alleen uren mét forecast krijgen
  // een punt; geschaald naar 0-100% van pvMaxKw.
  let solGetekend = false;
  const prognoseUren = state.solarForecast && state.solarForecast.prognoseUren;
  if (state.pvForecastAan && Array.isArray(prognoseUren) && prognoseUren.length > 1 && totalSlots > 0 && pvMaxKw !== null) {
    const prog = new Map(); // uur-bucket (t/HOUR_MS) -> kW totaal
    for (const p of prognoseUren) {
      if (Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[3])) {
        prog.set(Math.floor(p[0] / HOUR_MS), p[3]);
      }
    }
    if (prog.size > 1) {
      const baseMsSol = state.days.get(keys[0])[0].start;
      const bucket0 = Math.floor(baseMsSol / HOUR_MS);
      const solPts = [];
      for (let s = 0; s < totalSlots; s++) {
        const kw = prog.get(bucket0 + s);
        if (kw === undefined) continue; // buiten de forecast-horizon: geen punt
        solPts.push({ s, kw });
      }
      if (solPts.length > 1) {
        const points = solPts.map((p) => {
          const pct = Math.max(0, Math.min(100, (p.kw / pvMaxKw) * 100));
          return `${p.s},${(100 - pct).toFixed(2)}`;
        });
        const svgSol = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svgSol.setAttribute("class", "sol-line");
        svgSol.setAttribute("viewBox", `0 0 ${totalSlots} 100`);
        svgSol.setAttribute("preserveAspectRatio", "none");
        const polySol = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
        polySol.setAttribute("points", points.join(" "));
        svgSol.appendChild(polySol);
        bars.appendChild(svgSol);
        solGetekend = true;
      }
    }
  }

  // Gerealiseerde PV-opbrengst (solaredge-history.json, kWh per uur) als
  // groene lijn, op dezelfde kW-schaal als de prognose
  let pvGetekend = false;
  if (state.pvHistoryAan && Array.isArray(state.solaredgeHistory) && state.solaredgeHistory.length > 1 && totalSlots > 0 && pvMaxKw !== null) {
    const pvMap = new Map(); // uur-bucket -> kWh
    for (const p of state.solaredgeHistory) {
      if (Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1])) {
        pvMap.set(Math.floor(p[0] / HOUR_MS), p[1]);
      }
    }
    if (pvMap.size > 1) {
      const baseMsPv = state.days.get(keys[0])[0].start;
      const bucket0 = Math.floor(baseMsPv / HOUR_MS);
      const pvPts = [];
      for (let s = 0; s < totalSlots; s++) {
        const kwh = pvMap.get(bucket0 + s);
        if (kwh === undefined) continue;
        const pct = Math.max(0, Math.min(100, (kwh / pvMaxKw) * 100));
        pvPts.push(`${s},${(100 - pct).toFixed(2)}`);
      }
      if (pvPts.length > 1) {
        const svgPv = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svgPv.setAttribute("class", "pv-line");
        svgPv.setAttribute("viewBox", `0 0 ${totalSlots} 100`);
        svgPv.setAttribute("preserveAspectRatio", "none");
        const polyPv = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
        polyPv.setAttribute("points", pvPts.join(" "));
        svgPv.appendChild(polyPv);
        bars.appendChild(svgPv);
        pvGetekend = true;
      }
    }
  }

  // legenda onder de grafiek voor de getekende lijnen
  if (el.chartLegend) {
    const items = [];
    if (socGetekend) items.push('<span class="legend-dot" style="background:#b388ff"></span> accu SOC');
    if (solGetekend) items.push('<span class="legend-dot" style="background:#ffca28"></span> zon prognose (kW)');
    if (pvGetekend) items.push('<span class="legend-dot" style="background:#66bb6a"></span> PV gemeten (kWh/u)');
    el.chartLegend.innerHTML = items.join('<span class="legend-sep">·</span>');
    el.chartLegend.hidden = items.length === 0;
  }
  // witte waas over de staven zodra minstens één lijn getekend is
  // (SOC paars, PV gemeten groen, PV prognose geel)
  el.chart.classList.toggle("historie-aan", socGetekend || solGetekend || pvGetekend);
  inner.append(bars, hours, days);
  scroller.appendChild(inner);

  const body = document.createElement("div");
  body.className = "chart-body";
  body.appendChild(scroller);
  el.chart.append(yAxis, body);
  // rechteras: dual use — 0-100% (paars, voor de accu-SOC-lijn) én 0-pvMaxKw kW
  // (amber, voor zon-prognose / gemeten PV); beide schalen lopen 0-100% over dezelfde as
  const yAxisRechts = document.createElement("div");
  yAxisRechts.className = "y-axis y-axis-right";
  for (const pct of [100, 50, 0]) {
    const label = document.createElement("div");
    label.className = "gridline-label";
    label.style.bottom = `${pct}%`;
    label.textContent = `${pct}%`;
    if (pvMaxKw !== null) {
      const kwSpan = document.createElement("span");
      kwSpan.className = "kw-label";
      const kw = (pct / 100) * pvMaxKw;
      kwSpan.textContent = ` ${(kw).toFixed(1).replace(".", ",")} kW`;
      label.appendChild(kwSpan);
    }
    yAxisRechts.appendChild(label);
  }
  el.chart.appendChild(yAxisRechts);

  // 'nu'-label ín de scroller-content, gecentreerd boven de huidige staaf:
  // het scrollt automatisch mee en wordt door de scroller-overflow exact
  // op dezelfde plek weggeknipt als de staaf zelf
  if (nowBar) {
    el.nowLabel.hidden = false;
    inner.appendChild(el.nowLabel);
    el.nowLabel.style.setProperty("--hue", nowBar.style.getPropertyValue("--hue") || "0");
    el.nowLabel.style.setProperty("--ratio", nowBar.style.getPropertyValue("--ratio") || "0.5");
    el.nowLabel.style.left = `${nowBar.offsetLeft + nowBar.offsetWidth / 2}px`;
  } else {
    el.nowLabel.hidden = true;
  }

  const slotWidth = scroller.scrollWidth / totalSlots;

  for (const { key, slot } of dayBoundarySlots) {
    const firstBar = bars.children[divisions + slot];
    if (!firstBar) continue;
    const line = document.createElement("div");
    line.className = "day-line";
    line.style.left = `${firstBar.offsetLeft - 1}px`;
    bars.appendChild(line);
  }

  const syncSelectedDay = () => {
    const firstSlot = Math.round(scroller.scrollLeft / slotWidth);
    let current = keys[0];
    for (const key of keys) {
      if (dayStartSlots.get(key) <= firstSlot) current = key;
    }
    if (current !== state.selected) {
      state.selected = current;
      renderDateNav();
      renderSummary();
    }
  };

  let scrollTimer = null;
  scroller.addEventListener("scroll", () => {
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(syncSelectedDay, 150);
  });

  // x-as zoom: ctrl+wiel (desktop) of pinch (touch)
  scroller.addEventListener("wheel", (e) => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    zoomChart(e.deltaY > 0 ? 1 : -1);
  }, { passive: false });
  const pinchPointers = new Map();
  let pinchStart = 0;
  scroller.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "touch") return;
    pinchPointers.set(e.pointerId, e.clientX);
    if (pinchPointers.size === 2) {
      const [a, b] = [...pinchPointers.values()];
      pinchStart = Math.abs(a - b);
    }
  });
  scroller.addEventListener("pointermove", (e) => {
    if (!pinchPointers.has(e.pointerId)) return;
    pinchPointers.set(e.pointerId, e.clientX);
    if (pinchPointers.size === 2 && pinchStart > 0) {
      const [a, b] = [...pinchPointers.values()];
      const dist = Math.abs(a - b);
      if (dist / pinchStart > 1.25) { pinchStart = dist; zoomChart(-1); } // vingers uit elkaar = inzoomen
      else if (dist / pinchStart < 0.8) { pinchStart = dist; zoomChart(1); } // in elkaar = uitzoomen
    }
  });
  const pinchEnd = (e) => { pinchPointers.delete(e.pointerId); if (pinchPointers.size < 2) pinchStart = 0; };
  scroller.addEventListener("pointerup", pinchEnd);
  scroller.addEventListener("pointercancel", pinchEnd);

  const selectBar = (bar) => {
    const already = bar.classList.contains("selected");
    bars.querySelectorAll(".bar.selected").forEach((item) => item.classList.remove("selected"));
    if (!already) bar.classList.add("selected");
  };

  let drag = null;
  scroller.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "touch" || event.button !== 0) return;
    drag = { x: event.clientX, y: event.clientY, scroll: scroller.scrollLeft, moved: false };
    scroller.setPointerCapture(event.pointerId);
    scroller.classList.add("dragging");
  });
  scroller.addEventListener("pointermove", (event) => {
    if (!drag) return;
    if (Math.abs(event.clientX - drag.x) > 5 || Math.abs(event.clientY - drag.y) > 5) drag.moved = true;
    scroller.scrollLeft = drag.scroll - (event.clientX - drag.x);
  });
  const endDrag = (event) => {
    if (drag && !drag.moved) {
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      const bar = hit && hit.closest(".bar");
      if (bar) selectBar(bar);
    }
    drag = null;
    scroller.classList.remove("dragging");
  };
  scroller.addEventListener("pointerup", endDrag);
  scroller.addEventListener("pointercancel", endDrag);

  scroller.addEventListener("click", (event) => {
    if (event.pointerType === "mouse") return;
    const bar = event.target.closest(".bar");
    if (bar) selectBar(bar);
  });

  const targetDay = pendingScrollDay;
  pendingScrollDay = null;
  if (state.days.has(targetDay)) {
    scroller.scrollLeft = dayStartSlots.get(targetDay) * slotWidth;
  } else if (prevScroll !== null) {
    scroller.scrollLeft = prevScroll;
  } else {
    const nowBar = bars.querySelector(".bar.now");
    if (nowBar) {
      scroller.scrollLeft = nowBar.offsetLeft - (scroller.clientWidth - nowBar.offsetWidth) / 2;
    }
  }
}

function renderEmpty(dayKey) {
  el.summary.innerHTML = "";
  el.chart.innerHTML = "";
  el.empty.hidden = false;
  el.empty.textContent = dayKey === localDateKey(Date.now(), TZ)
    ? "Er zijn nog geen prijzen voor vandaag bekend."
    : "Voor deze datum zijn (nog) geen prijzen beschikbaar.";
}

function renderNowPrice() {
  const today = localDateKey(Date.now(), TZ);
  const raw = state.days.get(today) ?? [];
  const now = Date.now();
  const point = raw.find((p) => now >= p.start && now < p.start + HOUR_MS);
  if (!point) {
    el.nowPrice.hidden = true;
    return;
  }
  const price = point.price + state.ebt + state.opslag;
  const nuRatio = staafRatio(point, prijsBereik());
  el.nowPrice.style.setProperty("--hue", String(120 - nuRatio * 120));
  el.nowPrice.style.setProperty("--ratio", nuRatio.toFixed(3));
  el.nowPrice.innerHTML = "";
  const label = document.createElement("span");
  label.className = "now-price-label";
  label.textContent = `ACTUEEL (${formatClock(point.start)} – ${formatClock(point.start + HOUR_MS)})`;
  const value = document.createElement("span");
  value.className = "now-price-value";
  value.textContent = `${formatEur(price)}/kWh`;
  el.nowPrice.append(label, value);
  el.nowPrice.hidden = false;
}

function render() {
  const raw = state.days.get(state.selected) ?? [];
  el.empty.hidden = true;
  renderNowPrice();
  werkAccuWaarschuwingBij();
  if (raw.length === 0) {
    renderEmpty(state.selected);
    return;
  }
  renderSummary();
  renderChart();
}

let lastLeapUpdatedAt = null;
let lastAccuUpdatedAt = null;
let lastAccuSoc = null;
let lastAccuPowerW = null;
let accuPolling = false;
let accuWatchTimer = null;
let lastSolaredgeData = null;
let lastSolaredgeUpdatedAt = null;
let solaredgePolling = false;
let solaredgeWatchTimer = null;
// per bron: door welke actie de lopende statusupdate gestart is
// chargeLimit alleen accepteren van de nieuwste status: een out-of-order publish
// (status-run die vóór een commando in de wachtrij stond) mag de getoonde
// doel-SOC niet terugzetten naar een oude waarde.
const doelStatus = { leap: { waarde: null, at: 0 }, tesla: { waarde: null, at: 0 } };
function pasChargeLimitMonotoon(naam, data) {
  if (!data || !data.updatedAt) return data;
  const st = doelStatus[naam];
  const ms = Date.parse(data.updatedAt) || 0;
  if (st.at && ms < st.at) {
    return { ...data, chargeLimit: st.waarde };
  }
  if (data.chargeLimit !== null && data.chargeLimit !== undefined) {
    st.waarde = data.chargeLimit;
    st.at = ms;
  }
  return data;
}

let leapPolling = false;
let leapWatchStop = null;
let lastTeslaUpdatedAt = null;
let teslaPolling = false;
let teslaCharging = false;
let teslaWasLaden = readWasLaden(TESLA_WASLADEN_KEY);
let teslaStopGezien = false;
let leapCharging = false;
let leapChargePending = null;
let leapBusy = false;
let leapWasLaden = readWasLaden(LEAP_WASLADEN_KEY);
let leapStopGezien = false;
let leapKlaar = false;
let teslaAsleep = false;
let teslaBusy = false;
let teslaKlaar = false;

function readWasLaden(key) {
  try {
    const waarde = localStorage.getItem(key);
    if (!waarde || waarde === "0" || !/^\d{4}-\d{2}-\d{2}T/.test(waarde)) return null;
    return waarde;
  } catch {
    return null;
  }
}

function schrijfWasLaden(key, waarde) {
  try {
    localStorage.setItem(key, waarde || "0");
  } catch {}
}

// Handmatig gestarte sessie: we slaan het STARTTIJDSTIP op (geen simpele "1"),
// zodat een latere slim-stop de claim kan aflossen. Neemt slim de sessie over
// en stopt hij hem, dan is dat een bekend einde — geen "onverwacht gestopt".
function leesAppLaden(key) {
  try {
    const waarde = Number(localStorage.getItem(key));
    return Number.isFinite(waarde) && waarde > 0 ? waarde : 0;
  } catch {
    return 0;
  }
}

function schrijfAppLaden(key, waarde) {
  try {
    if (waarde) localStorage.setItem(key, String(Date.now()));
    else localStorage.removeItem(key);
  } catch {}
}

function appLadenActief(naam, key) {
  const startMs = leesAppLaden(key);
  if (startMs) {
    const slimStop = slimCentraal.laatsteSlimStop?.[naam];
    const stopMs = slimStop ? Date.parse(slimStop) : NaN;
    // Geen slim-stop ná de handmatige start: de handmatige claim geldt nog.
    if (!Number.isFinite(stopMs) || stopMs < startMs) return true;
  }
  return slimCentraal.appLaden?.[naam] === true;
}

function beheerAppLaden(naam, key, data) {
  const klaar = data.soc !== null && data.soc !== undefined
    && data.chargeLimit !== null && data.chargeLimit !== undefined
    && data.soc >= data.chargeLimit;
  if (data.plugged !== true || (data.charging !== true && klaar)) {
    schrijfAppLaden(key, false);
  }
}

function leesThuis(key) {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function schrijfThuis(key, waarde) {
  if (waarde !== true && waarde !== false) return;
  try {
    localStorage.setItem(key, waarde ? "1" : "0");
  } catch {}
}

function tegelTekst(elm, delen, oranjeIndex = -1) {
  elm.textContent = "";
  delen.forEach((deel, index) => {
    if (index) elm.appendChild(document.createTextNode(" \u00b7 "));
    if (index === oranjeIndex) {
      const span = document.createElement("span");
      span.className = "soc-laag";
      span.textContent = deel;
      elm.appendChild(span);
    } else {
      elm.appendChild(document.createTextNode(deel));
    }
  });
}

function onverwachteStop(data, stopGezien, naam, wasLadenTijd, appLaden) {
  if (!appLaden) return false;
  if (data.charging === true) return false;
  if (data.plugged !== true) return false;
  if (data.asleep === true || data.driving === true) return false;
  if (data.soc === null || data.soc === undefined) return false;
  if (data.chargeLimit === null || data.chargeLimit === undefined) return false;
  if (data.soc >= data.chargeLimit) return false;
  if (stopGezien) return false;
  return !slimStopNa(wasLadenTijd, naam);
}

function slimStopNa(wasLadenTijd, naam) {
  const slimStop = slimCentraal.laatsteSlimStop?.[naam];
  if (!slimStop || !wasLadenTijd) return false;
  const stopMs = Date.parse(slimStop);
  const seenMs = Date.parse(wasLadenTijd);
  if (!Number.isFinite(stopMs) || !Number.isFinite(seenMs)) return false;
  // De limiet-stop van de C10 werkt pas na enkele minuten: de status uit dezelfde
  // slim-run kan nog "ladend" tonen (publicatie-race) en de auto laadt soms kort
  // door. Een ladend-tijdstip tot 5 min vóór de slim-stop telt als verklaard.
  return stopMs >= seenMs - 5 * 60 * 1000;
}

const slimStopChecks = new Set();

async function controleerSlimStop(naam, tag, opnieuw) {
  const sleutel = `${naam}:${tag}`;
  if (slimStopChecks.has(sleutel)) return;
  slimStopChecks.add(sleutel);
  try {
    const data = await haalStatusBestand("slim-state.json");
    if (naam === "tesla" && data && data.laatsteSlimStop && typeof data.laatsteSlimStop === "object") {
      slimCentraal.laatsteSlimStop = { ...slimCentraal.laatsteSlimStop, ...data.laatsteSlimStop };
    }
    if (naam === "tesla" && data && data.laatsteSlimStopSoc && typeof data.laatsteSlimStopSoc === "object") {
      slimCentraal.laatsteSlimStopSoc = { ...slimCentraal.laatsteSlimStopSoc, ...data.laatsteSlimStopSoc };
    }
  } catch {}
  opnieuw();
}

function readLeapPat() {
  try {
    return localStorage.getItem(LEAP_PAT_KEY);
  } catch {
    return null;
  }
}

async function haalStatusBestand(bestand) {
  const token = readLeapPat();
  if (token) {
    try {
      const response = await fetch(`${REPO_CONTENTS_URL}/${bestand}?ref=main`, {
        cache: "no-store",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github.raw+json",
        },
      });
      if (response.ok) return await response.json();
    } catch {}
  }
  try {
    const response = await fetch(`${REPO_RAW_URL}/${bestand}?v=${Date.now()}`, { cache: "no-store" });
    if (response.ok) return await response.json();
  } catch {}
  // Pages is alleen de laatste fallback; raw GitHub is verser dan de Pages-cache.
  const response = await fetch(`${bestand}?v=${Date.now()}`, { cache: "no-store" });
  if (!response.ok) return null;
  return await response.json();
}

async function leesLeapState() {
  const [desired, data] = await Promise.all([
    haalStatusBestand(LEAP_DESIRED_FILE),
    haalStatusBestand(LEAP_STATUS_FILE),
  ]);
  if (!desired || !data) throw new Error("C10 desired of actual ontbreekt");
  lastC10Desired = desired;
  lastC10Actual = data;
  return data;
}

async function loadLeapStatus() {
  try {
    const data = await leesLeapState();
    if (!data) {
      if (!lastLeapData) el.leapStatus.hidden = true;
      return null;
    }
    renderLeapStatus(data);
    return data;
  } catch {
    return null;
  }
}

// Resterende laadtijd tot de limiet: C10 geeft minuten (restLaadtijdMin),
// Tesla uren decimaal (restLaadtijdUur). Valt terug op een schatting
// (doel-SOC, accucapaciteit, huidig vermogen) als de API 0/null geeft.
// Geeft bv. "nog 2u15m" terug.
function restLaadtijdTekst(data, naam) {
  let minuten = null;
  if (typeof data.restLaadtijdMin === "number" && data.restLaadtijdMin > 0) {
    minuten = data.restLaadtijdMin;
  } else if (typeof data.restLaadtijdUur === "number" && data.restLaadtijdUur > 0) {
    minuten = data.restLaadtijdUur * 60;
  }
  if (minuten === null && data.charging === true && data.powerKw > 0) {
    const doel = data.chargeLimit ?? slimCentraal.laatsteLimiet?.[naam];
    const cap = slimCentraal.capKwh?.[naam];
    if (data.soc !== null && data.soc !== undefined && doel != null && cap) {
      minuten = (Math.max(0, (doel - data.soc) / 100) * cap) / data.powerKw * 60;
    }
  }
  if (minuten === null || minuten <= 0) return "";
  const uur = Math.floor(minuten / 60);
  const min = Math.round(minuten % 60);
  return `nog ${uur}u${String(min).padStart(2, "0")}m`;
}

// SoC-balk in de auto-tegel (zelfde layout als de accu-tegel: balk links,
// bold SoC-% rechts ervan). Alleen zichtbaar als de auto aangesloten is.
// Bij laden staat het vermogen (kW) in de balk; bij handmatig laden
// (slimladen uit) staat de resterende laadtijd ertussen haakjes achter.
// Meter: balk vanaf links gevuld tot SOC; doelPct = streepje voor het laadplan-doel
function zetMeter(meter, fill, pct, doelPct = null) {
  const pctKlem = `${Math.max(0, Math.min(100, Number(pct)))}%`;
  fill.style.width = pctKlem;
  fill.style.setProperty("--soc", pctKlem); // startpunt voor de flow-animatie
  // laaddoel als indicator-streepje (zelfde stijl als in de thuisaccu-balk)
  const doelMarker = meter.querySelector(".accu-marker-doel");
  if (doelMarker) {
    if (doelPct !== null && doelPct !== undefined) {
      doelMarker.hidden = false;
      doelMarker.style.left = `${Math.min(96, Math.max(4, Number(doelPct)))}%`;
      doelMarker.textContent = `${Math.round(Number(doelPct))}`;
    } else {
      doelMarker.hidden = true;
      doelMarker.textContent = "";
    }
  }
}

function werkCarMeterBij(meter, fill, socEl, data, socLaag, naam) {
  if (!meter || !fill || !socEl) return; // bv. oude index.html in cache
  const soc = data.soc;
  // auto-balk is altijd zichtbaar; vanaf links gevuld tot SOC
  meter.hidden = false;
  socEl.hidden = false;
  const pct = soc === null || soc === undefined ? 0 : Math.max(0, Math.min(100, Number(soc)));
  fill.style.width = `${pct}%`;
  fill.style.setProperty("--soc", `${pct}%`);
  // kleur: laden = pulserend groen, aangesloten én op/boven doel = groen,
  // anders blauw. Bij een nieuw hoger doel (ook pending) dus weer blauw.
  const socBekend = soc !== null && soc !== undefined;
  const doelBekend = socBekend && data.chargeLimit !== null && data.chargeLimit !== undefined;
  const pendingDoel = doelVerwacht[naam];
  const doelBovenSoc = pendingDoel
    ? Number(pendingDoel.waarde) > Number(soc)
    : (doelBekend && Number(data.soc) < Number(data.chargeLimit));
  fill.classList.toggle("laden", data.charging === true);
  fill.classList.toggle("aangesloten", data.charging !== true && data.plugged === true && !doelBovenSoc);
  // stekkericoontje links in de balk:
  // - aangesloten: stekker; bij slim-laden bezig erachter "S (starttijd)"
  // - niet aangesloten + slimladen aan: stekker met kruisje erdoor
  const plugEl = meter.querySelector(".accu-plug");
  const slimAan = naam === "leap" ? el.leapSlim.checked : el.teslaSlim.checked;
  if (plugEl) {
    const uurNu = Math.floor(Date.now() / HOUR_MS) * HOUR_MS;
    const inBlok = slimAan && (laadBlokken[naam]?.uren || []).includes(uurNu);
    const sEl = plugEl.querySelector(".accu-plug-s");
    if (data.plugged === true) {
      plugEl.hidden = false;
      plugEl.classList.remove("plug-off");
      if (sEl) {
        // slimladen aan + aangesloten: "SL (…)" — wachtend = starttijd van laden,
        // bezig = "klaar om xx:xx" (verwachte eindtijd)
        let label = null;
        if (slimAan) {
          if (data.charging === true && inBlok) {
            const klaar = slimKlaarOm(naam, data);
            label = klaar ? `SL klaar om ${klaar}` : "SL";
          } else if (data.charging !== true) {
            const volgende = volgendBlokStart(naam);
            if (volgende !== null) label = `SL om ${formatClock(volgende)}`;
          }
        }
        // kW direct achter de SL-message, zelfde lettertype/kleur (zelfde span);
        // bij handmatig laden (slim uit) ook de resterende laadtijd ertussen haakjes achter
        if (data.charging === true && data.powerKw) {
          const kw = (Math.round(data.powerKw * 10) / 10).toFixed(1).replace(".", ",");
          label = label ? `${label} · ${kw} kW` : `${kw} kW`;
          if (!slimAan) {
            const rest = restLaadtijdTekst(data, naam);
            if (rest) label = `${label} (${rest})`;
          }
        }
        if (label) {
          sEl.hidden = false;
          sEl.textContent = label;
        } else {
          sEl.hidden = true;
        }
      }
    } else if (slimAan) {
      plugEl.hidden = false;
      plugEl.classList.add("plug-off");
      if (sEl) sEl.hidden = true;
    } else {
      plugEl.hidden = true;
      plugEl.classList.remove("plug-off");
      if (sEl) sEl.hidden = true;
    }
  }
  // huis-icoontje rechts naast de stekker; alleen zichtbaar als slimladen aan staat
  const homeEl = meter.querySelector(".accu-home");
  if (homeEl) {
    if (slimAan) {
      homeEl.hidden = false;
      homeEl.classList.toggle("home-off", data.thuis !== true);
    } else {
      homeEl.hidden = true;
      homeEl.classList.remove("home-off");
    }
  }
  socEl.textContent = `${Math.round(pct)}%`;
  socEl.classList.toggle("soc-laag", socLaag);
  const doelMarker = meter.querySelector(".accu-marker-doel");
  if (doelMarker) {
    // Tijdens de bevestigings-pendel de VERWACHTE waarde tonen (anders springt
    // het bolletje terug zodra de eerste (nog oude) status binnenkomt).
    const verwacht = doelVerwacht[naam];
    const limiet = verwacht
      ? verwacht.waarde
      : (data.chargeLimit !== null && data.chargeLimit !== undefined ? data.chargeLimit : null);
    if (limiet !== null) {
      doelMarker.hidden = false;
      doelMarker.style.left = `${Math.min(96, Math.max(4, Number(limiet)))}%`;
      doelMarker.textContent = `${Math.round(Number(limiet))}`;
      doelMarker.classList.toggle("pending", !!verwacht);
    } else {
      doelMarker.hidden = true;
      doelMarker.textContent = "";
      doelMarker.classList.remove("pending");
    }
  }
}

// Plaatsnaam bij geparkeerde auto: coördinaten (al afgerond server-side) via
// BigDataCloud reverse-geocode (gratis, client-side, geen key). Resultaat wordt
// per coördinaat in localStorage gecachet, dus max 1 call per parkeerplek.
const PLAATS_CACHE_KEY = "stroomprijzen.plaatsen.v1";
let plaatsCache = {};
try {
  plaatsCache = JSON.parse(localStorage.getItem(PLAATS_CACHE_KEY) || "{}") || {};
} catch {
  plaatsCache = {};
}
const plaatsen = { leap: null, tesla: null };

// synchrone cache-lookup zodat een refresh direct de plaats toont (de async
// werkPlaatsBij-render kwam anders ná de buitenste render en schreef "Geparkeerd" eroverheen)
function plaatsUitCache(data) {
  if (data.lat === null || data.lat === undefined || data.lon === null || data.lon === undefined) return null;
  return plaatsCache[`${Number(data.lat).toFixed(2)},${Number(data.lon).toFixed(2)}`] || null;
}

function herlaadPlaats(naam) {
  if (naam === "leap" && lastLeapData) renderLeapStatus(lastLeapData);
  if (naam === "tesla" && lastTeslaData) renderTeslaStatus(lastTeslaData);
}

async function haalPlaatsNaam(lat, lon) {
  // 1e keus: BigDataCloud (gratis, client-side). Fallbacks: Nominatim (OSM), Photon.
  try {
    const resp = await fetch(
      `https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=${lat}&longitude=${lon}&localityLanguage=nl`
    );
    if (resp.ok) {
      const j = await resp.json();
      const plaats = j.city || j.locality || j.principalSubdivision || null;
      if (plaats) return plaats;
    }
  } catch {}
  try {
    const resp = await fetch(
      `https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lon}&format=json&accept-language=nl`,
      { headers: { "Accept": "application/json" } }
    );
    if (resp.ok) {
      const j = await resp.json();
      const a = j.address || {};
      return a.city || a.town || a.village || a.municipality || null;
    }
  } catch {}
  try {
    const resp = await fetch(`https://photon.komoot.io/reverse?lat=${lat}&lon=${lon}&lang=nl`);
    if (resp.ok) {
      const j = await resp.json();
      const props = (j.features && j.features[0] && j.features[0].properties) || {};
      return props.city || props.town || props.village || props.municipality || props.county || null;
    }
  } catch {}
  return null;
}

async function werkPlaatsBij(naam, data) {
  const lat = data.lat;
  const lon = data.lon;
  if (lat === null || lat === undefined || lon === null || lon === undefined) return;
  const key = `${Number(lat).toFixed(2)},${Number(lon).toFixed(2)}`;
  const cached = plaatsCache[key];
  if (cached) {
    if (plaatsen[naam] !== cached) {
      plaatsen[naam] = cached;
      herlaadPlaats(naam);
    }
    return;
  }
  const plaats = await haalPlaatsNaam(lat, lon);
  if (!plaats) {
    console.warn(`Plaatsnaam ophalen mislukt voor ${key}; tegel houdt "Geparkeerd"`);
    return;
  }
  plaatsCache[key] = plaats;
  try {
    localStorage.setItem(PLAATS_CACHE_KEY, JSON.stringify(plaatsCache));
  } catch {}
  if (plaatsen[naam] !== plaats) {
    plaatsen[naam] = plaats;
    herlaadPlaats(naam);
  }
}

// renderLeapStatus (C10) en renderTeslaStatus (Max) zijn bewust bijna-kopieen.
// De duplicatie is een bewuste keuze: de verschillen zijn essentiële domeinlogica
// per auto en mogen niet "weggerefactord" worden. Bij wijzigingen in de gedeelde
// logica altijd BEIDE varianten aanpassen. De bewuste verschillen:
// 1. Range: Max valt terug op soc x 3.4 km als rangeKm ontbreekt; de C10 toont
//    alleen de door de auto gerapporteerde rangeKm.
// 2. "Klaar"-detectie: Max accepteert laadstaat "Complete" als fallback wanneer
//    soc/chargeLimit onbekend zijn; de C10 vereist soc én chargeLimit.
// 3. Watch-deadlines (watchLeapStatus/watchTeslaStatus): C10 "stopped" 60 s,
//    anders 240 s; Max 240 s met verwachting, anders 180 s.
// 4. Asleep-check in de charging-verwachting: Max negeert slapende statussen
//    (!data.asleep); de C10-variant heeft die check niet (bekende drift).
// 5. Commando-verschillen (C10 stopt via SOC-limiet >= 50% en kent geen
//    stop-commando; Max via de Fleet API) zitten in scripts/leapmotor_command.py
//    vs scripts/tesla_command.py, niet in deze render-functies.
// 6. Het gedeelde PAT-invoerveld (el.leapToken) wordt alleen in de C10-render
//    verborgen.
function werkC10SlimDecisionBij(data) {
  const decision = data?.slimDecision;
  if (!decision || typeof decision !== "object") return;
  slimCentraal.c10DecisionUpdatedAt = typeof decision.updatedAt === "string" ? decision.updatedAt : "";
  if (decision.laadblokken && Array.isArray(decision.laadblokken.uren)) {
    slimCentraal.laadblokken.leap = {
      uren: decision.laadblokken.uren.filter(Number.isFinite),
      melding: typeof decision.laadblokken.melding === "string" ? decision.laadblokken.melding : "",
      nodig: Number.isFinite(decision.laadblokken.nodig) ? decision.laadblokken.nodig : null,
    };
  }
  for (const [key, value] of [
    ["laatsteSoc", decision.laatsteSoc],
    ["laatsteLimiet", decision.laatsteLimiet],
    ["teLangzaam", decision.teLangzaam],
    ["appLaden", decision.appLaden],
    ["laatsteSlimStop", decision.laatsteSlimStop],
    ["laatsteSlimStopSoc", decision.laatsteSlimStopSoc],
  ]) {
    if (value !== undefined) slimCentraal[key].leap = value;
  }
}

function werkLeapChargeKlasseBij(data, view = data) {
  const status = data || {};
  const meting = view || status;
  const pending = leapChargePending;
  leapCharging = pending ? pending === "charging-start" : meting.charging === true;
  el.leapCharge.classList.toggle("on", leapCharging);
  el.leapCharge.classList.toggle("off", !pending && (status.asleep === true || !(status.plugged || status.charging)));
}

function renderLeapStatus(data) {
  lastLeapData = data;
  verwerkC10DoelState(data);
  werkC10SlimDecisionBij(data);
  beheerAppLaden("leap", LEAP_APPLADEN_KEY, data);
  const wasLadenTijd = leapWasLaden;
  const onverwacht = wasLadenTijd !== null
    && onverwachteStop(data, leapStopGezien, "leap", wasLadenTijd, appLadenActief("leap", LEAP_APPLADEN_KEY));
  if (data.charging === true) {
    leapWasLaden = data.updatedAt || wasLadenTijd;
  } else if (!onverwacht) {
    leapWasLaden = null;
  }
  schrijfWasLaden(LEAP_WASLADEN_KEY, leapWasLaden);
  if (onverwacht) {
    controleerSlimStop("leap", data.updatedAt || String(Date.now()), () => {
      if (lastLeapData) renderLeapStatus(lastLeapData);
    });
  }
  if (data.soc !== null && data.soc !== undefined) {
    try {
      localStorage.setItem(LEAP_SOC_KEY, String(data.soc));
    } catch {}
  }
  // bij null/onbekend: laatst bekende thuis-status als fallback
  const thuis = data.thuis === true ? true : data.thuis === false ? false : leesThuisKey(LEAP_THUIS_KEY);
  schrijfThuis(LEAP_THUIS_KEY, data.thuis);
  const parts = [data.vehicle || "Leapmotor"];
  el.leapToken.hidden = true;
  // Bij aangesloten staat SoC% + vermogen in de balk; tekst houdt dan geen %/kW/Aangesloten
  const leapPlugged = data.plugged === true;
  // Slapende auto: de server stuurt de laatst bekende (oude) data mee. Toon die
  // wel (SOC/locatie/tijd + rood bolletje), maar presenteer de auto niet als
  // "aan het laden" — bij slaap is charging een verouderde waarde.
  const leapView = data.asleep === true
    ? { ...data, charging: false, powerKw: null, restLaadtijdMin: null, restLaadtijdUur: null }
    : data;
  // % staat rechts naast de balk; niet nogmaals in de statusregel
  if (data.rangeKm !== null && data.rangeKm !== undefined) parts.push(`${data.rangeKm} km`);
  if (leapView.charging) {
    parts.push(leapPlugged || !leapView.powerKw ? "Laden" : `Laden (${String(Math.round(leapView.powerKw * 10) / 10).replace(".", ",")} kW)`);
  } else if (onverwacht) {
    parts.push("Laden onverwacht gestopt");
  } else if (data.driving) {
    // net als bij geparkeerd: R (plaatsnaam) via de coördinaten uit de status
    const cl = plaatsUitCache(data);
    if (cl) plaatsen.leap = cl;
    parts.push(plaatsen.leap ? `R (${plaatsen.leap})` : "Rijden");
    werkPlaatsBij("leap", data);
  } else if (data.parked) {
    // Thuis (bestaande thuis-detectie) wint boven de plaatsnaam
    const cl = plaatsUitCache(data);
    if (cl) plaatsen.leap = cl;
    parts.push(thuis === true ? "P (Thuis)" : plaatsen.leap ? `P (${plaatsen.leap})` : "Geparkeerd");
    if (thuis !== true) werkPlaatsBij("leap", data);
  }
  // Toon de fetch-tijd (updatedAt): die verandert bij elke geslaagde status-update.
  // dataTimestamp is het moment dat de auto zélf data stuurde en blijft bij een
  // slapende C10 hangen op de oude waarde.
  const tsBronLeap = data.updatedAt || data.dataTimestamp;
  if (tsBronLeap) {
    const time = new Intl.DateTimeFormat("nl-NL", {
      timeZone: TZ,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date(tsBronLeap));
    parts.push(time);
  }
  lastLeapUpdatedAt = data.updatedAt ?? null;
  el.leapDot.classList.toggle("stale", statusTeOud(lastLeapUpdatedAt, STATUS_STALE_MS));
  tegelTekst(el.leapText, parts, -1);
  werkCarMeterBij(el.leapMeter, el.leapMeterFill, el.leapSoc, leapView,
    data.soc !== null && data.soc !== undefined && data.soc < slimCentraal.minSoc.leap, "leap");
  el.leapText.classList.toggle("waarschuwing", onverwacht);
  const leapOffline = data.asleep === true || data.soc === null || data.soc === undefined;
  el.leapDot.classList.toggle("dot-red", leapOffline);
  el.leapDot.classList.toggle("dot-orange", !leapOffline && thuis !== true);
  const leapMinActief = !leapOffline && el.leapSlim.checked
    && thuis === true && data.plugged === true
    && data.soc !== null && data.soc !== undefined && data.soc < slimCentraal.minSoc.leap;
  const leapWacht = el.leapSlim.checked
    && (leapOffline || thuis !== true || data.plugged !== true);
  el.leapSlim.parentElement.classList.toggle("amber", !leapOffline && (leapView.charging !== true || leapMinActief) && !leapWacht);
  el.leapSlim.parentElement.classList.toggle("red", leapOffline);
  el.leapSlim.parentElement.classList.toggle("oranje", leapWacht && !leapOffline);
  beheerLaadMonitor("leap", leapView);
  werkSessieBij("leap", leapView);
  werkAccuWaarschuwingBij();
  werkAccuPrognoseBij();
  if (leapWacht) {
    const stopTekstLeap = slimStopTekst("leap");
    const volgendeWekLeap = leapOffline ? volgendBlokStart("leap") : null;
    // "niet thuis"/"locatie onbekend"/"niet aangesloten"/"offline" zijn gedekt door
    // de icoontjes in de balk (huisje met streep, stekker-kruisje, rood bolletje)
    // wektijd staat al in de accubalk (SL om xx:xx) — geen melding onder de tegel
    zetSlimMelding(el.leapSlimMsg, stopTekstLeap || null, "slim-msg");
  } else if (leapMinActief) {
    zetSlimMelding(el.leapSlimMsg, `Direct laden tot ${slimCentraal.minSoc.leap}% — daarna start slim laden`, "slim-msg lichtgroen");
  } else if (leapView.charging === true && el.leapSlim.checked && thuis === true && data.plugged === true) {
    const inBlok = (laadBlokken.leap?.uren || []).includes(Math.floor(Date.now() / HOUR_MS) * HOUR_MS);
    if (inBlok) {
      const klaar = slimKlaarOm("leap", data);
      const exp = verwachtSocBijEindtijd("leap", data);
      const eindTijd = slimCentraal.eindtijd?.leap || "";
      zetSlimMelding(el.leapSlimMsg, exp !== null
        ? `Slim laden is bezig \u2014 stopt om ${eindTijd} uur (met ${exp}%)`
        : klaar ? `Slim laden is bezig \u2014 klaar om ${klaar} uur` : "Slim laden is bezig", "slim-msg groen");
    } else {
      // Laadt buiten de slimme uren (bv. handmatig gestart en dan slim aan):
      // de slim-keten stopt het laden nu; hervat in het volgende blok.
      const volgendeLeap = volgendBlokStart("leap");
      zetSlimMelding(el.leapSlimMsg, volgendeLeap !== null
        ? `Slim laden is bezig — laden wordt nu gestopt, hervat rond ${formatClock(volgendeLeap)} uur`
        : "Slim laden is bezig — laden wordt nu gestopt; wachten op goedkope stroom", "slim-msg lichtgroen");
    }
  } else if (el.leapSlim.checked && thuis === true && data.plugged === true) {
    const voltooid = data.charging !== true
      && data.soc !== null && data.soc !== undefined
      && data.chargeLimit !== null && data.chargeLimit !== undefined
      && data.soc >= data.chargeLimit;
    if (voltooid) {
      const kostenInfo = sessiekosten("leap", data);
      const kostenTekst = kostenInfo
        ? ` — ca. ${kostenInfo.energie.toFixed(1).replace(".", ",")} kWh × ${formatEur(kostenInfo.gemPrijs)}/kWh = ${formatEurBedrag(kostenInfo.kosten)}`
        : "";
      zetSlimMelding(el.leapSlimMsg, `Slimme laadsessie voltooid${kostenTekst}`, "slim-msg groen");
    } else {
      // Blok gevonden? dan geeft de accubalk (SL om xx:xx) al genoeg info: geen
      // melding onder de tegel. Nog geen blok: wel melden dat er gezocht wordt.
      const volgendeLeapWacht = volgendBlokStart("leap");
      zetSlimMelding(el.leapSlimMsg, volgendeLeapWacht === null
        ? "Slim laden is bezig — goedkoop blok aan het zoeken" : null, "slim-msg lichtgroen");
    }
  } else {
    zetSlimMelding(el.leapSlimMsg, null);
  }
  verwerkC10ActieState(data);
  werkLeapChargeKlasseBij(data, leapView);
  el.leapWake.hidden = data.asleep !== true;
  // idem: bij pending doel-wijziging (doelVerwacht) sowieso niet klaar
  const klaar = !leapChargePending && !leapCharging && data.plugged === true && !doelVerwacht.leap
    && data.soc !== null && data.soc !== undefined
    && data.chargeLimit !== null && data.chargeLimit !== undefined
    && data.soc >= data.chargeLimit;
  el.leapCharge.classList.toggle("klaar", klaar);
  leapKlaar = klaar;
  const slimBeheert = !leapChargePending && !klaar && el.leapSlim.checked
    && thuis === true && data.plugged === true;
  el.leapCharge.classList.toggle("locked", slimBeheert);
  let vakTitel = klaar
    ? "Laden klaar volgens de auto \u00b7 tik voor statusverversing"
    : slimBeheert
      ? "Slim laden regelt het laden \u2014 zet de toggle uit voor handmatig laden"
      : "Laden starten of stoppen";
  if (leapChargePending) {
    vakTitel = leapChargePending === "charging-start" ? "Laden starten …" : "Laden stoppen …";
    el.leapText.textContent = leapChargePending === "charging-start" ? "Laden wordt gestart…" : "Laden wordt gestopt…";
  }
  el.leapCharge.title = vakTitel;
  el.leapCharge.setAttribute("aria-label", vakTitel);
  if (data.slimDecision?.error) {
    zetSlimMelding(el.leapSlimMsg, `Slim laden kon niet worden berekend (${data.slimDecision.error})`, "slim-msg waarschuwing");
  }
  el.leapStatus.hidden = false;
  minLadenBijOpen("leap");
  if (state.days.size > 0) render();
}

async function forceLeapPoll(dispatch = true, blink = true, reden = "tik op bolletje") {
  if (leapPolling && !leapWatchTimer) {
    // watch-lus was vastgelopen (fout in render); herstellen zodat de klik werkt
    leapPolling = false;
    el.leapDot.classList.remove("polling");
  }
  if (leapPolling) return; // al bezig: tik is dan gewoon no-op (geen melding)
  const token = readLeapPat();
  if (!token) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  leapPolling = true;
  if (blink) el.leapDot.classList.add("polling");
  const before = lastLeapUpdatedAt;
  try {
    if (dispatch) {
      const response = await fetch(LEAP_DISPATCH_URL, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
        },
        body: JSON.stringify({ ref: "main" }),
      });
      if (response.status === 401 || response.status === 403 || response.status === 404) {
        try {
          localStorage.removeItem(LEAP_PAT_KEY);
        } catch {}
        el.leapToken.hidden = false;
        el.leapText.textContent = `Verversen mislukt: GitHub antwoordde ${response.status}. Controleer of het token nog geldig is en de machtiging \u201cActions: read and write\u201d heeft.`;
        el.leapDot.classList.remove("polling");
        leapPolling = false;
        return;
      }
      if (!response.ok) {
        throw new Error(`GitHub antwoordde ${response.status}`);
      }
    }
  } catch (error) {
    el.leapText.textContent = `Verversen mislukt: ${error.message}`;
    el.leapDot.classList.remove("polling");
    leapPolling = false;
    return;
  }
  watchLeapStatus(before, undefined, blink);
}

const APP_VERSION = "v449";
function renderUpdated() {
  el.updated.textContent = `Laatst vernieuwd om ${new Intl.DateTimeFormat("nl-NL", {
    timeZone: TZ,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date())} \u00b7 ${APP_VERSION}`;
}

async function haalPubliekePrijzen(today) {
  const [jaar, maand, dag] = today.split("-");
  const params = new URLSearchParams({
    energyType: "ENERGY_TYPE_ELECTRICITY",
    date: `${dag}-${maand}-${jaar}`,
    interval: "INTERVAL_HOUR",
  });
  const response = await fetch(`${PUBLIC_API_URL}?${params}`);
  if (!response.ok) {
    throw new Error(`EnergyZero API antwoordde met status ${response.status}`);
  }
  // De API negeert 'date' en geeft altijd 72 uur terug (dag-1 t/m dag+1).
  return mapPubliekePrijzen(await response.json());
}

// Waarschuwing onder de accu-tegel: zelfde condities als de waarschuwingsmail —
// auto laadt buiten een slim blok + uurprijs > dagminimum + 10% + de thuisaccu
// (48,2 kWh nominaal × 90% × (huidige SOC − 5%)) kan de auto niet vullen tot doel-SOC.
const ACCU_CAP_KWH = 48.2; // nominaal accu-vermogen
const ACCU_VERLIES_PCT = 10; // verlies door batterij + omvormer
const ACCU_MIN_ONTLADEN_PCT = 5;

function berekenAccuWaarschuwing() {
  const nuMs = Date.now();
  const uurStartMs = Math.floor(nuMs / HOUR_MS) * HOUR_MS;
  const raw = state.days.get(localDateKey(nuMs, TZ)) ?? [];
  if (raw.length === 0) return null;
  const point = raw.find((p) => nuMs >= p.start && nuMs < p.start + HOUR_MS);
  if (!point) return null;
  const basis = (p) => p.price + state.ebt + state.opslag;
  const huidig = basis(point);
  const minimum = Math.min(...raw.map(basis));
  if (!(huidig > minimum * 1.10)) return null;
  if (lastAccuSoc === null || lastAccuSoc === undefined) return null; // accu-SOC onbekend -> geen warning
  const usable = ACCU_CAP_KWH * (100 - ACCU_VERLIES_PCT) / 100 * Math.max(0, lastAccuSoc - ACCU_MIN_ONTLADEN_PCT) / 100;
  for (const naam of ["leap", "tesla"]) {
    const data = naam === "leap" ? lastLeapData : lastTeslaData;
    if (!data || data.charging !== true) continue;
    // Slapende auto: "charging" is dan een verouderde waarde uit de laatst
    // bekende status — de auto laadt nu niet echt, dus geen waarschuwing.
    if (data.asleep === true) continue;
    const slimAan = slimCentraal.slim?.[naam] === true;
    // fallback: als de grafiek nog niet gerenderd is (laadBlokken null), blok nu berekenen —
    // anders zou een uur ín het slim blok toch de warning triggeren
    const blok = laadBlokken[naam] ?? blokVoorAuto(naam);
    const inBlok = slimAan && (blok?.uren || []).includes(uurStartMs);
    if (inBlok) continue;
    const soc = data.soc;
    let doel = data.chargeLimit;
    if (doel === null || doel === undefined) doel = slimCentraal.laatsteLimiet?.[naam];
    const cap = slimCentraal.capKwh?.[naam];
    if (soc === null || soc === undefined || doel === null || doel === undefined || !cap) continue;
    const nodig = Math.max(0, ((doel - soc) / 100) * cap);
    if (nodig > usable) {
      const label = data.vehicle || naam;
      const kw = (x) => x.toFixed(1).replace(".", ",");
      return `Waarschuwing: ${label} laadt nu buiten een slim blok in een uur van ${formatEur(huidig)}/kWh (grens ${formatEur(minimum * 1.10)}/kWh). Om tot ${Math.round(doel)}% te laden is ca. ${kw(nodig)} kWh nodig — meer dan het huidige bruikbare accu-vermogen van ${kw(usable)} kWh.`;
    }
  }
  return null;
}

function werkAccuWaarschuwingBij() {
  const tekst = berekenAccuWaarschuwing();
  if (tekst) {
    el.accuWaarschuwing.textContent = tekst;
    el.accuWaarschuwing.hidden = false;
  } else {
    el.accuWaarschuwing.hidden = true;
  }
}

// Prognpose-marker op de accu-balk: tot welk niveau zakt de accu als de ladende
// auto (C10, of Tesla als die laadt) tot doel-SOC is. Eenvoudig: resterende
// laadtijd x huidig ontlaadvermogen van de accu — het laadvermogen van de auto
// zit daar al in. Debug-waarde staat in de tegel (tijdelijk).
function werkAccuPrognoseBij() {
  const pW = typeof lastAccuPowerW === "number" ? Math.max(0, lastAccuPowerW) : 0;
  let uren = null;
  let laadNaam = null; // welke auto laadt (bepaalt de kleur van de marker)
  for (const naam of ["leap", "tesla"]) {
    const data = naam === "leap" ? lastLeapData : lastTeslaData;
    if (!data || data.charging !== true) continue;
    laadNaam = naam;
    let u = null;
    if (naam === "leap" && data.restLaadtijdMin !== null && data.restLaadtijdMin !== undefined) u = data.restLaadtijdMin / 60;
    if (naam === "tesla" && data.restLaadtijdUur !== null && data.restLaadtijdUur !== undefined) u = data.restLaadtijdUur;
    if (u === null) {
      // schatting: nog nodig kWh / laadvermogen
      const doel = data.chargeLimit ?? slimCentraal.laatsteLimiet?.[naam];
      const cap = slimCentraal.capKwh?.[naam];
      const power = slimCentraal.powerKw?.[naam];
      if (data.soc !== null && data.soc !== undefined && doel !== null && doel !== undefined && cap && power) {
        u = Math.max(0, ((doel - data.soc) / 100) * cap) / power;
      }
    }
    if (u !== null) uren = Math.max(uren ?? 0, u); // bij twee auto's: langste laadtijd
  }
  let projPct = null;
  if (uren !== null && lastAccuSoc !== null && lastAccuSoc !== undefined && pW > 0) {
    const eTot = (pW / 1000) * uren;
    // kWh per 1% accu-SOC (zelfde formule als de waarschuwing: 48,2 x 90% / 100)
    const perPct = (ACCU_CAP_KWH * (100 - ACCU_VERLIES_PCT) / 100) / 100;
    // Ruwe projectie ZONDER ondergrens: kan negatief worden -> streepje staat
    // links van de balk en is dus niet zichtbaar.
    projPct = lastAccuSoc - eTot / perPct;
  }
  if (projPct !== null && projPct >= 0) {
    el.accuMarkerDoel.hidden = false;
    el.accuMarkerDoel.style.left = `${Math.min(96, Math.max(4, projPct))}%`;
    // kleur = kleur van de auto die laadt (C10 lichtblauw, Max donkerblauw)
    el.accuMarkerDoel.style.borderLeftColor = laadNaam === "leap" ? "#4fc3f7" : "#0b3d91";
  } else {
    el.accuMarkerDoel.hidden = true;
  }
}

async function loadAccuHistory() {
  if (!state.accuHistorieAan) return;
  try {
    const data = await haalStatusBestand("accu-history.json");
    if (Array.isArray(data)) {
      state.accuHistory = data.filter(
        (p) => Array.isArray(p) && p.length === 2 && Number.isFinite(p[0]) && Number.isFinite(p[1])
      );
      render();
    }
  } catch {}
}

// Verwachte zon-opbrengst (Open-Meteo via pvlib) uit solar-forecast.json
async function loadSolarForecast() {
  try {
    const data = await haalStatusBestand("solar-forecast.json");
    if (data && Array.isArray(data.prognoseUren) && data.prognoseUren.length > 1) {
      state.solarForecast = data;
      lastSolarForecastUpdatedAt = data.updatedAt || lastSolarForecastUpdatedAt;
      renderSolarForecastText();
      render();
    }
  } catch {}
}

// Gerealiseerde PV-opbrengst per uur uit solaredge-history.json
async function loadSolaredgeHistory() {
  try {
    const data = await haalStatusBestand("solaredge-history.json");
    if (data && Array.isArray(data.uren)) {
      state.solaredgeHistory = data.uren.filter(
        (p) => Array.isArray(p) && p.length === 2 && Number.isFinite(p[0]) && Number.isFinite(p[1])
      );
      render();
    }
  } catch {}
}

async function loadAccuStatus() {
  loadAccuHistory();
  try {
    const data = await haalStatusBestand("accu-status.json");
    if (!data || data.soc === null || data.soc === undefined) {
      el.accuStatus.hidden = true;
      return;
    }
    lastAccuUpdatedAt = data.updatedAt ?? lastAccuUpdatedAt;
    const soc = Math.max(0, Math.min(100, Number(data.soc)));
    lastAccuSoc = soc;
    lastAccuPowerW = typeof data.powerW === "number" ? data.powerW : null;
    // meter: vanaf links gevuld tot SOC; kleur/puls via powerW (zie hieronder)
    zetMeter(el.accuMeterFill.parentElement, el.accuMeterFill, soc);
    const pw0 = typeof data.powerW === "number" ? data.powerW : null;
    // elke laad/ontlaad-richting toont kleur + golf (zelfde als de auto-balken); geen 200W-doodzone
    el.accuMeterFill.classList.toggle("laden", pw0 !== null && pw0 < 0);   // opladen: groen + golf
    el.accuMeterFill.classList.toggle("ontladen", pw0 !== null && pw0 > 0);  // ontladen: blauw + golf
    let tijd = "";
    if (data.updatedAt) {
      tijd = ` (${new Intl.DateTimeFormat("nl-NL", {
        timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
      }).format(new Date(data.updatedAt))})`;
    }
    el.accuStatus.querySelector(".card-label").textContent = `Thuisaccu${tijd}`;
    el.accuSoc.textContent = `${soc}%`;
    // vermogen in de balk (zelfde als bij de auto's), zonder pijltjes
    const pw = data.powerW;
    if (typeof pw === "number") {
      const kw = (Math.abs(pw) / 1000).toFixed(1).replace(".", ",");
      el.accuPower.className = Math.abs(pw) < 200 ? "accu-power" : (pw > 0 ? "accu-power ontladen" : "accu-power laden");
      el.accuPower.innerHTML = "<span>" + kw + " kW</span>";
      el.accuPower.hidden = false;
    } else {
      el.accuPower.hidden = true;
    }
    const teOud = data.updatedAt
      ? Date.now() - new Date(data.updatedAt).getTime() >= STATUS_STALE_MS
      : true;
    el.accuDot.classList.toggle("stale", teOud);
    el.accuStatus.hidden = false;
    werkAccuWaarschuwingBij();
    werkAccuPrognoseBij();
  } catch {
    el.accuStatus.hidden = true;
  }
}

// Pollt direct één keer en daarna elke `ms` milliseconden; geeft de interval-timer terug.
// Zo detecteert de app een zojuist gepubliceerde status-JSON direct in plaats van
// pas na de eerste interval-periode.
function pollEvery(fn, ms) {
  fn();
  return setInterval(fn, ms);
}

function watchAccuStatus(before, blink = true) {
  if (accuWatchTimer) clearInterval(accuWatchTimer);
  accuPolling = true;
  if (blink) el.accuDot.classList.add("polling");
  const deadline = Date.now() + 240000;
  accuWatchTimer = pollEvery(async () => {
    try {
      const data = await haalStatusBestand("accu-status.json");
      if (data && data.updatedAt && data.updatedAt !== before) {
        clearInterval(accuWatchTimer);
        accuWatchTimer = null;
        accuPolling = false;
        el.accuDot.classList.remove("polling");
        loadAccuStatus();
        return;
      }
    } catch {}
    if (Date.now() > deadline) {
      clearInterval(accuWatchTimer);
      accuWatchTimer = null;
      accuPolling = false;
      el.accuDot.classList.remove("polling");
    }
  }, 5000);
}

async function forceAccuPoll(blink = true, reden = "tik op bolletje") {
  if (accuPolling && !accuWatchTimer) {
    accuPolling = false;
    el.accuDot.classList.remove("polling");
  }
  if (accuPolling) return; // al bezig: tik is dan gewoon no-op (geen melding)
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  const before = lastAccuUpdatedAt;
  try {
    const response = await dispatchWorkflow(ACCU_DISPATCH_URL, { history: state.accuHistorieAan ? "true" : "false" });
    if (response && !response.ok) {
      console.warn(`Accu-status starten mislukt: ${response.status}`);
      return;
    }
  } catch {
    return;
  }
  watchAccuStatus(before, blink);
}

el.accuDot.addEventListener("click", forceAccuPoll);
el.accuDot.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    forceAccuPoll();
  }
});

// --- SolarEdge omvormer (API V2, Site Access OAuth2) ---
function formatKwh(wh) {
  if (wh === null || wh === undefined || !Number.isFinite(wh)) return null;
  const kwh = wh / 1000;
  if (kwh >= 1000) return `${(kwh / 1000).toFixed(2).replace(".", ",")} MWh`;
  return `${kwh.toFixed(1).replace(".", ",")} kWh`;
}

// Verwachte opbrengst VANDAAG volgens het model (sum prognoseUren van vandaag; kW per uur = kWh)
function verwachteVandaagKwh() {
  const prog = state.solarForecast && state.solarForecast.prognoseUren;
  if (!Array.isArray(prog) || prog.length === 0) return null;
  const vandaagKey = localDateKey(Date.now(), TZ);
  let som = 0;
  let n = 0;
  for (const p of prog) {
    if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[3])) continue;
    if (localDateKey(p[0], TZ) === vandaagKey) { som += p[3]; n++; }
  }
  return n > 0 ? som : null;
}

function tijdLabel(updatedAt) {
  if (!updatedAt) return "";
  return new Intl.DateTimeFormat("nl-NL", {
    timeZone: TZ,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(updatedAt));
}

function zetSolaredgeCreditsLabel() {
  // tijdens statusupdate (polling) het resterende aantal API-credits boven het bolletje
  const cr = lastSolaredgeData && lastSolaredgeData.credits;
  if (solaredgePolling && cr && Number.isFinite(cr.remaining)) {
    el.solaredgeCredits.textContent = `credits ${cr.remaining}`;
    el.solaredgeCredits.hidden = false;
  } else {
    el.solaredgeCredits.hidden = true;
  }
}

function renderSolaredgeStatus(data) {
  lastSolaredgeData = data;
  zetSolaredgeCreditsLabel();
  // credit-waarschuwing onder de PV-tegel bij <100 resterend
  const cr = data.credits;
  if (cr && Number.isFinite(cr.remaining) && cr.remaining < 100) {
    el.solaredgeWaarschuwing.textContent =
      `SolarEdge API-credits bijna op: nog ${cr.remaining} van ${cr.allocated ?? "?"} over` +
      (cr.cycleEnd ? ` (cyclus t/m ${String(cr.cycleEnd).slice(0, 10)})` : "");
    el.solaredgeWaarschuwing.hidden = false;
  } else {
    el.solaredgeWaarschuwing.hidden = true;
  }
  // rij 1 van de PV-tegel: "PV Opgewekt: xx,x kWh (HH:MM)"
  const vandaag = formatKwh(data.energyTodayWh);
  const tijd = tijdLabel(data.updatedAt);
  el.solaredgeText.textContent = `PV Opgewekt: ${vandaag ?? "?"}${tijd ? ` (${tijd})` : ""}`;
  lastSolaredgeUpdatedAt = data.updatedAt ?? null;
  el.solaredgeDot.classList.toggle("stale", statusTeOud(lastSolaredgeUpdatedAt, STATUS_STALE_MS));
  el.solaredgeStatus.hidden = false;
}

// rij 2 van de PV-tegel: "PV Verwacht: xx,x kWh (HH:MM)" uit de prognose van vandaag
function renderSolarForecastText() {
  const f = state.solarForecast;
  if (!f) {
    el.solaredgeForecastText.textContent = "PV Verwacht: ?";
    return;
  }
  const verw = verwachteVandaagKwh();
  const tijd = tijdLabel(f.updatedAt);
  el.solaredgeForecastText.textContent = `PV Verwacht: ${verw !== null ? formatKwh(verw * 1000) : "?"}${tijd ? ` (${tijd})` : ""}`;
}

async function loadSolaredgeStatus() {
  try {
    const data = await haalStatusBestand("solaredge-status.json");
    if (!data) {
      el.solaredgeStatus.hidden = true;
      return;
    }
    renderSolaredgeStatus(data);
  } catch {
    el.solaredgeStatus.hidden = true;
  }
}

function watchSolaredgeStatus(before, blink = true) {
  if (solaredgeWatchTimer) clearInterval(solaredgeWatchTimer);
  solaredgePolling = true;
  zetSolaredgeCreditsLabel();
  if (blink) el.solaredgeDot.classList.add("polling");
  const deadline = Date.now() + 240000;
  solaredgeWatchTimer = pollEvery(async () => {
    try {
      const data = await haalStatusBestand("solaredge-status.json");
      if (data && data.updatedAt && data.updatedAt !== before) {
        clearInterval(solaredgeWatchTimer);
        solaredgeWatchTimer = null;
        solaredgePolling = false;
    zetSolaredgeCreditsLabel();
        el.solaredgeDot.classList.remove("polling");
        loadSolaredgeStatus();
        // de workflow publiceert solaredge-history.json tegelijk met de
        // status: direct mee ophalen zodat de PV-lijn meteen tekent (render()
        // zit al in loadSolaredgeHistory)
        loadSolaredgeHistory();
        return;
      }
    } catch {}
    if (Date.now() > deadline) {
      clearInterval(solaredgeWatchTimer);
      solaredgeWatchTimer = null;
      solaredgePolling = false;
      el.solaredgeDot.classList.remove("polling");
    }
  }, 5000);
}

async function forceSolaredgePoll(blink = true, reden = "tik op bolletje") {
  if (solaredgePolling && !solaredgeWatchTimer) {
    solaredgePolling = false;
    el.solaredgeDot.classList.remove("polling");
  }
  if (solaredgePolling) return; // al bezig: tik is dan gewoon no-op (geen melding)
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  const before = lastSolaredgeUpdatedAt;
  try {
    const response = await dispatchWorkflow(SOLAREDGE_DISPATCH_URL);
    if (response && !response.ok) {
      console.warn(`SolarEdge-status starten mislukt: ${response.status}`);
      return;
    }
  } catch {
    return;
  }
  watchSolaredgeStatus(before, blink);
}

el.solaredgeDot.addEventListener("click", forceSolaredgePoll);
el.solaredgeDot.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    forceSolaredgePoll();
  }
});

// --- Alleen PV-prognose verversen (zon-knop; gratis Open-Meteo, geen SolarEdge-credits) ---
let solarForecastPolling = false;
let solarForecastWatchTimer = null;
let lastSolarForecastUpdatedAt = null;

function watchSolarForecast(before) {
  if (solarForecastWatchTimer) clearInterval(solarForecastWatchTimer);
  solarForecastPolling = true;
  el.solaredgeSun.classList.add("polling");
  const deadline = Date.now() + 240000;
  solarForecastWatchTimer = pollEvery(async () => {
    try {
      const data = await haalStatusBestand("solar-forecast.json");
      if (data && data.updatedAt && data.updatedAt !== before) {
        clearInterval(solarForecastWatchTimer);
        solarForecastWatchTimer = null;
        solarForecastPolling = false;
        el.solaredgeSun.classList.remove("polling");
        lastSolarForecastUpdatedAt = data.updatedAt;
        loadSolarForecast(); // render() tekent de prognoselijn direct
        return;
      }
    } catch {}
    if (Date.now() > deadline) {
      clearInterval(solarForecastWatchTimer);
      solarForecastWatchTimer = null;
      solarForecastPolling = false;
      el.solaredgeSun.classList.remove("polling");
    }
  }, 5000);
}

async function forceSolarForecastPoll() {
  if (solarForecastPolling) return; // al bezig: klik is no-op
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  const before = lastSolarForecastUpdatedAt;
  try {
    const response = await dispatchWorkflow(SOLAR_FORECAST_DISPATCH_URL);
    if (response && !response.ok) {
      console.warn(`Solar forecast starten mislukt: ${response.status}`);
      return;
    }
  } catch {
    return;
  }
  watchSolarForecast(before);
}

el.solaredgeSun.addEventListener("click", forceSolarForecastPoll);

async function load() {
  el.error.hidden = true;
  try {
    const today = localDateKey(Date.now(), TZ);
    // EnergyZero accepteert alleen date=dd-mm-yyyy en geeft per call het venster
    // [D-1 23:00 .. D 22:00] (24 punten; de 24e uur van een dag is niet opvraagbaar).
    // Fetch daarom gisteren + vandaag + morgen en merge: gisteren en vandaag
    // hebben dan elk 24 uur; morgen verschijnt zodra day-ahead is gepubliceerd.
    const allePunten = new Map();
    const dagen = [addDays(today, -1), today, addDays(today, 1)];
    const resultaten = await Promise.all(
      dagen.map((dag) =>
        haalPubliekePrijzen(dag).then(
          (punten) => ({ dag, punten }),
          (error) => ({ dag, error })
        )
      )
    );
    for (const { dag, punten, error } of resultaten) {
      if (error) {
        if (dag === today) throw error; // today moet lukken; andere dagen mogen falen (bv. morgen 404 vóór publicatie)
        console.warn(`prijzen ${dag} niet opgehaald:`, error.message);
        continue;
      }
      for (const punt of punten) {
        allePunten.set(punt.readingDate, punt);
      }
    }
    state.days = groupByDay([...allePunten.values()], TZ);
    for (const [key, list] of state.days) {
      if (list.length === 0) state.days.delete(key); // lege dag = (nog) niet gepubliceerd
    }
    state.selected = state.selected ?? today;
    if (!state.days.has(today) && state.days.size > 0) {
      state.selected = dayKeys().at(-1);
    }
    renderDateNav();
    render();
    renderUpdated();
  } catch (error) {
    el.error.textContent = `Ophalen van stroomprijzen mislukt: ${error.message}`;
    el.error.hidden = false;
  }
}

el.prevDay.addEventListener("click", () => goToDay(-1));
el.nextDay.addEventListener("click", () => goToDay(1));

function pasToeslagenToe() {
  const ebt = Number(el.ebt.value);
  const opslag = Number(el.opslag.value);
  state.ebtAan = el.ebtAan.checked;
  state.opslagAan = el.opslagAan.checked;
  state.ebt = state.ebtAan && Number.isFinite(ebt) ? ebt : 0;
  state.opslag = state.opslagAan && Number.isFinite(opslag) ? opslag : 0;
  try {
    if (Number.isFinite(ebt)) localStorage.setItem(EBT_KEY, String(ebt));
    if (Number.isFinite(opslag)) localStorage.setItem(OPSLAG_KEY, String(opslag));
    localStorage.setItem(EBT_AAN_KEY, state.ebtAan ? "1" : "0");
    localStorage.setItem(OPSLAG_AAN_KEY, state.opslagAan ? "1" : "0");
  } catch {}
  el.ebtVeld.classList.toggle("uit", !state.ebtAan);
  el.opslagVeld.classList.toggle("uit", !state.opslagAan);
  render();
}

el.ebt.addEventListener("input", pasToeslagenToe);
el.opslag.addEventListener("input", pasToeslagenToe);
el.ebtAan.addEventListener("change", pasToeslagenToe);
el.opslagAan.addEventListener("change", pasToeslagenToe);

el.leapDot.addEventListener("click", forceLeapPoll);
el.leapDot.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    forceLeapPoll();
  }
});

async function dispatchWorkflow(url, inputs) {
  const token = readLeapPat();
  if (!token) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return null;
  }
  const response = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
    },
    body: JSON.stringify({ ref: "main", ...(inputs ? { inputs } : {}) }),
  });
  return response;
}

function nieuwCommandId(naam) {
  return `slimladen-manual-${naam}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

// Zie het documentatieblok boven renderLeapStatus: deze functie is een bewuste
// bijna-kopie met per-auto verschillen (range-fallback, klaar-logica, deadlines,
// asleep-check). Bij wijzigingen in de gedeelde logica ook renderLeapStatus aanpassen.
function renderTeslaStatus(data) {
  lastTeslaData = data;
  beheerAppLaden("tesla", TESLA_APPLADEN_KEY, data);
  const wasLadenTijd = teslaWasLaden;
  const onverwacht = wasLadenTijd !== null
    && onverwachteStop(data, teslaStopGezien, "tesla", wasLadenTijd, appLadenActief("tesla", TESLA_APPLADEN_KEY));
  if (data.charging === true) {
    teslaWasLaden = data.updatedAt || wasLadenTijd;
  } else if (!onverwacht) {
    teslaWasLaden = null;
  }
  schrijfWasLaden(TESLA_WASLADEN_KEY, teslaWasLaden);
  if (onverwacht) {
    controleerSlimStop("tesla", data.updatedAt || String(Date.now()), () => {
      if (lastTeslaData) renderTeslaStatus(lastTeslaData);
    });
  }
  if (data.soc !== null && data.soc !== undefined) {
    try {
      localStorage.setItem(TESLA_SOC_KEY, String(data.soc));
    } catch {}
  }
  // bij null/onbekend: laatst bekende thuis-status als fallback
  const thuis = data.thuis === true ? true : data.thuis === false ? false : leesThuisKey(TESLA_THUIS_KEY);
  schrijfThuis(TESLA_THUIS_KEY, data.thuis);
  const parts = [data.vehicle || "Tesla"];
  const teslaPlugged = data.plugged === true;
  // Slaapt: de server stuurt de laatst bekende data gewoon mee — toon die
  // normaal (balk + tekst; het rode bolletje geeft de slaapstand aan).
  // De tijd is dan de data-tijd (dataTimestamp), niet de fetch-tijd.
  // Uitzondering: een slapende auto tonen we niet als "aan het laden" —
  // charging is dan een verouderde waarde uit de laatst bekende status.
  const teslaView = data.asleep === true
    ? { ...data, charging: false, powerKw: null, restLaadtijdMin: null, restLaadtijdUur: null }
    : data;
  {
    if (data.soc !== null && data.soc !== undefined) {
      const rangeKm = data.rangeKm !== null && data.rangeKm !== undefined
        ? data.rangeKm
        : (Number.isFinite(data.soc) ? Math.round(data.soc * 3.4) : null);
      if (rangeKm !== null) parts.push(`${Math.round(rangeKm)} km`);
    }
    if (teslaView.charging) {
      parts.push(teslaPlugged || !teslaView.powerKw ? "Laden" : `Laden (${String(Math.round(teslaView.powerKw * 10) / 10).replace(".", ",")} kW)`);
    } else if (onverwacht) {
      parts.push("Laden onverwacht gestopt");
    } else if (data.driving) {
      // net als bij geparkeerd: R (plaatsnaam) via de coördinaten uit de status
      const ct = plaatsUitCache(data);
      if (ct) plaatsen.tesla = ct;
      parts.push(plaatsen.tesla ? `R (${plaatsen.tesla})` : "Rijden");
      werkPlaatsBij("tesla", data);
    } else if (data.parked) {
      // Thuis (bestaande thuis-detectie) wint boven de plaatsnaam
      const ct = plaatsUitCache(data);
      if (ct) plaatsen.tesla = ct;
      parts.push(thuis === true ? "P (Thuis)" : plaatsen.tesla ? `P (${plaatsen.tesla})` : "Geparkeerd");
      if (thuis !== true) werkPlaatsBij("tesla", data);
    }
  }
  // Zelfde regel als bij de C10: toon de fetch-tijd (updatedAt); dataTimestamp
  // (moment dat de auto zelf data stuurde) blijft bij een slapende auto hangen.
  const tsBronTesla = data.updatedAt || data.dataTimestamp;
  if (tsBronTesla) {
    const time = new Intl.DateTimeFormat("nl-NL", {
      timeZone: TZ,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date(tsBronTesla));
    parts.push(time);
  }
  lastTeslaUpdatedAt = data.updatedAt ?? null;
  el.teslaDot.classList.toggle("stale", statusTeOud(lastTeslaUpdatedAt, STATUS_STALE_MS));
  tegelTekst(el.teslaText, parts, -1);
  werkCarMeterBij(el.teslaMeter, el.teslaMeterFill, el.teslaSoc, teslaView,
    data.soc !== null && data.soc !== undefined && data.soc < slimCentraal.minSoc.tesla, "tesla");
  el.teslaText.classList.toggle("waarschuwing", onverwacht);
  const teslaOffline = data.asleep === true || data.soc === null || data.soc === undefined;
  el.teslaDot.classList.toggle("dot-red", teslaOffline);
  el.teslaDot.classList.toggle("dot-orange", !teslaOffline && thuis !== true);
  const teslaMinActief = !teslaOffline && el.teslaSlim.checked
    && thuis === true && data.plugged === true
    && data.soc !== null && data.soc !== undefined && data.soc < slimCentraal.minSoc.tesla;
  const teslaWacht = el.teslaSlim.checked
    && (teslaOffline || thuis !== true || data.plugged !== true);
  el.teslaSlim.parentElement.classList.toggle("amber", !teslaOffline && (teslaView.charging !== true || teslaMinActief) && !teslaWacht);
  el.teslaSlim.parentElement.classList.toggle("red", teslaOffline);
  el.teslaSlim.parentElement.classList.toggle("oranje", teslaWacht && !teslaOffline);
  beheerLaadMonitor("tesla", teslaView);
  werkSessieBij("tesla", teslaView);
  werkAccuWaarschuwingBij();
  werkAccuPrognoseBij(); // prognose-marker op de accu-balk ook bij tesla-updates
  if (teslaWacht) {
    const stopTekstTesla = slimStopTekst("tesla");
    const volgendeWekTesla = teslaOffline ? volgendBlokStart("tesla") : null;
    // "niet thuis"/"locatie onbekend"/"niet aangesloten"/"offline" zijn gedekt door
    // de icoontjes in de balk (huisje met streep, stekker-kruisje, rood bolletje)
    // wektijd staat al in de accubalk (SL om xx:xx) — geen melding onder de tegel
    zetSlimMelding(el.teslaSlimMsg, stopTekstTesla || null, "slim-msg");
  } else if (teslaMinActief) {
    zetSlimMelding(el.teslaSlimMsg, `Direct laden tot ${slimCentraal.minSoc.tesla}% — daarna start slim laden`, "slim-msg lichtgroen");
  } else if (teslaView.charging === true && el.teslaSlim.checked && thuis === true && data.plugged === true) {
    const inBlok = (laadBlokken.tesla?.uren || []).includes(Math.floor(Date.now() / HOUR_MS) * HOUR_MS);
    if (inBlok) {
      const klaar = slimKlaarOm("tesla", data);
      const exp = verwachtSocBijEindtijd("tesla", data);
      const eindTijd = slimCentraal.eindtijd?.tesla || "";
      zetSlimMelding(el.teslaSlimMsg, exp !== null
        ? `Slim laden is bezig \u2014 stopt om ${eindTijd} uur (met ${exp}%)`
        : klaar ? `Slim laden is bezig \u2014 klaar om ${klaar} uur` : "Slim laden is bezig", "slim-msg groen");
    } else {
      // Laadt buiten de slimme uren (bv. handmatig gestart en dan slim aan):
      // de slim-keten stopt het laden nu; hervat in het volgende blok.
      const volgendeTesla = volgendBlokStart("tesla");
      zetSlimMelding(el.teslaSlimMsg, volgendeTesla !== null
        ? `Slim laden is bezig — laden wordt nu gestopt, hervat rond ${formatClock(volgendeTesla)} uur`
        : "Slim laden is bezig — laden wordt nu gestopt; wachten op goedkope stroom", "slim-msg lichtgroen");
    }
  } else if (el.teslaSlim.checked && thuis === true && data.plugged === true) {
    const voltooid = data.charging !== true
      && data.soc !== null && data.soc !== undefined
      && data.chargeLimit !== null && data.chargeLimit !== undefined
      && data.soc >= data.chargeLimit;
    if (voltooid) {
      const kostenInfo = sessiekosten("tesla", data);
      const kostenTekst = kostenInfo
        ? ` — ca. ${kostenInfo.energie.toFixed(1).replace(".", ",")} kWh × ${formatEur(kostenInfo.gemPrijs)}/kWh = ${formatEurBedrag(kostenInfo.kosten)}`
        : "";
      zetSlimMelding(el.teslaSlimMsg, `Slimme laadsessie voltooid${kostenTekst}`, "slim-msg groen");
    } else {
      // Blok gevonden? dan geeft de accubalk (SL om xx:xx) al genoeg info: geen
      // melding onder de tegel. Nog geen blok: wel melden dat er gezocht wordt.
      const volgendeTeslaWacht = volgendBlokStart("tesla");
      zetSlimMelding(el.teslaSlimMsg, volgendeTeslaWacht === null
        ? "Slim laden is bezig — goedkoop blok aan het zoeken" : null, "slim-msg lichtgroen");
    }
  } else {
    zetSlimMelding(el.teslaSlimMsg, null);
  }
  teslaCharging = teslaView.charging === true;
  el.teslaCharge.classList.toggle("on", teslaCharging);
  teslaAsleep = data.asleep === true;
  el.teslaWake.hidden = !teslaAsleep;
  el.teslaText.classList.toggle("wakeable", teslaAsleep);
  el.teslaText.title = teslaAsleep ? "Tik om Max te wekken" : "";
  if (data.chargeLimit !== null && data.chargeLimit !== undefined) {
    verwerkDoelLimiet("tesla", el.teslaDoelNu, el.teslaDoelInput, el.teslaDoelOpslaan, TESLA_DOEL_KEY, data.chargeLimit, data.updatedAt);
  } else {
    werkDoelKnopBij("tesla", el.teslaDoelInput, el.teslaDoelOpslaan, TESLA_DOEL_KEY);
  }
  // bij slaapstand het bed-icoon tonen en de laadknop áltijd verbergen (ook als hij "aan" staat)
  el.teslaCharge.classList.toggle("off", teslaAsleep || !(data.plugged || teslaCharging));
  // Als soc én doel bekend zijn, beslist ALLEEN soc >= chargeLimit: de auto
  // rapporteert laadstaat "Complete" ook ná een nieuw hoger doel, tot hij
  // zelf weer start — dat mag het vinkje niet blijven tonen. Bij een pending
  // doel-wijziging (doelVerwacht) sowieso niet klaar.
  const doelBekendTesla = data.soc !== null && data.soc !== undefined
    && data.chargeLimit !== null && data.chargeLimit !== undefined;
  const klaar = !teslaCharging && data.plugged === true && !doelVerwacht.tesla && (
    doelBekendTesla
      ? data.soc >= data.chargeLimit
      : data.laadstaat === "Complete"
  );
  el.teslaCharge.classList.toggle("klaar", klaar);
  teslaKlaar = klaar;
  const slimBeheert = !klaar && el.teslaSlim.checked
    && thuis === true && data.plugged === true;
  el.teslaCharge.classList.toggle("locked", slimBeheert);
  const vakTitel = klaar
    ? "Laden klaar volgens de auto · tik voor statusverversing"
    : slimBeheert
      ? "Slim laden regelt het laden — zet de toggle uit voor handmatig laden"
      : "Laden starten of stoppen";
  el.teslaCharge.title = vakTitel;
  el.teslaCharge.setAttribute("aria-label", vakTitel);
  el.teslaStatus.hidden = false;
  minLadenBijOpen("tesla");
  if (state.days.size > 0) render();
}

async function loadTeslaStatus() {
  try {
    const data = await haalStatusBestand("tesla-status.json");
    if (!data) {
      if (!lastTeslaData) el.teslaStatus.hidden = true;
      return null;
    }
    renderTeslaStatus(pasChargeLimitMonotoon("tesla", data));
    return data;
  } catch {
    return null;
  }
}

let teslaWatchTimer = null;
let teslaWatchStop = null;

function watchTeslaStatus(before, verwachting, blink = true) {
  if (teslaWatchTimer) clearInterval(teslaWatchTimer);
  teslaPolling = true;
  if (blink) el.teslaDot.classList.add("polling");
  const startMetPendel = !!doelVerwacht.tesla;
  const deadline = Date.now() + (verwachting ? 240000 : 180000);
  const optimistischTot = Date.now() + 180000;
  const stop = () => {
    clearInterval(teslaWatchTimer);
    teslaWatchTimer = null;
    teslaPolling = false;
    el.teslaDot.classList.remove("polling");
    teslaWatchStop = null;
  };
  teslaWatchStop = stop;
  teslaWatchTimer = pollEvery(async () => {
    try {
      const data = await haalStatusBestand("tesla-status.json");
      if (data) {
        if (data.updatedAt && data.updatedAt !== before) {
          if (verwachting === "charging" && !data.charging && !data.asleep && Date.now() < optimistischTot) {
            before = data.updatedAt;
            return;
          }
          if (verwachting === "stopped" && data.charging && Date.now() < optimistischTot) {
            before = data.updatedAt;
            return;
          }
          before = data.updatedAt;
          // render in eigen try/catch: een fout mag de watch-lus NOOIT wedden
          // (anders blijft teslaPolling true en werkt het bolletje niet meer)
          try { renderTeslaStatus(pasChargeLimitMonotoon("tesla", data)); } catch (fout) { console.error("renderTeslaStatus:", fout); }
          if (doelVerwacht.tesla && Date.now() < doelVerwacht.tesla.tot) return;
          stop();
          return;
        }
      }
      const pendel = doelVerwacht.tesla;
      if (pendel && Date.now() >= pendel.tot) {
        stop();
        if (data) renderTeslaStatus(pasChargeLimitMonotoon("tesla", data));
        else await loadTeslaStatus();
        return;
      }
      if (startMetPendel && !pendel) {
        stop();
        return;
      }
      if (!startMetPendel && Date.now() > deadline) {
        stop();
        el.teslaText.textContent = "Verversen duurde te lang; controleer de Actions-tab en probeer opnieuw";
        await loadTeslaStatus();
      }
    } catch {}
  }, 5000); // gelijk aan de C10-lus; lezen is gratis, alleen de dispatch-cadentie verschilt
}

let teslaCommandQueue = Promise.resolve();
const TESLA_COMMAND_RESULT_TIMEOUT_MS = 15 * 60 * 1000;
const TESLA_COMMAND_POLL_MS = 5000;

function stopTeslaWatch() {
  if (teslaWatchStop) {
    teslaWatchStop();
    return;
  }
  if (teslaWatchTimer) clearInterval(teslaWatchTimer);
  teslaWatchTimer = null;
  teslaPolling = false;
  el.teslaDot.classList.remove("polling");
}

async function haalTeslaRuns(token) {
  const runsUrl = TESLA_COMMAND_URL.replace(/\/dispatches$/, "/runs");
  const response = await fetch(`${runsUrl}?per_page=20`, {
    cache: "no-store",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
    },
  });
  if (!response.ok) throw new Error(`GitHub runs antwoordde ${response.status}`);
  const data = await response.json();
  return Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
}

async function wachtOpTeslaCommand(clientId, token) {
  const deadline = Date.now() + TESLA_COMMAND_RESULT_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const runs = await haalTeslaRuns(token);
    const run = runs.find(kandidaat => kandidaat.display_title === clientId || kandidaat.name === clientId);
    if (run?.status === "completed") {
      if (run.conclusion === "success") return run;
      const conclusie = run.conclusion === "cancelled"
        ? "geannuleerd"
        : run.conclusion === "failure" ? "mislukt" : run.conclusion || "onbekend";
      throw new Error(`Tesla-run ${run.id} ${conclusie}`);
    }
    await new Promise(resolve => setTimeout(resolve, TESLA_COMMAND_POLL_MS));
  }
  throw new Error("Time-out bij ophalen van de Tesla-commando-uitslag");
}

function dispatchTeslaCommand(inputs, behoudWatch = false, commandId = null) {
  const clientId = commandId || nieuwCommandId("tesla");
  const commandInputs = {
    ...inputs,
    clientId,
    commandSource: inputs.commandSource || "manual",
    requestedAt: inputs.requestedAt || new Date().toISOString(),
  };
  const voerUit = async () => {
    if (!behoudWatch) stopTeslaWatch();
    try {
      const token = readLeapPat();
      if (!token) return await dispatchWorkflow(TESLA_COMMAND_URL, commandInputs);
      const response = await dispatchWorkflow(TESLA_COMMAND_URL, commandInputs);
      if (!response?.ok) return response;
      await wachtOpTeslaCommand(clientId, token);
      return response;
    } catch (error) {
      if (!behoudWatch) stopTeslaWatch();
      throw error;
    }
  };
  const resultaat = teslaCommandQueue.then(voerUit, voerUit);
  teslaCommandQueue = resultaat.catch(() => {});
  return resultaat;
}

async function forceTeslaPoll(dispatch = true, blink = true, reden = "tik op bolletje") {
  if (teslaPolling && !teslaWatchTimer) {
    // watch-lus was vastgelopen (fout in render); herstellen zodat de klik werkt
    teslaPolling = false;
    el.teslaDot.classList.remove("polling");
  }
  if (teslaPolling) return; // al bezig: tik is dan gewoon no-op (geen melding)
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  teslaPolling = true;
  if (blink) el.teslaDot.classList.add("polling");
  const before = lastTeslaUpdatedAt;
  try {
    if (dispatch) {
      const response = await dispatchWorkflow(TESLA_STATUS_DISPATCH_URL);
      if (response && !response.ok && response.status !== 204) {
        el.teslaText.textContent = `Verversen mislukt: GitHub antwoordde ${response.status}.`;
        teslaPolling = false;
        el.teslaDot.classList.remove("polling");
        return;
      }
    }
  } catch (error) {
    el.teslaText.textContent = `Verversen mislukt: ${error.message}`;
    teslaPolling = false;
    el.teslaDot.classList.remove("polling");
    return;
  }
  watchTeslaStatus(before, undefined, blink);
}

async function leesStatusNaWake(naam, gestart) {
  let data = naam === "leap" ? await loadLeapStatus() : await loadTeslaStatus();
  if (naam === "leap") {
    const deadline = Date.now() + 240000;
    while (Date.now() < deadline) {
      const manual = lastC10Desired?.manual;
      if (manual?.commandId && (manual.action || "set-goal") !== "set-goal") {
        const state = commandState(lastC10Desired, lastC10Actual || data);
        if (state === "failed") {
          el.leapText.textContent = lastC10Actual?.error || `C10-actie ${manual.action} niet bevestigd`;
          return;
        }
        if (state === "confirmed" || state === "idle") break;
      } else {
        const statusMs = data ? Date.parse(data.updatedAt) : NaN;
        if (Number.isFinite(statusMs) && statusMs >= gestart - 10000) break;
      }
      await new Promise(resolve => setTimeout(resolve, 5000));
      data = await loadLeapStatus();
    }
  }
  const statusMs = data ? Date.parse(data.updatedAt) : NaN;
  if (!data || !Number.isFinite(statusMs) || statusMs < gestart - 10000) {
    const textEl = naam === "leap" ? el.leapText : el.teslaText;
    textEl.textContent = "Auto is online, maar de nieuwe status kon niet worden gelezen.";
  }
}

function bindWakeKnop(knopEl, naam) {
  const klik = () => {
    if (naam === "leap") {
      if (leapBusy) return;
      knopEl.classList.add("polling");
      leapCommand("wake").finally(() => knopEl.classList.remove("polling"));
    } else {
      if (teslaBusy) return;
      knopEl.classList.add("polling");
      teslaCommand("wake").finally(() => knopEl.classList.remove("polling"));
    }
  };
  knopEl.addEventListener("click", klik);
  knopEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      klik();
    }
  });
}
bindWakeKnop(el.leapWake, "leap");
bindWakeKnop(el.teslaWake, "tesla");

async function teslaCommand(actie) {
  if (teslaBusy) return;
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  teslaBusy = true;
  const commandStartedAt = Date.now();
  if (actie === "wake") el.teslaText.textContent = "Wordt gewekt…";
  try {
    const response = await dispatchTeslaCommand({ actie });
    if (response && response.ok) {
      if (actie === "wake") {
        await leesStatusNaWake("tesla", commandStartedAt);
      } else if (actie === "charging-start") {
        teslaCharging = true;
        teslaStopGezien = false;
        schrijfAppLaden(TESLA_APPLADEN_KEY, true);
        el.teslaText.textContent = "Laden wordt gestart…";
        el.teslaCharge.classList.add("on");
        setSlim(el.teslaSlim, TESLA_SLIM_KEY, false, "tesla");
        startLaadMonitor("tesla");
        watchTeslaStatus(lastTeslaUpdatedAt, "charging");
      } else if (actie === "charging-stop") {
        teslaCharging = false;
        teslaStopGezien = true;
        schrijfAppLaden(TESLA_APPLADEN_KEY, false);
        el.teslaText.textContent = "Laden wordt gestopt…";
        el.teslaCharge.classList.remove("on");
        watchTeslaStatus(lastTeslaUpdatedAt, "stopped");
      }    } else {
      stopTeslaWatch();
      el.teslaText.textContent = `Commando mislukt: GitHub antwoordde ${response ? response.status : "een fout"}.`;
    }
  } catch (error) {
    stopTeslaWatch();
    el.teslaText.textContent = `Commando mislukt: ${error.message}`;
  } finally {
    teslaBusy = false;
  }
}

let leapWatchTimer = null;

function watchLeapStatus(before, verwachting, blink = true) {
  if (leapWatchTimer) clearInterval(leapWatchTimer);
  leapPolling = true;
  if (blink) el.leapDot.classList.add("polling");
  const startMetPendel = !!doelVerwacht.leap;
  const deadline = Date.now() + (verwachting === "stopped" ? 60000 : 240000);
  const optimistischTot = Date.now() + 180000;
  const stop = () => {
    if (verwachting === "charging" || verwachting === "stopped") leapChargePending = null;
    clearInterval(leapWatchTimer);
    leapWatchTimer = null;
    leapPolling = false;
    el.leapDot.classList.remove("polling");
    leapWatchStop = null;
  };
  leapWatchStop = stop;
  leapWatchTimer = pollEvery(async () => {
    try {
      const data = await leesLeapState();
      if (data) {
        if (data.updatedAt && data.updatedAt !== before) {
          before = data.updatedAt;
          // render in eigen try/catch: een fout mag de watch-lus NOOIT wedden
          try { renderLeapStatus(data); } catch (fout) { console.error("renderLeapStatus:", fout); }
          const manual = lastC10Desired?.manual;
          if (manual?.commandId && (manual.action || "set-goal") !== "set-goal") {
            if (commandState(lastC10Desired, lastC10Actual || data) === "pending") return;
            stop();
            return;
          }
          if (verwachting === "charging" && !data.charging && Date.now() < optimistischTot) return;
          if (verwachting === "stopped" && data.charging && Date.now() < optimistischTot) return;
          if (doelVerwacht.leap && Date.now() < doelVerwacht.leap.tot) return;
          stop();
          return;
        }
      }
      const pendel = doelVerwacht.leap;
      if (pendel && Date.now() >= pendel.tot) {
        stop();
        if (data) renderLeapStatus(data);
        else await loadLeapStatus();
        return;
      }
      if (startMetPendel && !pendel) {
        stop();
        return;
      }
      if (!startMetPendel && Date.now() > deadline) {
        stop();
        if (!verwachting) {
          el.leapText.textContent = "Verversen duurde te lang; controleer de Actions-tab en probeer opnieuw";
        }
        await loadLeapStatus();
      }
    } catch {}
  }, 5000);
}

let leapCommandQueue = Promise.resolve();
const LEAP_COMMAND_RESULT_TIMEOUT_MS = 10 * 60 * 1000;
const LEAP_COMMAND_POLL_MS = 5000;

function stopLeapWatch() {
  if (leapWatchStop) {
    leapWatchStop();
    return;
  }
  if (leapWatchTimer) clearInterval(leapWatchTimer);
  leapWatchTimer = null;
  leapPolling = false;
  el.leapDot.classList.remove("polling");
}

async function haalLeapRuns(token) {
  const runsUrl = LEAP_COMMAND_URL.replace(/\/dispatches$/, "/runs");
  const response = await fetch(`${runsUrl}?per_page=20`, {
    cache: "no-store",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
    },
  });
  if (!response.ok) throw new Error(`GitHub runs antwoordde ${response.status}`);
  const data = await response.json();
  return Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
}

async function wachtOpLeapCommand(clientId, token) {
  const deadline = Date.now() + LEAP_COMMAND_RESULT_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const runs = await haalLeapRuns(token);
    const run = runs.find(kandidaat => kandidaat.display_title === clientId || kandidaat.name === clientId);
    if (run?.status === "completed") {
      if (run.conclusion === "success") return run;
      const conclusie = run.conclusion === "cancelled"
        ? "geannuleerd"
        : run.conclusion === "failure" ? "mislukt" : run.conclusion || "onbekend";
      throw new Error(`Leapmotor-run ${run.id} ${conclusie}`);
    }
    await new Promise(resolve => setTimeout(resolve, LEAP_COMMAND_POLL_MS));
  }
  throw new Error("Time-out bij ophalen van de Leapmotor-commando-uitslag");
}

function dispatchLeapCommand(inputs, behoudWatch = false, commandId = null) {
  const clientId = commandId || nieuwCommandId("leap");
  const { actie, percentage, baseChargeLimit, ...overig } = inputs;
  const commandInputs = {
    ...overig,
    action: actie || "set-goal",
    commandId: clientId,
    commandSource: inputs.commandSource || "manual",
    requestedAt: inputs.requestedAt || new Date().toISOString(),
    goalSoc: percentage === undefined || percentage === null ? "" : String(percentage),
    capSoc: inputs.capSoc === undefined || inputs.capSoc === null ? "" : String(inputs.capSoc),
    baseChargeLimit: baseChargeLimit === undefined || baseChargeLimit === null ? "" : String(baseChargeLimit),
  };
  const voerUit = async () => {
    if (!behoudWatch) stopLeapWatch();
    try {
      const token = readLeapPat();
      if (!token) return await dispatchWorkflow(LEAP_COMMAND_URL, commandInputs);
      const response = await dispatchWorkflow(LEAP_COMMAND_URL, commandInputs);
      if (!response?.ok) return response;
      await wachtOpLeapCommand(clientId, token);
      return response;
    } catch (error) {
      if (!behoudWatch) stopLeapWatch();
      throw error;
    }
  };
  const resultaat = leapCommandQueue.then(voerUit, voerUit);
  leapCommandQueue = resultaat.catch(() => {});
  return resultaat;
}

async function leapCommand(actie) {
  if (leapBusy || leapChargePending) return;
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  stopLeapWatch();
  leapBusy = true;
  const commandStartedAt = Date.now();
  if (actie === "charging-start" || actie === "charging-stop") {
    leapChargePending = actie;
    leapKlaar = false;
    werkLeapChargeKlasseBij(lastLeapData || {});
    const melding = actie === "charging-start" ? "Laden wordt gestart…" : "Laden wordt gestopt…";
    el.leapText.textContent = melding;
    el.leapCharge.title = melding;
    el.leapCharge.setAttribute("aria-label", melding);
  } else if (actie === "wake") {
    el.leapText.textContent = "Wordt gewekt…";
  }
  try {
    const response = await dispatchLeapCommand({ actie }, true);
    if (response && response.ok) {
      if (actie === "charging-start") {
        leapCharging = true;
        leapStopGezien = false;
        schrijfAppLaden(LEAP_APPLADEN_KEY, true);
        el.leapText.textContent = "Laden wordt gestart…";
        el.leapCharge.classList.add("on");
        setSlim(el.leapSlim, LEAP_SLIM_KEY, false, "leap");
        startLaadMonitor("leap");
        watchLeapStatus(lastLeapUpdatedAt, "charging");
      } else if (actie === "charging-stop") {
        leapCharging = false;
        leapStopGezien = true;
        schrijfAppLaden(LEAP_APPLADEN_KEY, false);
        el.leapText.textContent = "Laden wordt gestopt…";
        el.leapCharge.classList.remove("on");
        watchLeapStatus(lastLeapUpdatedAt, "stopped");
      } else if (actie === "wake") {
        await leesStatusNaWake("leap", commandStartedAt);
      }
    } else {
      leapChargePending = null;
      stopLeapWatch();
      werkLeapChargeKlasseBij(lastLeapData || {});
      el.leapText.textContent = `Commando mislukt: GitHub antwoordde ${response ? response.status : "een fout"}.`;
    }
  } catch (error) {
    leapChargePending = null;
    stopLeapWatch();
    werkLeapChargeKlasseBij(lastLeapData || {});
    el.leapText.textContent = `Commando mislukt: ${error.message}`;
  } finally {
    leapBusy = false;
  }
}

function leapToggleCharge() {
  return leapCommand(leapCharging ? "charging-stop" : "charging-start");
}

async function saveLeapPat() {
  const value = el.leapPat.value.trim();
  if (!value) {
    el.leapTokenMsg.textContent = "Plak eerst een token.";
    return;
  }
  el.leapPatSave.disabled = true;
  el.leapTokenMsg.textContent = "Token controleren\u2026";
  try {
    const check = await fetch("https://api.github.com/repos/gijs1976/Stroomprijzen/actions/workflows", {
      headers: {
        Authorization: `Bearer ${value}`,
        Accept: "application/vnd.github+json",
      },
    });
    if (check.status === 401) {
      el.leapTokenMsg.textContent = "GitHub zegt 401: token ongeldig of verlopen. Genereer een nieuw token en plak het opnieuw.";
      return;
    }
    if (check.status === 403) {
      el.leapTokenMsg.textContent = "GitHub zegt 403: token heeft geen toegang. Zet bij het token Permissions: Actions = Read and write, en Repository access: Stroomprijzen.";
      return;
    }
    if (check.status === 404) {
      el.leapTokenMsg.textContent = "GitHub zegt 404: repository niet gevonden bij dit token. Zet Repository access op Stroomprijzen.";
      return;
    }
    if (!check.ok) {
      el.leapTokenMsg.textContent = `GitHub antwoordde ${check.status} bij het testen van het token.`;
      return;
    }
    const data = await check.json();
    const workflows = data.workflows ?? [];
    const exists = ["C10 driver", "C10 desired"].every((naam) =>
      workflows.some((workflow) => workflow.name === naam)
    );
    if (!exists) {
      el.leapTokenMsg.textContent = "Token werkt, maar de C10-workflows zijn niet gevonden in deze repo.";
      return;
    }
    try {
      localStorage.setItem(LEAP_PAT_KEY, value);
    } catch {}
    el.leapPat.value = "";
    el.leapTokenMsg.textContent = "";
    el.leapToken.hidden = true;
    forceLeapPoll();
  } catch (error) {
    el.leapTokenMsg.textContent = `Token testen mislukt: ${error.message}`;
  } finally {
    el.leapPatSave.disabled = false;
  }
}

el.leapPatSave.addEventListener("click", saveLeapPat);
el.leapPat.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    saveLeapPat();
  }
});

function readFlag(key) {
  try {
    if (localStorage.getItem(key) !== null) return localStorage.getItem(key) === "1";
  } catch {}
  return true;
}

function readNumber(key, fallback) {
  try {
    if (localStorage.getItem(key) !== null) {
      const stored = Number(localStorage.getItem(key));
      if (Number.isFinite(stored)) return stored;
    }
  } catch {}
  return fallback;
}

const ebtRaw = readNumber(EBT_KEY, DEFAULT_EBT);
const opslagRaw = readNumber(OPSLAG_KEY, DEFAULT_OPSLAG);
state.ebtAan = readFlag(EBT_AAN_KEY);
state.opslagAan = readFlag(OPSLAG_AAN_KEY);
el.ebt.value = ebtRaw.toFixed(5);
el.opslag.value = opslagRaw.toFixed(2);
el.ebtAan.checked = state.ebtAan;
el.opslagAan.checked = state.opslagAan;
state.ebt = state.ebtAan ? ebtRaw : 0;
state.opslag = state.opslagAan ? opslagRaw : 0;
el.ebtVeld.classList.toggle("uit", !state.ebtAan);
el.opslagVeld.classList.toggle("uit", !state.opslagAan);

setInterval(renderNowPrice, 60000);
// Eén 5-min-lus: leest statusbestanden + synchroniseert slim-instellingen
setInterval(load, 3600000);

if ("serviceWorker" in navigator) {
  // updateViaCache: "none" -> browser checkt sw.js altijd vers via netwerk,
  // dus een nieuwe deploy is bij heropenen van de app direct actief
  navigator.serviceWorker.register("./sw.js?v=449", { updateViaCache: "none" });
}

el.teslaDot.addEventListener("click", forceTeslaPoll);
el.teslaDot.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    forceTeslaPoll();
  }
});
function teslaToggleCharge() {
  return teslaCommand(teslaCharging ? "charging-stop" : "charging-start");
}

function teslaTapTile() {
  if (teslaAsleep) return teslaCommand("wake");
  if (teslaKlaar) return forceTeslaPoll();
  if (el.teslaSlim.checked && lastTeslaData
    && lastTeslaData.thuis === true && lastTeslaData.plugged === true) return;
  return teslaToggleCharge();
}

el.teslaCharge.addEventListener("click", teslaTapTile);
el.teslaCharge.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    teslaTapTile();
  }
});

el.teslaText.addEventListener("click", () => {
  if (teslaAsleep) teslaCommand("wake");
});

function leapTapTile() {
  if (leapKlaar) return forceLeapPoll();
  if (el.leapSlim.checked && lastLeapData
    && lastLeapData.thuis === true && lastLeapData.plugged === true) return;
  return leapToggleCharge();
}

el.leapCharge.addEventListener("click", leapTapTile);
el.leapCharge.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    leapTapTile();
  }
});

el.leapDoelOpslaan.addEventListener("click", () => doelOpslaan("leap"));
el.teslaDoelOpslaan.addEventListener("click", () => doelOpslaan("tesla"));
el.leapDoelInput.addEventListener("input", () => {
  doelDesync.leap = null;
  el.leapDoelNu.textContent = "";
  el.leapDoelNu.classList.remove("fout");
  werkDoelKnopBij("leap", el.leapDoelInput, el.leapDoelOpslaan, LEAP_DOEL_KEY);
});
el.teslaDoelInput.addEventListener("input", () => {
  doelDesync.tesla = null;
  el.teslaDoelNu.textContent = "";
  el.teslaDoelNu.classList.remove("fout");
  werkDoelKnopBij("tesla", el.teslaDoelInput, el.teslaDoelOpslaan, TESLA_DOEL_KEY);
});

function readBool(key) {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function setDoel(nuEl, inputEl, key, waarde) {
  nuEl.textContent = "";
  nuEl.classList.remove("fout");
  try {
    localStorage.setItem(key, String(waarde));
  } catch {}
  if (document.activeElement !== inputEl) {
    inputEl.value = waarde;
    inputEl.placeholder = String(waarde);
  }
}

const DOEL_CHECK_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6L9 17l-5-5"/></svg>';
const DOEL_PENDEL_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></svg>';
const doelSaveSvg = new WeakMap();
const doelVerwacht = { leap: null, tesla: null };
let leapDoelGeneratie = 0;
let teslaDoelGeneratie = 0;
const doelDesync = { leap: null, tesla: null };
const DOEL_BEVESTIG_MS = 600000; // harde cap: daarna echt als mislukt beschouwen
const DOEL_VERWACHT_KEY = { leap: "stroomprijzen.doelverwacht.leap.v1", tesla: "stroomprijzen.doelverwacht.tesla.v1" };
// Pending doel-SOC volharden in localStorage: ook na een herladen van de app
// (tussen drag en bevestiging) mag het bolletje niet terugspringen naar de
// laatst gepubliceerde (mogelijk nog oude) chargeLimit.
function bewaarDoelVerwacht(naam) {
  try {
    const v = doelVerwacht[naam];
    if (v) localStorage.setItem(DOEL_VERWACHT_KEY[naam], JSON.stringify(v));
    else localStorage.removeItem(DOEL_VERWACHT_KEY[naam]);
  } catch {}
}
function herstelDoelVerwacht() {
  for (const naam of ["leap", "tesla"]) {
    try {
      const raw = localStorage.getItem(DOEL_VERWACHT_KEY[naam]);
      if (!raw) continue;
      const v = JSON.parse(raw);
      if (v && Number.isFinite(v.waarde) && v.tot > Date.now()) doelVerwacht[naam] = v;
      else localStorage.removeItem(DOEL_VERWACHT_KEY[naam]);
    } catch {}
  }
}

function werkDoelKnopBij(naam, inputEl, knopEl, key) {
  const nuEl = naam === "leap" ? el.leapDoelNu : el.teslaDoelNu;
  const label = naam === "leap" ? "C10" : "Max";
  const verwacht = doelVerwacht[naam];
  if (verwacht && Date.now() < verwacht.tot) {
    knopEl.innerHTML = DOEL_PENDEL_SVG;
    knopEl.classList.remove("doel-opgeslagen", "doel-fout");
    return;
  }
  const data = naam === "leap" ? lastLeapData : lastTeslaData;
  let referentie = data ? data.chargeLimit : null;
  if (referentie === null || referentie === undefined) {
    try {
      referentie = localStorage.getItem(key);
    } catch {
      referentie = null;
    }
  }
  if (verwacht) {
    doelVerwacht[naam] = null;
    bewaarDoelVerwacht(naam);
    if (referentie !== null && referentie !== undefined && Number(referentie) !== Number(verwacht.waarde)) {
      doelDesync[naam] = { verwacht: verwacht.waarde, echt: referentie };
    }
  }
  const desync = doelDesync[naam];
  if (desync) {
    if (referentie !== null && referentie !== undefined && Number(referentie) === Number(desync.verwacht)) {
      doelDesync[naam] = null;
      nuEl.textContent = "";
      nuEl.classList.remove("fout");
    } else if (referentie !== null && referentie !== undefined) {
      nuEl.textContent = desync.melding || `${label} heeft ${desync.verwacht}% niet bevestigd (auto staat op ${referentie}%).`;
      nuEl.classList.add("fout");
    }
  }
  const invoer = Number(inputEl.value);
  const sync = inputEl.value !== "" && referentie !== null && referentie !== undefined && Number.isFinite(invoer) && invoer === Number(referentie) && !doelTijdPending[naam];
  if (!doelSaveSvg.has(knopEl)) {
    doelSaveSvg.set(knopEl, knopEl.innerHTML);
  }
  knopEl.innerHTML = sync ? DOEL_CHECK_SVG : doelSaveSvg.get(knopEl);
  knopEl.classList.toggle("doel-opgeslagen", sync);
  knopEl.classList.toggle("doel-fout", !!doelDesync[naam]);
}

function verwerkC10DoelState(data) {
  const desired = lastC10Desired;
  const actual = lastC10Actual || data;
  const manual = desired?.manual;
  const commandId = manual?.commandId;
  const pending = doelVerwacht.leap;
  const target = goalTarget(desired);
  const nuEl = el.leapDoelNu;
  const inputEl = el.leapDoelInput;
  const knopEl = el.leapDoelOpslaan;
  if ((manual?.action || "set-goal") !== "set-goal") {
    werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
    return;
  }
  if (pending?.commandId && pending.commandId !== commandId) {
    werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
    return;
  }
  if (doelDesync.leap?.commandId && doelDesync.leap.commandId !== commandId) {
    werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
    return;
  }
  if (!commandId) {
    if (target !== null && !pending && !doelDesync.leap) {
      setDoel(nuEl, inputEl, LEAP_DOEL_KEY, target);
    }
    werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
    return;
  }
  const state = goalCommandState(desired, actual);
  const raw = actual?.rawChargeLimit ?? actual?.chargeLimit ?? null;
  const toonRuweLimiet = () => {
    if (raw === null || raw === undefined) return;
    for (const status of [data, actual]) {
      if (!status) continue;
      status.chargeLimit = raw;
      status.limietVerlaagd = false;
    }
  };
  if (state === "pending") {
    doelDesync.leap = null;
    nuEl.textContent = "";
    nuEl.classList.remove("fout");
    if (pending?.commandId !== commandId) {
      const gestart = Date.parse(manual.requestedAt) || Date.now();
      doelVerwacht.leap = {
        waarde: manual.goalSoc,
        tot: gestart + DOEL_BEVESTIG_MS,
        gestart,
        commandId,
      };
      bewaarDoelVerwacht("leap");
    }
    werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
    return;
  }
  if (pending?.commandId === commandId) {
    doelVerwacht.leap = null;
    bewaarDoelVerwacht("leap");
  }
  if (state === "confirmed") {
    doelDesync.leap = null;
    nuEl.textContent = "";
    nuEl.classList.remove("fout");
    setDoel(nuEl, inputEl, LEAP_DOEL_KEY, manual.goalSoc);
    stopDoelWatch("leap");
  } else if (state === "failed") {
    const melding = actual?.error || `doel ${manual.goalSoc}% niet bevestigd`;
    doelDesync.leap = { verwacht: manual.goalSoc, echt: raw, melding, commandId };
    toonRuweLimiet();
    if (raw !== null) setDoel(nuEl, inputEl, LEAP_DOEL_KEY, raw);
    nuEl.textContent = melding;
    nuEl.classList.add("fout");
    stopDoelWatch("leap");
  } else {
    const history = actual?.lastCommand;
    if (history?.commandId === commandId && history.commandStatus === "failed") {
      const melding = history.error || `doel ${manual.goalSoc}% niet bevestigd`;
      doelDesync.leap = { verwacht: manual.goalSoc, echt: raw, melding, commandId };
      toonRuweLimiet();
      if (raw !== null) setDoel(nuEl, inputEl, LEAP_DOEL_KEY, raw);
      nuEl.textContent = melding;
      nuEl.classList.add("fout");
    } else {
      doelDesync.leap = null;
      nuEl.textContent = "";
      nuEl.classList.remove("fout");
      if (target !== null) setDoel(nuEl, inputEl, LEAP_DOEL_KEY, target);
    }
  }
  werkDoelKnopBij("leap", inputEl, knopEl, LEAP_DOEL_KEY);
}

function verwerkC10ActieState(data) {
  const desired = lastC10Desired;
  const manual = desired?.manual;
  if (!manual?.commandId || (manual.action || "set-goal") === "set-goal") return;
  const actual = lastC10Actual || data;
  const state = commandState(desired, actual);
  if (state === "pending") {
    if (leapPolling) el.leapDot.classList.add("polling");
    return;
  }
  stopLeapWatch();
  if (state === "failed") {
    const melding = actual?.error || actual?.lastCommand?.error || `C10-actie ${manual.action} niet bevestigd`;
    el.leapText.textContent = melding;
  }
}

function verwerkDoelLimiet(naam, nuEl, inputEl, knopEl, key, limiet, updatedAt) {
  const verwacht = doelVerwacht[naam];
  if (verwacht) {
    // Bevestig alleen bij een match van een status die ná het versturen van het
    // commando is opgehaald (updatedAt >= gestart). Een oude status mag de
    // pending waarde niet bevestigen.
    const echt = !updatedAt || !verwacht.gestart || Date.parse(updatedAt) >= verwacht.gestart - 10000;
    if (echt && Number(limiet) === Number(verwacht.waarde)) {
      doelVerwacht[naam] = null;
      bewaarDoelVerwacht(naam);
      doelDesync[naam] = null;
      nuEl.textContent = "";
      nuEl.classList.remove("fout");
      setDoel(nuEl, inputEl, key, limiet);
      // de marker rendert vóór deze functie in dezelfde render; verwijder de
      // pending-klasse direct, anders blijft het bolletje licht tot de volgende render
      const meterEl = naam === "leap" ? el.leapMeter : el.teslaMeter;
      const mk = meterEl ? meterEl.querySelector(".accu-marker-doel") : null;
      if (mk) mk.classList.remove("pending");
      if (naam === "leap") {
        if (leapWatchStop) leapWatchStop();
      } else if (teslaWatchStop) {
        teslaWatchStop();
      }
    }
    // Let op: géén vervroegde afwijzing op mismatch — een status-run die vóór
    // het commando in de wachtrij stond, kan met een nieuwere updatedAt tóch
    // de oude waarde publiceren (out-of-order). Alleen een match bevestigt;
    // bij echte afwijzing grijpt de cap (DOEL_BEVESTIG_MS) in werkDoelKnopBij.
  } else if (!doelDesync[naam]) {
    let opgeslagen = null;
    try {
      opgeslagen = localStorage.getItem(key);
    } catch {}
    const ongewijzigd = inputEl.value === "" || (opgeslagen !== null && opgeslagen !== undefined && Number(inputEl.value) === Number(opgeslagen));
    if (ongewijzigd) {
      setDoel(nuEl, inputEl, key, limiet);
    }
  }
  werkDoelKnopBij(naam, inputEl, knopEl, key);
}

function leesDoelInvoer(nuEl, inputEl) {
  const waarde = Number(inputEl.value);
  if (!inputEl.value || !Number.isFinite(waarde) || waarde < 50 || waarde > 100) {
    nuEl.textContent = "vul 50-100 in";
    nuEl.classList.add("fout");
    setTimeout(() => {
      nuEl.classList.remove("fout");
      nuEl.textContent = "";
    }, 3000);
    return null;
  }
  return Math.round(waarde);
}

const DOEL_CFG = {
  leap: { nuEl: () => el.leapDoelNu, inputEl: () => el.leapDoelInput, knopEl: () => el.leapDoelOpslaan, url: LEAP_DESIRED_URL, key: LEAP_DOEL_KEY, tijdKey: LEAP_TIJD_KEY },
  tesla: { nuEl: () => el.teslaDoelNu, inputEl: () => el.teslaDoelInput, knopEl: () => el.teslaDoelOpslaan, url: TESLA_COMMAND_URL, key: TESLA_DOEL_KEY, tijdKey: TESLA_TIJD_KEY },
};

function dispatchC10Doel(waarde, commando = null) {
  const commandId = commando?.commandId || nieuwCommandId("leap");
  const requestedAt = commando?.requestedAt || new Date().toISOString();
  return dispatchWorkflow(LEAP_DESIRED_URL, {
    action: "set-goal",
    goalSoc: String(waarde),
    commandId,
    commandSource: "manual",
    requestedAt,
  });
}

function dispatchDoelCommando(naam, waarde, behoudWatch = false, commando = null) {
  if (naam === "leap") return dispatchC10Doel(waarde, commando);
  const inputs = {
    actie: "set-charging-limit",
    percentage: String(waarde),
    commandSource: "manual",
    requestedAt: commando?.requestedAt || new Date().toISOString(),
  };
  return dispatchTeslaCommand(inputs, behoudWatch, commando?.commandId || null);
}

function stopDoelWatch(naam) {
  if (naam === "leap") stopLeapWatch();
  else stopTeslaWatch();
}

function startDoelWatch(naam) {
  if (naam === "leap") forceLeapPoll(false, true, "doel-wijziging");
  else forceTeslaPoll(false, true, "doel-wijziging");
}

function verversDoelStatus(naam) {
  if (doelVerwacht[naam]) startDoelWatch(naam);
  else if (naam === "leap") loadLeapStatus();
  else loadTeslaStatus();
}

function faalDoel(naam, waarde, melding, commandId = null) {
  const cfg = DOEL_CFG[naam];
  const data = naam === "leap" ? lastLeapData : lastTeslaData;
  const echt = data ? (naam === "leap" ? data.rawChargeLimit ?? data.chargeLimit : data.chargeLimit) : null;
  stopDoelWatch(naam);
  doelVerwacht[naam] = null;
  bewaarDoelVerwacht(naam);
  doelDesync[naam] = { verwacht: waarde, echt, melding, commandId };
  if (echt !== null && echt !== undefined) {
    setDoel(cfg.nuEl(), cfg.inputEl(), cfg.key, echt);
  }
  if (naam === "leap" && lastLeapData) {
    if (echt !== null && echt !== undefined) {
      lastLeapData.chargeLimit = echt;
      lastLeapData.limietVerlaagd = false;
    }
    renderLeapStatus(lastLeapData);
  }
  if (naam === "tesla" && lastTeslaData) renderTeslaStatus(lastTeslaData);
  cfg.nuEl().textContent = melding;
  cfg.nuEl().classList.add("fout");
}

function isActueleDoelGeneratie(naam, generatie) {
  return generatie === (naam === "leap" ? leapDoelGeneratie : teslaDoelGeneratie);
}

// Doel-SOC zetten (via opslaan-knop of verslepen van het bolletje in de balk)
async function doelZet(naam, waarde) {
  const cfg = DOEL_CFG[naam];
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  // Gewijzigde eindtijd nu pas echt opslaan (samen met het doel)
  if (doelTijdPending[naam]) {
    const nieuw = doelTijdPending[naam];
    slimCentraal.eindtijd[naam] = nieuw;
    try {
      localStorage.setItem(cfg.tijdKey, nieuw);
    } catch {}
    doelTijdPending[naam] = null;
    schrijfSlimCentraal();
    blokFlipTijd[naam] = Date.now();
    render();
  }
  // Alleen de eindtijd gewijzigd (doel ongewijzigd)? Dan is set-charging-limit
  // overbodig: geen pendel en geen knipperende watch starten.
  const data0 = naam === "leap" ? lastLeapData : lastTeslaData;
  if (data0 && data0.chargeLimit !== null && data0.chargeLimit !== undefined
      && Number(data0.chargeLimit) === Number(waarde)) {
    // save-icoon direct verversen (render() doet dat niet) zodat het niet blijft staan
    werkDoelKnopBij(naam, cfg.inputEl(), cfg.knopEl(), cfg.key);
    render();
    // car-tegel direct her-renderen zodat de slim-melding (stopt om …) meteen mee is
    if (naam === "leap" && lastLeapData) renderLeapStatus(lastLeapData);
    if (naam === "tesla" && lastTeslaData) renderTeslaStatus(lastTeslaData);
    return;
  }
  const generatie = naam === "leap" ? ++leapDoelGeneratie : ++teslaDoelGeneratie;
  stopDoelWatch(naam);
  cfg.knopEl().disabled = true;
  // Optimistisch: doelVerwacht direct zetten (vóór de dispatch-await) en
  // persisteren. Een status-render in het dispatch-venster mag het bolletje
  // niet terugzetten naar de oude waarde.
  const gestart = Date.now();
  const commando = { commandId: nieuwCommandId(naam), requestedAt: new Date(gestart).toISOString() };
  doelVerwacht[naam] = { waarde, tot: gestart + DOEL_BEVESTIG_MS, gestart, ...commando };
  bewaarDoelVerwacht(naam);
  werkDoelKnopBij(naam, cfg.inputEl(), cfg.knopEl(), cfg.key);
  if (naam === "leap" && lastLeapData) renderLeapStatus(lastLeapData);
  if (naam === "tesla" && lastTeslaData) renderTeslaStatus(lastTeslaData);
  try {
    startDoelWatch(naam);
    const response = await dispatchDoelCommando(naam, waarde, true, commando);
    if (!isActueleDoelGeneratie(naam, generatie)) return;
    if (response && response.ok) {
      setDoel(cfg.nuEl(), cfg.inputEl(), cfg.key, waarde);
      doelDesync[naam] = null;
      werkDoelKnopBij(naam, cfg.inputEl(), cfg.knopEl(), cfg.key);
      // meteen re-render zodat het bolletje direct 'pending' (licht) wordt
      if (naam === "leap" && lastLeapData) renderLeapStatus(lastLeapData);
      if (naam === "tesla" && lastTeslaData) renderTeslaStatus(lastTeslaData);
      verversDoelStatus(naam);
      // Nieuw doel = andere laadblokken: server-blokken ongeldig maken zodat
      // de grafiek meteen lokaal met het nieuwe doel rekent (blokVoorAuto-
      // fallback). Zodra de slim-keten de nieuwe blokken heeft (cron of sync)
      // wint de serverversie weer, zonder extra Leapmotor-login hier.
      blokFlipTijd[naam] = Date.now();
      render();
      setTimeout(() => {
        loadLeapStatus();
        loadTeslaStatus();
      }, 60000);
      setTimeout(() => {
        loadLeapStatus();
        loadTeslaStatus();
      }, DOEL_BEVESTIG_MS + 20000);
      // NB: geen auto-retry hier — commando-runs draaien in een eigen concurrency-groep,
      // los van de frequente status-runs (anders worden ze geannuleerd).
    } else {
      faalDoel(naam, waarde, `versturen mislukt (${response ? response.status : "fout"})`, commando.commandId);
    }
  } catch (error) {
    if (!isActueleDoelGeneratie(naam, generatie)) return;
    faalDoel(naam, waarde, `versturen mislukt: ${error.message}`, commando.commandId);
  } finally {
    if (isActueleDoelGeneratie(naam, generatie)) cfg.knopEl().disabled = false;
  }
}

async function doelOpslaan(naam) {
  const cfg = DOEL_CFG[naam];
  const waarde = leesDoelInvoer(cfg.nuEl(), cfg.inputEl());
  if (waarde === null) return;
  await doelZet(naam, waarde);
}

// Doel-SOC verslepen in de auto-balk: bolletje volgen, bij loslaten doel zetten
function bindDoelMarkerDrag(naam, meter) {
  const marker = meter.querySelector(".accu-marker-doel");
  if (!marker) return;
  let dragging = false;
  let dragWaarde = null; // render tussendoor mag textContent resetten; deze niet
  marker.addEventListener("pointerdown", (event) => {
    if (marker.hidden) return;
    dragging = true;
    dragWaarde = null;
    marker.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  marker.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    const rect = meter.getBoundingClientRect();
    const pct = Math.min(100, Math.max(50, Math.round(((event.clientX - rect.left) / rect.width) * 100)));
    dragWaarde = pct;
    marker.style.left = `${Math.min(96, Math.max(4, pct))}%`;
    marker.textContent = `${pct}`;
  });
  marker.addEventListener("pointerup", async () => {
    if (!dragging) return;
    dragging = false;
    const waarde = dragWaarde ?? Math.round(Number(marker.textContent));
    dragWaarde = null;
    if (Number.isFinite(waarde) && waarde >= 50 && waarde <= 100) {
      await doelZet(naam, waarde);
    }
  });
  marker.addEventListener("pointercancel", () => { dragging = false; dragWaarde = null; });
}
bindDoelMarkerDrag("leap", el.leapMeter);
bindDoelMarkerDrag("tesla", el.teslaMeter);

// Tik op de balk (niet op het bolletje) zet ook het doel-SOC op die positie
function bindDoelMeterTap(naam, meter) {
  if (!meter) return;
  let downX = null;
  meter.addEventListener("pointerdown", (event) => {
    if (event.target.closest && event.target.closest(".accu-marker-doel")) return; // slepen regelt het bolletje zelf
    downX = event.clientX;
  });
  meter.addEventListener("pointerup", (event) => {
    if (downX === null) return;
    const wasTap = Math.abs(event.clientX - downX) <= 6;
    downX = null;
    if (!wasTap) return;
    if (event.target.closest && event.target.closest(".accu-marker-doel")) return;
    const rect = meter.getBoundingClientRect();
    const pct = Math.min(100, Math.max(50, Math.round(((event.clientX - rect.left) / rect.width) * 100)));
    doelZet(naam, pct);
  });
  meter.addEventListener("pointercancel", () => { downX = null; });
}
bindDoelMeterTap("leap", el.leapMeter);
bindDoelMeterTap("tesla", el.teslaMeter);

let syncKlaar = false;

async function schrijfSlimCentraal() {
  if (!syncKlaar) return null;
  const response = await dispatchWorkflow(SLIM_INSTELLINGEN_URL, {
    slimLeap: slimCentraal.slim.leap ? "true" : "false",
    slimTesla: slimCentraal.slim.tesla ? "true" : "false",
    eindtijdLeap: slimCentraal.eindtijd.leap || "",
    eindtijdTesla: slimCentraal.eindtijd.tesla || "",
    prioLeap: slimCentraal.prioriteit.leap,
    prioTesla: slimCentraal.prioriteit.tesla,
    minSocLeap: String(slimCentraal.minSoc.leap),
    minSocTesla: String(slimCentraal.minSoc.tesla),
    clientTs: String(Date.now()), // newest-wins guard tegen gelijktijdige instellingen-runs
  });
  if (response && !response.ok) {
    console.warn(`Slim-instellingen versturen mislukt: ${response.status}`);
  }
  return response;
}

function alleenTesla(waarden) {
  return Object.fromEntries(Object.entries(waarden || {}).filter(([naam]) => naam === "tesla"));
}

async function syncSlimCentraal() {
  try {
    const data = await haalStatusBestand("slim-state.json");
    if (!data) return;
    syncKlaar = true;
    const centraalActief = typeof data.updatedAt === "string" && data.updatedAt !== "";
    if (!centraalActief) {
      if (slimCentraal.slim.leap || slimCentraal.slim.tesla
        || slimCentraal.eindtijd.leap || slimCentraal.eindtijd.tesla) {
        schrijfSlimCentraal();
      }
      return;
    }
    if (typeof data.slim?.leap === "boolean" && (!blokFlipTijd.leap || Date.parse(data.updatedAt || "") >= blokFlipTijd.leap)) {
      slimCentraal.slim.leap = data.slim.leap;
      setSlim(el.leapSlim, LEAP_SLIM_KEY, data.slim.leap);
    }
    if (typeof data.slim?.tesla === "boolean" && (!blokFlipTijd.tesla || Date.parse(data.updatedAt || "") >= blokFlipTijd.tesla)) {
      slimCentraal.slim.tesla = data.slim.tesla;
      setSlim(el.teslaSlim, TESLA_SLIM_KEY, data.slim.tesla);
    }
    slimCentraal.updatedAt = typeof data.updatedAt === "string" ? data.updatedAt : "";
    if (data.laadblokken && typeof data.laadblokken === "object") {
      for (const naam of ["tesla"]) {
        const blok = data.laadblokken[naam];
        if (blok && Array.isArray(blok.uren)) {
          slimCentraal.laadblokken[naam] = {
            uren: blok.uren.filter(Number.isFinite),
            melding: typeof blok.melding === "string" ? blok.melding : "",
            nodig: Number.isFinite(blok.nodig) ? blok.nodig : null,
          };
        }
      }
    }
    if (data.powerKw && typeof data.powerKw === "object") {
      slimCentraal.powerKw = { ...slimCentraal.powerKw, ...data.powerKw };
    }
    if (data.capKwh && typeof data.capKwh === "object") {
      slimCentraal.capKwh = { ...slimCentraal.capKwh, ...data.capKwh };
    }
    if (data.laatsteSoc && typeof data.laatsteSoc === "object") {
      slimCentraal.laatsteSoc = { ...slimCentraal.laatsteSoc, ...alleenTesla(data.laatsteSoc) };
    }
    if (data.laatsteLimiet && typeof data.laatsteLimiet === "object") {
      slimCentraal.laatsteLimiet = { ...slimCentraal.laatsteLimiet, ...alleenTesla(data.laatsteLimiet) };
    }
    if (data.laatsteSlimStop && typeof data.laatsteSlimStop === "object") {
      slimCentraal.laatsteSlimStop = { ...slimCentraal.laatsteSlimStop, ...alleenTesla(data.laatsteSlimStop) };
    }
    if (data.appLaden && typeof data.appLaden === "object") {
      slimCentraal.appLaden = { ...slimCentraal.appLaden, ...alleenTesla(data.appLaden) };
    }
    if (data.teLangzaam && typeof data.teLangzaam === "object") {
      slimCentraal.teLangzaam = { ...slimCentraal.teLangzaam, ...alleenTesla(data.teLangzaam) };
    }
    if (data.eindtijd && typeof data.eindtijd === "object") {
      for (const [naam, input, key] of [["leap", el.leapDoelTijd, LEAP_TIJD_KEY], ["tesla", el.teslaDoelTijd, TESLA_TIJD_KEY]]) {
        const waarde = typeof data.eindtijd[naam] === "string" ? data.eindtijd[naam] : "";
        slimCentraal.eindtijd[naam] = waarde;
        if (document.activeElement !== input) input.value = waarde;
        try {
          localStorage.setItem(key, waarde);
        } catch {}
      }
    }
    if (data.prioriteit && typeof data.prioriteit === "object") {
      for (const naam of ["leap", "tesla"]) {
        if (data.prioriteit[naam] === "duur" || data.prioriteit[naam] === "soc") {
          slimCentraal.prioriteit[naam] = data.prioriteit[naam];
        }
      }
    }
    if (data.minSoc && typeof data.minSoc === "object") {
      for (const naam of ["leap", "tesla"]) {
        const w = data.minSoc[naam];
        const ondergrens = naam === "leap" ? 50 : 5;
        if (Number.isFinite(w) && w >= ondergrens && w <= 100) {
          slimCentraal.minSoc[naam] = Math.round(w);
          try { localStorage.setItem(MIN_SOC_KEYS[naam], String(slimCentraal.minSoc[naam])); } catch {}
          const input = naam === "leap" ? el.minSocLeapInput : el.minSocTeslaInput;
          if (document.activeElement !== input) input.value = String(slimCentraal.minSoc[naam]);
          werkMinSocKnopBij(naam);
        }
      }
    } else if (Number.isFinite(data.minSoc)) {
      // legacy: enkel getal -> Max-waarde; C10 altijd minimaal 50
      const n = Math.round(data.minSoc);
      slimCentraal.minSoc.tesla = Math.min(100, Math.max(5, n));
      slimCentraal.minSoc.leap = 50;
      try {
        localStorage.setItem(MIN_SOC_KEYS.tesla, String(slimCentraal.minSoc.tesla));
        localStorage.setItem(MIN_SOC_KEYS.leap, "50");
      } catch {}
      if (document.activeElement !== el.minSocTeslaInput) el.minSocTeslaInput.value = String(slimCentraal.minSoc.tesla);
      if (document.activeElement !== el.minSocLeapInput) el.minSocLeapInput.value = "50";
      werkMinSocKnopBij("leap"); werkMinSocKnopBij("tesla");
    }
    if (lastLeapData) renderLeapStatus(lastLeapData);
    if (lastTeslaData) renderTeslaStatus(lastTeslaData);
    if (state.days.size > 0) render();
  } catch {}
}

function setSlim(input, key, value, naam) {
  input.checked = value;
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {}
  if (naam) {
    slimCentraal.slim[naam] = value;
    planSlimCentraal();
  }
}

const SESSIE_KEYS = { leap: "slimSessieLeap", tesla: "slimSessieTesla" };

function leesJsonOpslag(key) {
  try {
    const ruw = localStorage.getItem(key);
    return ruw ? JSON.parse(ruw) : null;
  } catch {
    return null;
  }
}

function schrijfJsonOpslag(key, waarde) {
  try {
    if (waarde === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(waarde));
  } catch {}
}

function werkSessieBij(naam, data) {
  const soc = data.soc;
  if (soc === null || soc === undefined || data.asleep === true) {
    return leesJsonOpslag(SESSIE_KEYS[naam]);
  }
  const key = SESSIE_KEYS[naam];
  if (data.charging !== true) {
    if (data.plugged !== true) schrijfJsonOpslag(key, null);
    return leesJsonOpslag(key);
  }
  let sessie = leesJsonOpslag(key);
  if (sessie && sessie.v !== 2) {
    // sessie van vóór v402 (startSoc uit stale rust-SOC) -> weggooien; de
    // voltooid-melding gaf anders een veel te hoge kWh (bv. 25 kWh bij 1-2%)
    schrijfJsonOpslag(key, null);
    sessie = null;
  }
  if (!sessie) {
    // referentie = de actuele SOC op het moment dat laden start; bij einde
    // sessie is (soc - startSoc) de bijgeladen energie
    sessie = { startSoc: soc, start: Date.now(), v: 2 };
    schrijfJsonOpslag(key, sessie);
  }
  return sessie;
}

function sessiekosten(naam, data) {
  const sessie = leesJsonOpslag(SESSIE_KEYS[naam]);
  const cap = slimCentraal.capKwh?.[naam];
  const soc = data.soc;
  if (!sessie || !cap || soc === null || soc === undefined) return null;
  if (!Number.isFinite(sessie.startSoc) || soc <= sessie.startSoc) return null;
  const energie = ((soc - sessie.startSoc) / 100) * cap;
  const prijzen = new Map();
  for (const punten of state.days.values()) {
    for (const punt of punten) {
      prijzen.set(punt.start, punt.price + state.ebt + state.opslag);
    }
  }
  const eersteUur = Math.floor(sessie.start / HOUR_MS);
  const laatsteUur = Math.floor(Date.now() / HOUR_MS);
  if (laatsteUur < eersteUur) return null;
  // slim laden laadt alleen in de blok-uren: dáár is de werkelijk betaalde
  // prijs. Gemiddelde dus over blok-uren in het venster; fallback (bv.
  // handmatig geladen) = alle uren in het venster.
  const blokUren = new Set((laadBlokken[naam]?.uren || []));
  let som = 0;
  let bekendeUren = 0;
  let blokSom = 0;
  let blokBekend = 0;
  for (let uur = eersteUur; uur <= laatsteUur; uur++) {
    const prijs = prijzen.get(uur * HOUR_MS);
    if (prijs === undefined) continue;
    som += prijs;
    bekendeUren++;
    if (blokUren.has(uur * HOUR_MS)) {
      blokSom += prijs;
      blokBekend++;
    }
  }
  const gemPrijs = blokBekend > 0 ? blokSom / blokBekend : (bekendeUren > 0 ? som / bekendeUren : null);
  if (gemPrijs === null) return null;
  return { energie, gemPrijs, kosten: energie * gemPrijs };
}

function formatEurBedrag(waarde) {
  return `\u20ac${(Math.round(waarde * 100) / 100).toFixed(2).replace(".", ",")}`;
}

function slimKlaarOm(naam, data) {
  const soc = data.soc;
  const limiet = data.chargeLimit ?? slimCentraal.laatsteLimiet?.[naam];
  const vermogen = data.powerKw > 0 ? data.powerKw : slimCentraal.powerKw?.[naam];
  if (soc === null || soc === undefined || !Number.isFinite(limiet) || soc >= limiet) return null;
  const restKwh = ((limiet - soc) / 100) * (slimCentraal.capKwh?.[naam] ?? 0);
  if (!(restKwh > 0) || !(vermogen > 0)) return null;
  return formatClock(Date.now() + (restKwh / vermogen) * 3600000);
}

// Verwacht SOC op de eindtijd als de auto nu in een slim blok laadt en het doel
// SOC vóór die eindtijd niet haalbaar is. null = geen conflict (of laadtijd voorrang).
function verwachtSocBijEindtijd(naam, data) {
  const eindTijd = slimCentraal.eindtijd?.[naam] || "";
  const nu = Date.now();
  const eindMs = volgendeEindtijdMs(eindTijd, nu);
  if (!eindMs) return null;
  const nodig = benodigdeUur(naam);
  if (nodig === null) return null;
  const reeks = prijsReeks().filter((p) => p.start + HOUR_MS > nu);
  const windowUur = reeks.filter((p) => p.start + HOUR_MS <= eindMs).length;
  if (windowUur >= nodig) return null; // doel SOC is vóór de eindtijd haalbaar
  const power = data && data.charging === true && Number(data.powerKw) > 0 ? Number(data.powerKw) : slimCentraal.powerKw?.[naam];
  const socNow = data && data.soc !== null && data.soc !== undefined ? data.soc : (slimCentraal.laatsteSoc?.[naam] ?? null);
  const cap = slimCentraal.capKwh?.[naam];
  if (socNow === null || !cap || !(power > 0)) return null;
  return Math.max(0, Math.min(100, Math.round(socNow + (windowUur * power / cap) * 100)));
}

// tekstje voor na een beeindigde slim-laden cyclus (laatste 24 uur)
function slimStopTekst(naam) {
  const stop = slimCentraal.laatsteSlimStop?.[naam];
  const soc = slimCentraal.laatsteSlimStopSoc?.[naam];
  if (!stop || soc === null || soc === undefined) return null;
  const ms = Date.parse(stop);
  if (!Number.isFinite(ms) || Date.now() - ms > 24 * 3600 * 1000) return null;
  return `Slim laden eindigde om ${formatClock(ms)} uur — SOC ${Math.round(soc)}%`;
}

function volgendBlokStart(naam) {
  const info = laadBlokken[naam];
  // startuur uit de blokjes die NU in de grafiek staan (server of lokale schatting)
  if (!info || !Array.isArray(info.uren) || info.uren.length === 0) return null;
  const nu = Date.now();
  let volgende = null;
  for (const start of info.uren) {
    if (start + HOUR_MS > nu && (volgende === null || start < volgende)) volgende = start;
  }
  return volgende;
}

function zetSlimMelding(msgEl, tekst, klasse) {
  msgEl.textContent = tekst ?? "";
  msgEl.className = tekst ? klasse : "slim-msg";
  msgEl.hidden = !tekst;
}

// -- Laadmonitor: vaker verversen na laadstart (vermogen loopt op) en na slim-inschakelen tijdens laden (stop netjes oppikken) --
const LAAD_MONITOR_DUUR = 3 * 60000;
const LAAD_MONITOR_INTERVAL = 60000; // voor beide auto's gelijk (C10: 4 dispatches in het venster)
const laadMonitor = {
  leap: { tot: 0, volgende: 0, timer: null },
  tesla: { tot: 0, volgende: 0, timer: null },
};
let leapMonitorWasLaden = false;
let teslaMonitorWasLaden = false;

function stopLaadMonitor(naam) {
  const m = laadMonitor[naam];
  if (m.timer) {
    clearInterval(m.timer);
    m.timer = null;
  }
  m.tot = 0;
  m.volgende = 0;
}

function startLaadMonitor(naam) {
  const m = laadMonitor[naam];
  if (m.tot && Date.now() < m.tot) return;
  m.tot = Date.now() + LAAD_MONITOR_DUUR;
  m.volgende = 0;
  if (!m.timer) {
    m.timer = setInterval(() => tickLaadMonitor(naam), 5000);
  }
}

function tickLaadMonitor(naam) {
  const m = laadMonitor[naam];
  if (Date.now() >= m.tot) {
    stopLaadMonitor(naam);
    return;
  }
  if (document.hidden || Date.now() < m.volgende) return;
  m.volgende = Date.now() + LAAD_MONITOR_INTERVAL;
  // achtergrond-monitor tijdens laden: stil verversen (blink=false), anders
  // knippert het bolletje de hele laadsessie lang
  if (naam === "leap") forceLeapPoll(true, false, "laadmonitor (tijdens laden)");
  else forceTeslaPoll(true, false, "laadmonitor (tijdens laden)");
}

function beheerLaadMonitor(naam, data) {
  const laden = data.charging === true;
  const wasLaden = naam === "leap" ? leapMonitorWasLaden : teslaMonitorWasLaden;
  if (laden && !wasLaden) {
    startLaadMonitor(naam);
  } else if (!laden && laadMonitor[naam].tot) {
    stopLaadMonitor(naam);
  }
  if (naam === "leap") leapMonitorWasLaden = laden;
  else teslaMonitorWasLaden = laden;
}

let slimCentraalDispatchTimer = null;
const slimBevestigTimers = { leap: null, tesla: null };

function planSlimCentraal() {
  if (slimCentraalDispatchTimer) clearTimeout(slimCentraalDispatchTimer);
  slimCentraalDispatchTimer = setTimeout(() => {
    slimCentraalDispatchTimer = null;
    schrijfSlimCentraal();
  }, 2000);
}

async function controleerSlimBevestiging(naam, input, key, verwacht) {
  let data = null;
  try {
    data = await haalStatusBestand("slim-state.json");
  } catch {}
  if (!data) return;
  const serverFlip = Date.parse(data.updatedAt || "");
  const serverWaarde = data.slim?.[naam];
  if (
    typeof serverWaarde === "boolean"
    && Number.isFinite(serverFlip)
    && blokFlipTijd[naam]
    && serverFlip >= blokFlipTijd[naam]
    && serverWaarde === verwacht
  ) {
    return;
  }
  const terug = typeof serverWaarde === "boolean" ? serverWaarde : !verwacht;
  input.checked = terug;
  try {
    localStorage.setItem(key, terug ? "1" : "0");
  } catch {}
  slimCentraal.slim[naam] = terug;
  render();
  if (lastLeapData) renderLeapStatus(lastLeapData);
  if (lastTeslaData) renderTeslaStatus(lastTeslaData);
  zetSlimMelding(
    naam === "leap" ? el.leapSlimMsg : el.teslaSlimMsg,
    "Slim laden-instelling niet doorgevoerd (server bevestigde niet); stand teruggezet. Probeer het opnieuw.",
    "slim-msg waarschuwing"
  );
}

function bindSlimToggle(input, key, naam) {
  input.checked = readBool(key);
  slimCentraal.slim[naam] = input.checked;
  input.addEventListener("change", () => {
    const gewensd = input.checked;
    try {
      localStorage.setItem(key, gewensd ? "1" : "0");
    } catch {}
    slimCentraal.slim[naam] = gewensd;
    blokFlipTijd[naam] = Date.now();
    planSlimCentraal();
    if (slimBevestigTimers[naam]) clearTimeout(slimBevestigTimers[naam]);
    slimBevestigTimers[naam] = setTimeout(() => controleerSlimBevestiging(naam, input, key, gewensd), 120000);
    render();
    if (lastLeapData) renderLeapStatus(lastLeapData);
    if (lastTeslaData) renderTeslaStatus(lastTeslaData);
    if (gewensd) {
      if (naam === "tesla") {
        if (teslaCharging) startLaadMonitor("tesla");
      } else {
        if (leapCharging) startLaadMonitor("leap");
      }
    } else {
      // Slim laden UIT: een eventuele limiet-stop (cap-limit) moet direct ongedaan —
      // zet het doel-SOC (bolletje) meteen weer op de auto.
      const data = naam === "leap" ? lastLeapData : lastTeslaData;
      if (data && data.limietVerlaagd === true) {
        const doel = (doelVerwacht[naam] && Number(doelVerwacht[naam].waarde)) || data.chargeLimit;
        if (doel !== null && doel !== undefined) {
          const herstel = dispatchDoelCommando(naam, doel);
          if (naam === "leap") {
            herstel.then((response) => {
              if (response?.ok) forceLeapPoll(false, true, "slim-uit: doel hersteld");
              else el.leapText.textContent = `Commando mislukt: GitHub antwoordde ${response ? response.status : "een fout"}.`;
            }).catch((error) => {
              stopLeapWatch();
              el.leapText.textContent = `Commando mislukt: ${error.message}`;
            });
          } else {
            herstel.then((response) => {
              if (response?.ok) forceTeslaPoll(false, true, "slim-uit: doel hersteld");
              else el.teslaText.textContent = `Commando mislukt: GitHub antwoordde ${response ? response.status : "een fout"}.`;
            }).catch((error) => {
              stopTeslaWatch();
              el.teslaText.textContent = `Commando mislukt: ${error.message}`;
            });
          }
        }
      }
    }
  });
}

bindSlimToggle(el.leapSlim, LEAP_SLIM_KEY, "leap");
bindSlimToggle(el.teslaSlim, TESLA_SLIM_KEY, "tesla");

// toggle in de accu-tegel: SOC-historie in grafiek + ophalen bij handmatige refresh
try {
  state.accuHistorieAan = localStorage.getItem(ACCU_HISTORIE_KEY) !== "0";
} catch {}
el.accuHistorie.checked = state.accuHistorieAan;
// toggles in de PV-tegel: gemeten/opgewekt-lijn (groen) en prognoselijn (geel)
try { state.pvHistoryAan = localStorage.getItem(PV_HISTORY_KEY) !== "0"; } catch {}
try { state.pvForecastAan = localStorage.getItem(PV_FORECAST_KEY) !== "0"; } catch {}
el.pvHistoryToggle.checked = state.pvHistoryAan;
el.pvForecastToggle.checked = state.pvForecastAan;
el.pvHistoryToggle.addEventListener("change", () => {
  state.pvHistoryAan = el.pvHistoryToggle.checked;
  try { localStorage.setItem(PV_HISTORY_KEY, state.pvHistoryAan ? "1" : "0"); } catch {}
  render();
});
el.pvForecastToggle.addEventListener("change", () => {
  state.pvForecastAan = el.pvForecastToggle.checked;
  try { localStorage.setItem(PV_FORECAST_KEY, state.pvForecastAan ? "1" : "0"); } catch {}
  render();
});

el.accuHistorie.addEventListener("change", () => {
  state.accuHistorieAan = el.accuHistorie.checked;
  try { localStorage.setItem(ACCU_HISTORIE_KEY, state.accuHistorieAan ? "1" : "0"); } catch {}
  if (state.accuHistorieAan) {
    // direct uit het bestaande accu-history.json tonen én de server direct
    // verse historie laten ophalen (history=true), i.p.v. wachten op de lus
    loadAccuHistory();
    forceAccuPoll(false, "SOC-historie toggle aan");
  }
  render(); // lijn weg/erbij in de grafiek
});

function initDoel(nuEl, inputEl, key) {
  try {
    const waarde = localStorage.getItem(key);
    if (waarde) {
      inputEl.value = waarde;
      inputEl.placeholder = waarde;
    }
  } catch {}
}

initDoel(el.leapDoelNu, el.leapDoelInput, LEAP_DOEL_KEY);
initDoel(el.teslaDoelNu, el.teslaDoelInput, TESLA_DOEL_KEY);
herstelDoelVerwacht();
werkDoelKnopBij("leap", el.leapDoelInput, el.leapDoelOpslaan, LEAP_DOEL_KEY);
werkDoelKnopBij("tesla", el.teslaDoelInput, el.teslaDoelOpslaan, TESLA_DOEL_KEY);

function leesMinSoc(naam) {
  const ondergrens = naam === "leap" ? 50 : 5;
  try {
    const waarde = Number(localStorage.getItem(MIN_SOC_KEYS[naam]));
    if (Number.isFinite(waarde) && waarde >= ondergrens && waarde <= 100) return Math.round(waarde);
  } catch {}
  return MIN_SOC_DEFAULTS[naam];
}

function werkMinSocKnopBij(naam) {
  const input = naam === "leap" ? el.minSocLeapInput : el.minSocTeslaInput;
  const knop = naam === "leap" ? el.minSocLeapOpslaan : el.minSocTeslaOpslaan;
  const invoer = Number(input.value);
  const sync = input.value !== "" && Number.isFinite(invoer)
    && Math.round(invoer) === slimCentraal.minSoc[naam];
  if (!minSocSaveSvg.has(knop)) {
    minSocSaveSvg.set(knop, knop.innerHTML);
  }
  knop.innerHTML = sync ? DOEL_CHECK_SVG : minSocSaveSvg.get(knop);
  knop.classList.toggle("doel-opgeslagen", sync);
}

const minSocSaveSvg = new WeakMap();

slimCentraal.minSoc.leap = leesMinSoc("leap");
slimCentraal.minSoc.tesla = leesMinSoc("tesla");
el.minSocLeapInput.value = String(slimCentraal.minSoc.leap);
el.minSocTeslaInput.value = String(slimCentraal.minSoc.tesla);
el.minSocLeapInput.addEventListener("input", () => werkMinSocKnopBij("leap"));
el.minSocTeslaInput.addEventListener("input", () => werkMinSocKnopBij("tesla"));

function minSocOndergrens(naam) { return naam === "leap" ? 50 : 5; } // C10 kan niet stoppen onder 50%

function bindMinSocPijlen(wrapper, input, naam) {
  const stap = (delta) => {
    const huidig = Number(input.value) || leesMinSoc(naam);
    input.value = String(Math.min(100, Math.max(minSocOndergrens(naam), huidig + delta)));
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };
  wrapper.querySelector(".omhoog").addEventListener("click", () => stap(1));
  wrapper.querySelector(".omlaag").addEventListener("click", () => stap(-1));
}

bindMinSocPijlen(el.minSocLeapInput.closest(".doel-invoer"), el.minSocLeapInput, "leap");
bindMinSocPijlen(el.minSocTeslaInput.closest(".doel-invoer"), el.minSocTeslaInput, "tesla");

// default-knop: vult de standaardwaarde in (C10 50%, Max 20%); opslaan-knop blijft nodig om te bewaren
function bindMinSocDefault(knop, input, naam) {
  knop.addEventListener("click", () => {
    input.value = String(MIN_SOC_DEFAULTS[naam]);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
bindMinSocDefault(el.minSocLeapDefault, el.minSocLeapInput, "leap");
bindMinSocDefault(el.minSocTeslaDefault, el.minSocTeslaInput, "tesla");

async function minSocOpslaan(naam) {
  const input = naam === "leap" ? el.minSocLeapInput : el.minSocTeslaInput;
  const knop = naam === "leap" ? el.minSocLeapOpslaan : el.minSocTeslaOpslaan;
  const ondergrens = minSocOndergrens(naam);
  const waarde = Number(input.value);
  if (!input.value || !Number.isFinite(waarde) || waarde < ondergrens || waarde > 100) {
    input.value = String(slimCentraal.minSoc[naam]);
    return;
  }
  if (!readLeapPat()) {
    el.leapToken.hidden = false;
    el.leapPat.focus();
    return;
  }
  const nieuw = Math.round(waarde);
  knop.disabled = true;
  try {
    slimCentraal.minSoc[naam] = nieuw;
    try {
      localStorage.setItem(MIN_SOC_KEYS[naam], String(nieuw));
    } catch {}
    const response = await schrijfSlimCentraal();
    if (!response || !response.ok) {
      console.warn(`Minimale lading (${naam}) versturen mislukt: ${response ? response.status : "fout"}`);
    }
    werkMinSocKnopBij(naam);
    if (lastLeapData) renderLeapStatus(lastLeapData);
    if (lastTeslaData) renderTeslaStatus(lastTeslaData);
  } finally {
    knop.disabled = false;
  }
}

el.minSocLeapOpslaan.addEventListener("click", () => minSocOpslaan("leap"));
el.minSocTeslaOpslaan.addEventListener("click", () => minSocOpslaan("tesla"));
werkMinSocKnopBij("leap");
werkMinSocKnopBij("tesla");

// Tijdveld: NIET meteen opslaan bij invoeren, maar als 'pending' markeren
// (save-icoon wordt zichtbaar); pas echt opslaan bij de opslaan-knop.
function bindDoelTijd(input, naam, key, knopEl, doelInputEl, doelKey) {
  let waarde = "";
  try {
    waarde = localStorage.getItem(key) || "";
  } catch {}
  slimCentraal.eindtijd[naam] = waarde;
  input.value = waarde;
  const markeer = () => {
    const nieuw = /^([01]\d|2[0-3]):[0-5]\d$/.test(input.value) ? input.value : "";
    doelTijdPending[naam] = nieuw !== slimCentraal.eindtijd[naam] ? nieuw : null;
    werkDoelKnopBij(naam, doelInputEl, knopEl, doelKey);
  };
  input.addEventListener("input", markeer);
  input.addEventListener("change", markeer);
}

bindDoelTijd(el.leapDoelTijd, "leap", LEAP_TIJD_KEY, el.leapDoelOpslaan, el.leapDoelInput, LEAP_DOEL_KEY);
bindDoelTijd(el.teslaDoelTijd, "tesla", TESLA_TIJD_KEY, el.teslaDoelOpslaan, el.teslaDoelInput, TESLA_DOEL_KEY);

function bindDoelPijlen(wrapper, input) {
  const stap = (delta) => {
    const huidig = Number(input.value) || 50;
    input.value = String(Math.min(100, Math.max(50, huidig + delta)));
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };
  wrapper.querySelector(".omhoog").addEventListener("click", () => stap(1));
  wrapper.querySelector(".omlaag").addEventListener("click", () => stap(-1));
}

bindDoelPijlen(el.leapDoelInput.closest(".doel-invoer"), el.leapDoelInput);
bindDoelPijlen(el.teslaDoelInput.closest(".doel-invoer"), el.teslaDoelInput);

// Gelijk aan de slim-cron (15 min): bij een aanstaande toggle ververst die toch
// elke 15 min, dus een extra dispatch bij openen is dan overbodig.
function statusTeOud(updatedAt, maxAge) {
  // Geen statusbestand = ook te oud (eerste keer openen).
  if (!updatedAt) return true;
  return Date.now() - new Date(updatedAt).getTime() >= maxAge;
}

const minLadenGedaan = { leap: false, tesla: false };

function minLadenBijOpen(naam) {
  if (minLadenGedaan[naam] || !syncKlaar) return;
  const data = naam === "leap" ? lastLeapData : lastTeslaData;
  if (!data) return;
  minLadenGedaan[naam] = true;
  const soc = data.soc;
  if (
    slimCentraal.slim[naam]
    && soc !== null && soc !== undefined
    && data.thuis === true
    && data.plugged === true
    && data.charging !== true
    && data.asleep !== true
    && soc < slimCentraal.minSoc[naam]
  ) {
    if (naam === "leap") leapCommand("charging-start");
    else teslaCommand("charging-start");
  }
}

// Bij starten/refresh: JSON lezen én alleen de STALE statussen verversen.
// SolarEdge zit expres NIET in deze automatische verversing (alleen handmatig
// via het bolletje) om SolarEdge API-credits te sparen.
// Routine-refreshes (start + 15-min lus) knipperen niet: blink=false.
function verversAlleStatussen(blink = false, handmatig = false) {
  if (!readLeapPat()) return;
  // Automatische lus (handmatig=false): dispatch ALLEEN als slimladen UIT staat —
  // bij slimladen AAN pollt de slim-laden cron (elke 15 min) de auto al.
  // Handmatig (app-start/refresh, handmatig=true): alleen dispatchen als de laatst
  // gelezen status stale is (of onbekend); verse statussen hoeven niet opnieuw.
  // Tikken op een bolletje gaat via forceXPoll rechtsreeks en dispatcht sowieso altijd.
  const leapStale = statusTeOud(lastLeapUpdatedAt, STATUS_STALE_MS);
  const teslaStale = statusTeOud(lastTeslaUpdatedAt, STATUS_STALE_MS);
  const accuStale = statusTeOud(lastAccuUpdatedAt, STATUS_STALE_MS);
  const leapDispatch = handmatig ? leapStale : !slimCentraal.slim?.leap;
  const teslaDispatch = handmatig ? teslaStale : !slimCentraal.slim?.tesla;
  if (leapDispatch) forceLeapPoll(true, blink, handmatig ? "app-start/refresh" : "automatische verversing (15-min lus)");
  if (teslaDispatch) forceTeslaPoll(true, blink, handmatig ? "app-start/refresh" : "automatische verversing (15-min lus)");
  // accu: geen eigen cron meer — de slim-laden cron fetch+publisht de accu-status als slim aan staat.
  // Automatische lus: accu alleen dispatchen als slim laden HELEMAAL uit staat (anders doet de slim-cron het).
  // Handmatig (app-start/refresh): alleen als de accu-status stale is.
  const slimHelemaalUit = !slimCentraal.slim?.leap && !slimCentraal.slim?.tesla;
  if ((handmatig && accuStale) || (!handmatig && slimHelemaalUit)) forceAccuPoll(blink);
}
load();
const accuStatusLoaded = loadAccuStatus();
loadSolaredgeStatus();
// Terwijl de app open is: elke 10 minuten alle statussen verversen (workflow-run
// starten; de watch-lus leest daarna de JSON) én de JSONs direct lezen.
// SolarEdge expres niet in deze lus: die tegel ververst alleen bij starten
// (init hieronder) of na een handmatige tik op het bolletje.
setInterval(() => {
  syncSlimCentraal();
  verversAlleStatussen();
  loadLeapStatus();
  loadTeslaStatus();
  loadAccuStatus();
}, 15 * 60 * 1000);
// 60s change-detector: pikt extern gepubliceerde JSONs op (slim-cron, command-workflows,
// handmatige runs) zonder te wachten op de 15-min lus. De JSONs zijn klein; de load-functies
// renderen alleen met verse data.
setInterval(() => {
  loadLeapStatus();
  loadTeslaStatus();
  loadAccuStatus();
  loadSolaredgeStatus();
  loadSolarForecast();
  loadSolaredgeHistory();
  syncSlimCentraal();
}, 60000);
// stale-icoontjes worden gezet in de render-functies (elke 10-minuten read hierboven);
// de accuwaarschuwing/prognose landen in loadAccuStatus() en de auto-renders.
syncSlimCentraal()
  .then(() => Promise.all([loadLeapStatus(), loadTeslaStatus(), loadSolaredgeStatus(), loadSolarForecast(), loadSolaredgeHistory(), accuStatusLoaded]))
  .then(() => verversAlleStatussen(true, true)); // app-start/refresh: alleen stale statussen dispatchen + knipperen

let installPrompt = null;

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  el.installKnop.hidden = false;
});

el.appRefresh.addEventListener("click", () => location.reload());

el.settingsKnop.addEventListener("click", () => el.instellingenDialog.showModal());
el.instellingenSluit.addEventListener("click", () => el.instellingenDialog.close());
el.instellingenKlaar.addEventListener("click", () => el.instellingenDialog.close());
// Klik op de backdrop (buiten het dialoog) sluit het ook; Escape doet dat native al.
el.instellingenDialog.addEventListener("click", (event) => {
  const rect = el.instellingenDialog.getBoundingClientRect();
  const buiten = event.clientX < rect.left || event.clientX > rect.right
    || event.clientY < rect.top || event.clientY > rect.bottom;
  if (buiten) el.instellingenDialog.close();
});

el.installKnop.addEventListener("click", async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  await installPrompt.userChoice;
  installPrompt = null;
  el.installKnop.hidden = true;
});

window.addEventListener("appinstalled", () => {
  el.installKnop.hidden = true;
  el.installHint.hidden = true;
});

const standalone = window.matchMedia("(display-mode: standalone)").matches
  || window.navigator.standalone === true;
const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
if (!standalone && isIOS) {
  el.installHint.hidden = false;
}

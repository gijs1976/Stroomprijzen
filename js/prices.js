export const TZ = "Europe/Amsterdam";

// Formatters per tijdzone cachen: de tz-parameter van localDateKey, hourLabel
// en zonedTimeToUtcMs werd voorheen genegeerd (alles was hardcoded op TZ).
const FORMAT_CACHE = new Map();

function cachedFormatter(key, locale, options) {
  if (!FORMAT_CACHE.has(key)) {
    FORMAT_CACHE.set(key, new Intl.DateTimeFormat(locale, options));
  }
  return FORMAT_CACHE.get(key);
}

export function localDateKey(utcMs, tz = TZ) {
  return cachedFormatter(`date|${tz}`, "en-CA", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(utcMs));
}

export function hourLabel(utcMs, tz = TZ) {
  return cachedFormatter(`hour|${tz}`, "nl-NL", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(utcMs));
}

function offsetMinutes(utcMs, tz) {
  const parts = {};
  const format = cachedFormatter(`offset|${tz}`, "en-US", {
    timeZone: tz,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  for (const part of format.formatToParts(new Date(utcMs))) {
    parts[part.type] = part.value;
  }
  const asUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour),
    Number(parts.minute),
    Number(parts.second),
  );
  return (asUtc - utcMs) / 60000;
}

export function zonedTimeToUtcMs(wall, tz = TZ) {
  const guess = Date.parse(`${wall}Z`);
  const first = offsetMinutes(guess, tz);
  let result = guess - first * 60000;
  const second = offsetMinutes(result, tz);
  if (second !== first) {
    result = guess - second * 60000;
  }
  return result;
}

export function niceScale(maxValue) {
  const steps = [0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2];
  for (const step of steps) {
    const divisions = Math.ceil(maxValue / step - 1e-9);
    if (divisions >= 2 && divisions <= 5) {
      return { yMax: Number((divisions * step).toFixed(2)), step };
    }
  }
  const step = 2;
  const divisions = Math.max(Math.ceil(maxValue / step), 1);
  return { yMax: divisions * step, step };
}

export function addDays(dateKey, days) {
  const [year, month, day] = dateKey.split("-").map(Number);
  const shifted = new Date(Date.UTC(year, month - 1, day + days));
  return shifted.toISOString().slice(0, 10);
}

export function groupByDay(entries, tz = TZ) {
  const days = new Map();
  for (const entry of entries) {
    const start = Date.parse(entry.readingDate);
    if (Number.isNaN(start) || typeof entry.price !== "number") continue;
    const key = localDateKey(start, tz);
    if (!days.has(key)) days.set(key, []);
    days.get(key).push({ start, price: entry.price });
  }
  for (const list of days.values()) {
    list.sort((a, b) => a.start - b.start);
  }
  return days;
}

export const BTW_FACTOR = 1.21;

export function mapPubliekePrijzen(data) {
  const items = Array.isArray(data?.base) ? data.base : [];
  return items
    .filter((item) => typeof item?.start === "string" && item?.price?.value != null)
    .map((item) => ({
      readingDate: item.start,
      price: Number(item.price.value) * BTW_FACTOR,
    }))
    .filter((entry) => Number.isFinite(entry.price));
}

export function cheapestBlock(prices, blockHours = 4) {
  if (prices.length < blockHours) return null;
  let best = null;
  let sum = 0;
  for (let i = 0; i < prices.length; i++) {
    sum += prices[i].price;
    if (i >= blockHours) {
      sum -= prices[i - blockHours].price;
    }
    if (i >= blockHours - 1) {
      const avg = sum / blockHours;
      if (best === null || avg < best.avg) {
        best = {
          startIndex: i - blockHours + 1,
          endIndex: i,
          avg,
          start: prices[i - blockHours + 1].start,
        };
      }
    }
  }
  return best;
}

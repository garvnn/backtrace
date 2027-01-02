// One way to write each kind of number, used everywhere.

const MINUS = '−';
const signed = (text, value) => (value > 0 ? '+' : value < 0 ? MINUS : '') + text;
const missing = (v) => v === null || v === undefined || Number.isNaN(v);

export const DASH = '–';

/** 1.645 -> "+1.65%" */
export function percent(v, digits = 2) {
  if (missing(v)) return DASH;
  const text = Math.abs(v).toFixed(digits);
  return signed(text, Number(text) === 0 ? 0 : v) + '%';
}

/** A size, not a change: 4.424 -> "4.42%" */
export const plainPercent = (v, digits = 2) => (missing(v) ? DASH : `${v.toFixed(digits)}%`);

/** -213.2 -> "−213 bp" */
export function bp(v, { unit = true, digits = 0 } = {}) {
  if (missing(v)) return DASH;
  const text = Math.abs(v).toFixed(digits);
  return signed(text, Number(text) === 0 ? 0 : v) + (unit ? ' bp' : '');
}

/** "−862 to +431 bp" */
export const bpRange = ([low, high]) => `${bp(low, { unit: false })} to ${bp(high)}`;

export function dollars(v, digits = 2) {
  if (missing(v)) return DASH;
  const text = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return (Number(Math.abs(v).toFixed(digits)) !== 0 && v < 0 ? MINUS : '') + '$' + text;
}

/** A change in dollars: "+$125.10" */
export const dollarChange = (v, digits = 2) => (v > 0 ? '+' : '') + dollars(v, digits);

export const count = (v) => (missing(v) ? DASH : v.toLocaleString('en-US', { maximumFractionDigits: 4 }));

/** "2026-12-31" -> "Dec 31, 2026". A date has no time zone, so none is applied. */
/** "Jun 11 and Jul 7" */
export function days(list) {
  const each = list.map((d) => day(d, { year: false }));
  return each.length > 1 ? `${each.slice(0, -1).join(', ')} and ${each.at(-1)}` : each.join('');
}

export function day(iso, { year = true } = {}) {
  if (!iso) return DASH;
  return new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString('en-US', {
    timeZone: 'UTC', month: 'short', day: 'numeric', ...(year && { year: 'numeric' }) });
}

/** A moment, on New York's clock, which is the market's: "Dec 31, 2026, 4:30 PM ET" */
export function moment(stamp, { year = true } = {}) {
  if (!stamp) return DASH;
  const utc = /(Z|[+-]\d\d:?\d\d)$/.test(stamp) ? stamp : `${stamp}Z`;  // stored times are UTC
  return new Date(utc).toLocaleString('en-US', {
    timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    ...(year && { year: 'numeric' }) }) + ' ET';
}

/** "already_in_position" -> "already in position" */
export const words = (code) => String(code ?? '').replaceAll('_', ' ').toLowerCase();

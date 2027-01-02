// Plain arithmetic for axes. No drawing here.

/** About `n` round values covering [low, high]. */
export function ticks(low, high, n = 5) {
  if (low === high) { low -= 1; high += 1; }
  const rough = (high - low) / n;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * size).find((s) => s >= rough);
  const first = Math.floor(low / step), last = Math.ceil(high / step);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}

export const scale = (from, to, a, b) => (v) => a + ((v - from) / (to - from || 1)) * (b - a);

/** The first session of each month, thinned to fit. */
export function monthStarts(dates, most = 8) {
  const starts = dates.map((d, i) => i).filter((i) => i > 0 && dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7));
  const keep = Math.ceil(starts.length / most);
  return starts.filter((_, i) => i % keep === 0);
}

/** Move labels apart, keeping their order, so none is closer than `gap`. */
export function spread(positions, gap, low, high) {
  const order = positions.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  order.forEach((p, k) => { if (k) p.y = Math.max(p.y, order[k - 1].y + gap); });
  const over = order.length ? order[order.length - 1].y - high : 0;
  if (over > 0) order.reduceRight((limit, p) => { p.y = Math.min(p.y, limit); return p.y - gap; }, high);
  const out = [];
  order.forEach((p) => { out[p.i] = Math.max(low, p.y); });
  return out;
}

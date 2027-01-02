import { expect, test } from 'vitest';
import { bins } from '../src/charts/Histogram.jsx';
import { monthStarts, spread, ticks } from '../src/charts/scale.js';
import { bp, bpRange, day, days, dollarChange, dollars, moment, percent } from '../src/format.js';

test('numbers are written one way', () => {
  expect(percent(1.645)).toBe('+1.65%');
  expect(percent(-0.486)).toBe('−0.49%');
  expect(percent(-0.001)).toBe('0.00%');
  expect(bp(-213.2)).toBe('−213 bp');
  expect(bp(0.3)).toBe('0 bp');
  expect(bpRange([-862.3, 431.2])).toBe('−862 to +431 bp');
  expect(dollars(-2209.9, 0)).toBe('−$2,210');
  expect(dollars(-0.0)).toBe('$0.00');
  expect(dollarChange(125.1)).toBe('+$125.10');
});

test('several dates read as a sentence', () => {
  expect(days(['2026-06-11', '2026-07-07'])).toBe('Jun 11 and Jul 7');
  expect(days(['2026-07-07'])).toBe('Jul 7');
});

test('a missing number is a dash, never a zero', () => {
  for (const write of [percent, bp, dollars]) for (const v of [null, undefined, NaN]) expect(write(v)).toBe('–');
});

test('dates do not move with the reader, and times are New York\'s', () => {
  expect(day('2026-12-31')).toBe('Dec 31, 2026');
  expect(moment('2026-12-31T21:30:05.519378')).toBe('Dec 31, 2026, 4:30 PM ET');  // stored without a zone: UTC
  expect(moment('2026-07-07T20:30:00Z')).toBe('Jul 7, 2026, 4:30 PM ET');
});

test('axis marks are round and cover the data', () => {
  expect(ticks(-5.5, 17)).toEqual([-10, -5, 0, 5, 10, 15, 20]);
  const marks = ticks(-250, 120);
  expect(marks[0]).toBeLessThanOrEqual(-250);
  expect(marks.at(-1)).toBeGreaterThanOrEqual(120);
});

test('every value lands in exactly one bin', () => {
  const values = [-85.3, -25, 0, 0.6, 24.9, 25, 276.2];
  const made = bins(values, 25);
  expect(made.reduce((n, b) => n + b.n, 0)).toBe(values.length);
  for (const b of made) expect(values.filter((v) => v >= b.from && v < b.to)).toHaveLength(b.n);
});

test('labels keep their order and their distance', () => {
  const placed = spread([100, 104, 20], 17, 10, 300);
  expect(placed[2]).toBe(20);
  expect(placed[1] - placed[0]).toBeGreaterThanOrEqual(17);
  expect(Math.max(...spread([298, 299], 17, 10, 300))).toBeLessThanOrEqual(300);
});

test('months are marked at their first session', () => {
  const dates = ['2026-03-30', '2026-03-31', '2026-04-01', '2026-04-02', '2026-05-01'];
  expect(monthStarts(dates)).toEqual([2, 4]);
});

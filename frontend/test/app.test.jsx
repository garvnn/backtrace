// The dashboard against the published study and example API answers.
import { readFileSync } from 'node:fs';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test, vi } from 'vitest';
import App from '../src/App.jsx';

const study = JSON.parse(readFileSync('../docs/divergence.json', 'utf8'));
const ORDER = {
  decided_at: '2026-11-30T21:30:04Z', ticker: 'TSLA', side: 'BUY', qty: 24, decision_price: 413.46, fill_price: 414.75,
  filled_at: '2026-12-01T14:36:10Z', status: 'filled', row_source: null, fill_source: 'broker_sync', price_source: null, completed_later: false, note: null,
};
const ANSWERS = {
  '/divergence': study,
  '/account': {
    value: 103148.33, cash: 46069.27, as_of: '2026-12-31T21:35:00Z', source: 'broker',
    positions: [{ ticker: 'AAPL', qty: 72, market_value: 18864, price: 262, entry_price: 264, unrealized: -144 }],
    holds: [{ ticker: 'META', reason: 'by decision' }],
  },
  '/health': { status: 'ok', checks: [{ name: 'scheduler', status: 'ok', detail: 'Last heard from 2 min ago.' }] },
  '/reconciliation': {
    days: 204, days_matched: 203, mismatched_dates: ['2026-07-07'], cash_recorded: 46069.27, cash_difference: -0.0,
    orders: 78, orders_found: 78, orders_matching: 78, executions: 215, checked_at: '2026-12-31T21:30:11Z',
    untracked: [{ order_id: 'a', explanation: 'Duplicate' }, { order_id: 'b', explanation: null }],
  },
  '/orders': { total: 3, orders: [
    ORDER,
    { ...ORDER, decided_at: '2026-04-27T20:30:00Z', ticker: 'UNH', row_source: 'restored' },
    { ...ORDER, decided_at: '2026-08-04T20:00:00Z', ticker: 'AAPL', row_source: 'broker_only', decision_price: null, note: 'Placed by the test suite' },
  ] },
  '/runs': { runs: [{ session: '2026-12-30', status: 'completed_with_problems', problems: ['XOM not traded: no price bars for XOM'] }] },
  '/execution-logs': { execution_logs: [{ id: 1, timestamp: '2026-12-31T21:30:05.5', ticker: 'XOM', action: 'NO_TRADE', reason: 'already_in_position' }] },
};

function serve(changes = {}) {
  const answers = { ...ANSWERS, ...changes };
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    const answer = answers[new URL(url).pathname];
    if (answer instanceof Error) throw answer;
    const { status = 200, body = answer } = answer?.http ?? {};
    return { ok: status < 400, status, json: async () => body };
  }));
}

const open = (page = '') => { window.location.hash = `#/${page}`; render(<App />); };

describe('overview', () => {
  test('leads with the gap, both returns and the doubt about it', async () => {
    serve(); open();
    const hero = await screen.findByRole('region', { name: 'Main result' });
    expect(hero.textContent).toContain('−213 bp');
    expect(hero.textContent).toContain('returned −0.49%');
    expect(hero.textContent).toContain('returned +1.65%');
    expect(hero.textContent).toContain('−862 to +431 bp');
    expect(hero.textContent).toContain('too short to say');
  });

  test('the period changes every number', async () => {
    serve(); open();
    await userEvent.click(await screen.findByRole('radio', { name: 'Since September' }));
    const hero = screen.getByRole('region', { name: 'Main result' });
    expect(hero.textContent).toContain('−98 bp');
    expect(hero.textContent).not.toContain('−213 bp');
    expect(screen.getByText('−4.59%', { selector: '.stat-value' })).toBeTruthy();
  });

  test('names the sessions that have no live reading, only in the period they belong to', async () => {
    serve(); open();
    expect(await screen.findByText(/usable live reading: Jun 11 and Jul 7\./)).toBeTruthy();
    await userEvent.click(screen.getByRole('radio', { name: 'Since September' }));
    expect(screen.queryByText(/usable live reading/)).toBeNull();
  });

  test('a period whose interval leaves out zero is described as such', async () => {
    const changed = structuredClone(study);
    changed.windows[0].gap.ci95_bp = [-400, -50];
    serve({ '/divergence': changed }); open();
    expect((await screen.findByRole('region', { name: 'Main result' })).textContent).toContain('It leaves out zero');
  });

  test('the chart can be read from the keyboard', async () => {
    serve(); open();
    const chart = await screen.findByRole('img', { name: /^Return since the start/ });
    fireEvent.keyDown(chart, { key: 'Home' });
    expect(document.querySelector('.tooltip').textContent).toContain('Mar 17, 2026');
    fireEvent.keyDown(chart, { key: 'End' });
    expect(document.querySelector('.tooltip').textContent).toContain('−0.49%');
  });
});

describe('divergence', () => {
  test('shows every cause, and they add up to the gap', async () => {
    serve(); open('divergence');
    const table = await screen.findByRole('table', { name: /What the gap is made of/ });
    const rows = within(table).getAllByRole('row').slice(1);
    const effect = (row) => Number(row.querySelector('.number').textContent.replace('−', '-').replace(' bp', ''));
    expect(rows).toHaveLength(study.windows[0].parts.length + 1);
    const total = effect(rows.pop());
    expect(Math.abs(rows.reduce((sum, r) => sum + effect(r), 0) - total)).toBeLessThanOrEqual(3);  // rounding
    for (const name of Object.values(study.labels)) expect(table.textContent).toContain(name);
  });

  test('says what was observed, reconstructed and simulated', async () => {
    serve(); open('divergence');
    for (const kind of ['Observed', 'Reconstructed', 'Simulated']) expect(await screen.findByRole('heading', { name: kind })).toBeTruthy();
    expect(document.body.textContent).toContain('1,960 of 1,960 daily signals');
  });
});

describe('execution and data', () => {
  test('says where each order record came from, and can show one kind', async () => {
    serve(); open('operations');
    const table = await screen.findByRole('table', { name: 'Orders and fills' });
    expect(table.textContent).toContain('Placed by the test suite');
    expect(table.textContent).toContain('rebuilt from the broker');
    await userEvent.selectOptions(screen.getByRole('combobox'), 'Restored');
    expect(within(screen.getByRole('table', { name: 'Orders and fills' })).getAllByRole('row')).toHaveLength(2);
  });

  test('an ordinary fill is not described as a repair, and a repair is', async () => {
    serve({ '/orders': { total: 2, orders: [ORDER, { ...ORDER, ticker: 'NVDA', completed_later: true }] } }); open('operations');
    expect((await screen.findByRole('row', { name: /TSLA/ })).textContent).not.toContain('filled in later');
    expect(screen.getByRole('row', { name: /NVDA/ }).textContent).toContain('filled in later');
  });

  test('an incident has no effect only if it had none, not because the study did not load', async () => {
    serve({ '/divergence': new Error('down') }); open('operations');
    expect((await screen.findByText(/^June 11, 2026/)).textContent).toContain('no effect');
    expect(screen.getByText(/^July 7, 2026/).textContent).toBe('July 7, 2026');
  });

  test('problems are in words, not only in colour', async () => {
    serve({ '/health': { http: { status: 503, body: { status: 'failing', checks: [
      { name: 'scheduler', status: 'failing', detail: 'Last heard from 3 h ago.' }] } } } });
    open('operations');
    expect(await screen.findByText('Something is failing')).toBeTruthy();
    expect(screen.getByText('Last heard from 3 h ago.')).toBeTruthy();
    expect(await screen.findByText('Completed with problems')).toBeTruthy();
    expect(screen.getByText('XOM not traded: no price bars for XOM')).toBeTruthy();
    expect(screen.getByText('1 explained')).toBeTruthy();
  });
});

describe('when something is missing', () => {
  test('an unreachable API is said so, and never shown as zero', async () => {
    const down = new TypeError('Failed to fetch');
    serve(Object.fromEntries(Object.keys(ANSWERS).map((k) => [k, down])));
    open();
    expect((await screen.findAllByRole('alert'))[0].textContent).toContain('The API could not be reached.');
    expect(screen.getByText('Status unavailable')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\$0|0\.00%/);
  });

  test('one failed request does not take the others with it', async () => {
    serve({ '/reconciliation': { http: { status: 500, body: {} } } });
    open('operations');
    expect((await screen.findByRole('alert')).textContent).toContain('500');
    expect(await screen.findByRole('table', { name: 'Orders and fills' })).toBeTruthy();
  });

  test('a new deployment says what it is waiting for', async () => {
    serve({ '/reconciliation': null, '/runs': { runs: [] }, '/orders': { total: 0, orders: [] } });
    open('operations');
    expect(await screen.findByText('The first check runs after the next session.')).toBeTruthy();
    expect(screen.getByText('No orders yet.')).toBeTruthy();
  });
});

test('it only ever reads', async () => {
  serve(); open('operations');
  await screen.findByRole('table', { name: 'Orders and fills' });
  for (const [, options] of fetch.mock.calls) expect(options.method ?? 'GET').toBe('GET');
  expect(screen.queryByRole('button')).toBeNull();
});

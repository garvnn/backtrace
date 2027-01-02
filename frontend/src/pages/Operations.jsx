import { useState } from 'react';
import { useApi } from '../api.js';
import { Card, Stat } from '../components/Card.jsx';
import { Loaded, pick } from '../components/Loaded.jsx';
import { Status } from '../components/Status.jsx';
import { Table } from '../components/Table.jsx';
import { INCIDENTS } from '../content/incidents.js';
import { bp, count, day, dollars, moment, words } from '../format.js';

const CHECKS = { scheduler: 'Scheduler', broker: 'Broker connection', daily_run: 'Daily run', orders: 'Orders' };
const LEVELS = { ok: 'Working', warning: 'Needs attention', failing: 'Failing' };
const RUNS = {
  completed: ['ok', 'Completed'], market_closed: ['ok', 'Market closed'], running: ['ok', 'Running'],
  completed_with_problems: ['warning', 'Completed with problems'], failed: ['failing', 'Failed'], missed: ['failing', 'Missed'],
};

/** Where an order's record came from, in the words used on the page. */
export function provenance(o) {
  if (o.row_source === 'broker_only') return { group: 'Not recorded by the program', text: o.note };
  if (o.row_source === 'restored') return { group: 'Restored', text: 'Deleted record, rebuilt from the broker and the decision log' };
  if (o.row_source === 'recovered') return { group: 'Recovered', text: 'Recovered from the broker after an interruption' };
  if (o.fill_source === 'broker_sync' || o.price_source === 'decision_log') {
    return { group: 'Completed later', text: 'Recorded when placed; missing prices filled in later' };
  }
  return { group: 'Recorded when placed', text: 'Recorded when placed' };
}

function Health({ health, account }) {
  const holds = account.data?.holds ?? [];
  return (
    <Card title="Is it working?" wide note="Checked every minute while this page is open. A separate check emails the owner if something fails.">
      <Loaded request={health}>
        {(h) => (
          <ul className="checks">
            {h.checks.map((c) => (
              <li key={c.name}><Status value={c.status} label={LEVELS[c.status]} /><strong>{CHECKS[c.name] ?? words(c.name)}</strong><span>{c.detail}</span></li>
            ))}
          </ul>
        )}
      </Loaded>
      {holds.length > 0 && (
        <p className="note">Trading hold: no new purchases of {holds.map((h) => h.ticker).join(', ')}, by the owner&apos;s decision. Sales are still allowed.</p>
      )}
    </Card>
  );
}

function Reconciliation() {
  const request = useApi('/reconciliation', { live: true });
  return (
    <Card title="Do the records explain the account?" wide
      note="After every session, each fill, dividend and fee since the first day is replayed and compared with the account.">
      <Loaded request={request} empty="The first check runs after the next session.">
        {(r) => (
          <>
            <dl className="stats">
              <Stat label="Days the holdings match" value={`${count(r.days_matched)} of ${count(r.days)}`}
                detail={r.mismatched_dates.length ? `Not ${r.mismatched_dates.map((d) => day(d)).join(', ')}` : 'Every day'} />
              <Stat label="Cash difference" value={dollars(r.cash_difference)} detail={`On ${dollars(r.cash_recorded)}`} />
              <Stat label="Orders matching the broker" value={`${count(r.orders_matching)} of ${count(r.orders)}`}
                detail={`${count(r.executions)} separate executions`} />
              <Stat label="Orders the program missed" value={count(r.untracked.length)}
                detail={`${count(r.untracked.filter((u) => u.explanation).length)} explained`} />
            </dl>
            <p className="note">Last checked {moment(r.checked_at)}.</p>
          </>
        )}
      </Loaded>
    </Card>
  );
}

function Orders() {
  const request = useApi('/orders?limit=1000');
  const [only, setOnly] = useState('All orders');
  return (
    <Card title="Orders and fills" wide
      note="What the strategy decided beside what the broker did. Each row says whether it was recorded at the time or filled in later.">
      <Loaded request={pick(request, (d) => d.orders)} empty="No orders yet.">
        {(orders) => {
          const groups = orders.reduce((n, o) => { const g = provenance(o).group; return { ...n, [g]: (n[g] ?? 0) + 1 }; }, {});
          const shown = only === 'All orders' ? orders : orders.filter((o) => provenance(o).group === only);
          return (
            <>
              <label className="filter">Show{' '}
                <select value={only} onChange={(e) => setOnly(e.target.value)}>
                  <option value="All orders">All orders ({orders.length})</option>
                  {Object.entries(groups).map(([g, n]) => <option key={g} value={g}>{g} ({n})</option>)}
                </select>
              </label>
              <Table caption="Orders and fills" scroll rows={shown} rowKey={(o) => `${o.decided_at}${o.ticker}${o.filled_at}`} columns={[
                { title: 'Decided', cell: (o) => moment(o.decided_at) },
                { title: 'Order', cell: (o) => <><strong>{o.ticker}</strong> {words(o.side)} {count(o.qty)}</> },
                { title: 'Price when decided', number: true, secondary: true, cell: (o) => dollars(o.decision_price) },
                { title: 'Fill price', number: true, cell: (o) => o.fill_price === null ? words(o.status) : dollars(o.fill_price) },
                { title: 'Record', secondary: true, cell: (o) => provenance(o).text },
              ]} />
            </>
          );
        }}
      </Loaded>
    </Card>
  );
}

function Runs() {
  const request = useApi('/runs?limit=30', { live: true });
  return (
    <Card title="Daily runs" note="Every weekday at 4:30 PM in New York. Runs that failed or never happened stay on the list.">
      <Loaded request={pick(request, (d) => d.runs)} empty="No run since this record was added.">
        {(runs) => (
          <Table caption="Daily runs" scroll rows={runs} columns={[
            { title: 'Session', cell: (r) => day(r.session) },
            { title: 'Result', cell: (r) => (
              <>
                <Status value={RUNS[r.status]?.[0]} label={RUNS[r.status]?.[1] ?? words(r.status)} />
                {r.problems.map((p) => <small key={p}>{p}</small>)}
              </>
            ) },
          ]} />
        )}
      </Loaded>
    </Card>
  );
}

function Decisions() {
  const request = useApi('/execution-logs?limit=30', { live: true });
  return (
    <Card title="Latest decisions" note="One per stock per run, including each decision to do nothing.">
      <Loaded request={pick(request, (d) => d.execution_logs)} empty="No decisions yet.">
        {(logs) => (
          <Table caption="Latest decisions" scroll rows={logs} rowKey={(l) => l.id} columns={[
            { title: 'When', cell: (l) => moment(l.timestamp, { year: false }) },
            { title: 'Stock', cell: (l) => <strong>{l.ticker}</strong> },
            { title: 'Decision', cell: (l) => <>{words(l.action)}<small>{words(l.reason)}</small></> },
          ]} />
        )}
      </Loaded>
    </Card>
  );
}

function Incidents({ study }) {
  const full = study.data?.windows.find((w) => w.key === 'full');
  return (
    <Card title="What went wrong" wide note="Defects found in this system, what each did to the gap over the full record, and what prevents it now.">
      <ol className="incidents">
        {INCIDENTS.map((i) => {
          const part = full?.parts.find((p) => p.name === i.effect);
          return (
            <li key={i.title}>
              <h3>{i.title}</h3>
              <p className="when">{i.when}{part && ` · ${bp(part.bp)}`}</p>
              <p>{i.what}</p>
              <p><strong>Now:</strong> {i.now}</p>
            </li>
          );
        })}
      </ol>
      <p><a href="https://github.com/garvnn/backtrace/blob/main/docs/incidents.md">Full incident reports</a></p>
    </Card>
  );
}

export function Operations({ health, account, study }) {
  return (
    <>
      <h1>Execution &amp; data</h1>
      <Health health={health} account={account} />
      <Reconciliation />
      <Orders />
      <div className="columns"><Runs /><Decisions /></div>
      <Incidents study={study} />
    </>
  );
}

import { Attribution } from '../charts/Attribution.jsx';
import { Histogram } from '../charts/Histogram.jsx';
import { LineChart } from '../charts/LineChart.jsx';
import { Card } from '../components/Card.jsx';
import { Loaded } from '../components/Loaded.jsx';
import { Table } from '../components/Table.jsx';
import { chosenWindow, WindowPicker } from '../components/WindowPicker.jsx';
import { bp, bpRange, day, plainPercent } from '../format.js';

const total = (parts, kind) => parts.filter((p) => p.kind === kind).reduce((sum, p) => sum + p.bp, 0);

function Reading({ study, w }) {
  const m = w.order_match;
  return (
    <Card title="How to read these numbers" wide>
      <div className="columns three">
        <div>
          <h3>Observed</h3>
          <p>The account&apos;s value and holdings each evening, and every order, fill, dividend and fee, as Alpaca recorded them.</p>
        </div>
        <div>
          <h3>Reconstructed</h3>
          <p>Fill prices and five order records that the application lost. They were recovered from Alpaca&apos;s records and the
            decision log, and are labelled in the orders table.</p>
        </div>
        <div>
          <h3>Simulated</h3>
          <p>The backtest, and the effect of each cause. An effect is how much the result changes when that cause is switched
            on, averaged over every order in which the causes could be switched on.</p>
        </div>
      </div>
      <h3>Why the simulation can be trusted</h3>
      <p>
        With every cause switched on, it reproduces what the account really did: {study.signal_check.matching.toLocaleString()} of{' '}
        {study.signal_check.compared.toLocaleString()} daily signals, and {m.matched} of {m.live} orders in this period by date, stock,
        side and share count.{' '}
        {m.from_rules < m.live
          ? `${m.from_rules} of those follow from the strategy's rules alone. The other ${m.live - m.from_rules} come from defects, and their share counts are copied from the record.`
          : "All of them follow from the strategy's rules alone."}
      </p>
      <h3>What to be careful about</h3>
      <ul>
        <li>The total is exact. The split is approximate, because the causes interact.</li>
        <li>Intervals come from resampling the daily differences in ten-day blocks. In tests on simulated data they were slightly too narrow.</li>
        <li>An interval around a one-off mistake says how noisy its effect was, not whether it will happen again.</li>
        <li>One strategy, one account, nine months. Fills are Alpaca&apos;s paper simulation, not a real market&apos;s.</li>
      </ul>
      <p><a href="https://github.com/garvnn/backtrace/blob/main/docs/divergence.md">The full method and its limits</a></p>
    </Card>
  );
}

function Study({ study, w }) {
  const defects = total(w.parts, 'defect'), unexplained = total(w.parts, 'unexplained');
  return (
    <>
      <Card title="What the gap is made of" wide
        note={`Live ended ${Math.abs(w.gap.bp).toFixed(0)} bp ${w.gap.bp < 0 ? 'behind' : 'ahead of'} its backtest. Software defects add up to ${bp(defects)} and ${bp(unexplained)} is not explained. Thin lines show the 95% interval.`}>
        <Attribution parts={w.parts} labels={study.labels} gap={w.gap} />
      </Card>
      <Card title="The gap over time" wide
        note="Live minus backtest since the start of the period. 100 bp is 1% of starting capital. Below zero, live is behind.">
        <LineChart label="Gap between live and backtest" dates={w.paths.dates} format={(v) => bp(v)}
          tick={(v) => bp(v, { unit: false })} height={260}
          series={[{ name: 'Live minus backtest', tone: 'gap', values: w.paths.gap_bp }]} />
      </Card>
      <div className="columns">
        <Card title="Cost of each fill"
          note={`How much worse each fill was than the official opening price. ${w.fills.fills} fills, half within ${w.fills.median_minutes_after_open.toFixed(1)} minutes of the open. 95% interval for the average: ${bpRange(w.fills.mean_ci95_bp)}.`}>
          <Histogram label="Fills by cost against the official open" values={w.fills.costs_bp} size={25} unit="fills"
            axis="Basis points worse than the open" format={(v) => bp(v, { unit: false })}
            mark={{ value: w.fills.mean_bp, text: `Average ${bp(w.fills.mean_bp)}` }} />
        </Card>
        <Card title="Tracking error"
          note={`How far apart the two daily returns run, as a yearly rate over the last 30 sessions. ${plainPercent(w.tracking_error_pct)} for the whole period, with a correlation of ${w.daily_return_correlation.toFixed(3)}.`}>
          <LineChart label="Tracking error over 30 sessions" dates={w.paths.dates.slice(29)} height={260}
            format={(v) => plainPercent(v)} tick={(v) => plainPercent(v, 0)}
            series={[{ name: '30-session tracking error', tone: 'gap', values: w.paths.tracking_error_30_pct.slice(29) }]} />
        </Card>
      </div>
      <Card title="The five days that moved the gap most" wide
        note="A cause goes on moving the gap for as long as the extra or missing shares are held.">
        <Table caption="Largest daily changes in the gap" rows={w.largest_days} rowKey={(d) => d.date} columns={[
          { title: 'Date', cell: (d) => day(d.date) },
          { title: 'Change', number: true, cell: (d) => <strong>{bp(d.bp)}</strong> },
          { title: 'Main cause', cell: (d) => study.labels[d.main_cause] },
          { title: 'Its part', number: true, secondary: true, cell: (d) => bp(d.main_cause_bp) },
        ]} />
      </Card>
      <Reading study={study} w={w} />
    </>
  );
}

export function Divergence({ study, windowKey, setWindowKey }) {
  return (
    <>
      <h1>What caused the gap</h1>
      <Loaded request={study} height={480}>
        {(s) => (
          <>
            <WindowPicker windows={s.windows} value={windowKey} onChange={setWindowKey} />
            <Study study={s} w={chosenWindow(s, windowKey)} />
          </>
        )}
      </Loaded>
    </>
  );
}

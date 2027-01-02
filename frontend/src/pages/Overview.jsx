import { LineChart } from '../charts/LineChart.jsx';
import { Card, Stat } from '../components/Card.jsx';
import { Loaded } from '../components/Loaded.jsx';
import { Table } from '../components/Table.jsx';
import { chosenWindow, WindowPicker } from '../components/WindowPicker.jsx';
import { bp, bpRange, count, days, dollarChange, dollars, moment, percent, plainPercent } from '../format.js';

const excludesZero = ([low, high]) => low > 0 || high < 0;

function Headline({ w }) {
  const worse = w.gap.bp < 0;
  return (
    <section className="hero" aria-label="Main result">
      <p className="hero-question">How far did live paper trading drift from its own backtest?</p>
      <p className="hero-figure">{bp(w.gap.bp)}</p>
      <p className="hero-answer">
        The live paper account returned {percent(w.live.return_pct)}. The same strategy, backtested over the same days
        from the same holdings, returned {percent(w.backtest.return_pct)}. Live did {worse ? 'worse' : 'better'} by{' '}
        {plainPercent(Math.abs(w.gap.bp) / 100)}, or {dollars(Math.abs(w.gap.dollars), 0)}. (100 bp, or basis points, is 1%.)
      </p>
      <p className="hero-doubt">
        The 95% interval is {bpRange(w.gap.ci95_bp)}.{' '}
        {excludesZero(w.gap.ci95_bp)
          ? 'It leaves out zero, so chance alone is an unlikely explanation.'
          : `It includes zero: this record is too short to say live would keep doing ${worse ? 'worse' : 'better'}.`}{' '}
        <a href="#/divergence">See what caused the gap</a>
      </p>
    </section>
  );
}

function Account({ account }) {
  return (
    <Card title="The paper account now" note="Simulated money at Alpaca, traded by the strategy every weekday.">
      <Loaded request={account}>
        {(a) => a.value === null ? <div className="placeholder">No reading yet.</div> : (
          <>
            <dl className="stats two">
              <Stat label="Value" value={dollars(a.value)} />
              <Stat label="Cash" value={dollars(a.cash)} />
            </dl>
            <Table caption="Holdings" rows={a.positions} rowKey={(p) => p.ticker} columns={[
              { title: 'Stock', cell: (p) => <strong>{p.ticker}</strong> },
              { title: 'Shares', number: true, cell: (p) => count(p.qty) },
              { title: 'Value', number: true, cell: (p) => dollars(p.market_value) },
              { title: 'Gain', number: true, secondary: true, cell: (p) => dollarChange(p.unrealized) },
            ]} />
            <p className="note">
              {a.source === 'broker' ? 'Read' : 'From the last daily snapshot,'} {moment(a.as_of)}.
              {a.holds.length > 0 && ` ${a.holds.map((h) => h.ticker).join(', ')} may not be bought for now: see Execution & data.`}
            </p>
          </>
        )}
      </Loaded>
    </Card>
  );
}

function Strategy() {
  return (
    <Card title="What is being compared">
      <dl className="facts">
        <dt>Strategy</dt>
        <dd>Hold a stock while it is above its price 120 sessions ago. Ten large US stocks, up to $10,000 each, one shared pot of cash.</dd>
        <dt>Live</dt>
        <dd>Decides at 4:30 PM New York time and sends market orders that fill at the next open, in an Alpaca paper account.</dd>
        <dt>Backtest</dt>
        <dd>The same code decides and sizes. It starts with the same cash and holdings, and fills at the official opening price.</dd>
      </dl>
    </Card>
  );
}

export function Overview({ study, account, windowKey, setWindowKey }) {
  return (
    <>
      <h1 className="sr-only">Overview</h1>
      <Loaded request={study} height={480}>
        {(s) => {
          const w = chosenWindow(s, windowKey);
          return (
            <>
              <WindowPicker windows={s.windows} value={windowKey} onChange={setWindowKey} />
              <Headline w={w} />
              <dl className="stats">
                <Stat label="Live paper account" value={percent(w.live.return_pct)}
                  detail={`Deepest fall ${percent(w.live.max_drawdown_pct)}`} />
                <Stat label="Backtest" value={percent(w.backtest.return_pct)}
                  detail={`Deepest fall ${percent(w.backtest.max_drawdown_pct)}`} />
                <Stat label="S&P 500 (SPY)" value={percent(w.spy_return_pct)} detail="For context" />
                <Stat label="Tracking error" value={plainPercent(w.tracking_error_pct)} detail="Per year, live against backtest" />
              </dl>
              <Card title="Return since the start of the period" wide
                note={`Live is observed: the account's own value at 4:30 PM. The backtest is a simulation. ${w.missing_dates.length ? `Left out for lack of a usable live reading: ${days(w.missing_dates)}.` : ''}`}>
                <LineChart label="Return since the start of the period" dates={w.paths.dates} format={(v) => percent(v)}
                  tick={(v) => percent(v, 0)} series={[
                    { name: 'Backtest', tone: 'backtest', values: w.paths.backtest_pct },
                    { name: 'Live paper account', short: 'Live', tone: 'live', values: w.paths.live_pct },
                    { name: 'S&P 500 (SPY)', short: 'SPY', tone: 'context', values: w.paths.spy_pct },
                  ]} />
              </Card>
            </>
          );
        }}
      </Loaded>
      <div className="columns">
        <Account account={account} />
        <Strategy />
      </div>
    </>
  );
}

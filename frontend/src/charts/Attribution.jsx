import { bp, bpRange, dollars } from '../format.js';
import { scale } from './scale.js';

const KINDS = {
  defect: 'Software defect', market: 'Execution', assumption: 'Cost assumption', simulator: 'Paper simulator',
  data: 'Price data', unexplained: 'Unexplained',
};

/**
 * Each cause as a bar from zero, with its interval as a thin line behind. A table that
 * happens to contain bars, so the numbers are always there to read.
 */
export function Attribution({ parts, labels, gap }) {
  const rows = [...parts].sort((a, b) => Math.abs(b.bp) - Math.abs(a.bp));
  const reach = Math.max(...rows.flatMap((p) => [...p.ci95_bp, p.bp]).map(Math.abs));
  const x = scale(-reach, reach, 1, 99);
  const bar = (v) => ({ left: `${Math.min(x(0), x(v))}%`, width: `${Math.abs(x(v) - x(0))}%` });
  return (
    <div className="table-box">
      <table className="attribution">
        <caption className="sr-only">What the gap is made of, in basis points of starting capital</caption>
        <thead>
          <tr>
            <th scope="col">Cause</th>
            <th scope="col" className="bars"><span>Hurt live</span><span>Helped live</span></th>
            <th scope="col" className="number">Effect</th>
            <th scope="col" className="number secondary">95% interval</th>
            <th scope="col" className="number secondary">Dollars</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p) => (
            <tr key={p.name}>
              <th scope="row">{labels[p.name] ?? p.name}<small>{KINDS[p.kind] ?? p.kind}</small></th>
              <td className="bars" aria-hidden="true">
                <div className="track">
                  <i className="interval" style={{ left: `${x(p.ci95_bp[0])}%`, width: `${x(p.ci95_bp[1]) - x(p.ci95_bp[0])}%` }} />
                  <i className={p.bp < 0 ? 'effect left' : 'effect right'} style={bar(p.bp)} />
                  <i className="zero" style={{ left: `${x(0)}%` }} />
                </div>
              </td>
              <td className="number strong">{bp(p.bp)}</td>
              <td className="number secondary">{bpRange(p.ci95_bp)}</td>
              <td className="number secondary">{dollars(p.dollars, 0)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">Total gap</th>
            <td className="bars" />
            <td className="number strong">{bp(gap.bp)}</td>
            <td className="number secondary">{bpRange(gap.ci95_bp)}</td>
            <td className="number secondary">{dollars(gap.dollars, 0)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

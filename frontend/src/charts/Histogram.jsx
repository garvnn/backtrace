import { useState } from 'react';
import { AsTable } from '../components/Table.jsx';
import { scale, ticks } from './scale.js';
import { useWidth } from './useWidth.js';

const TOP = 30, BOTTOM = 44, LEFT = 36, RIGHT = 12, HEIGHT = 260;

/** Counts of `values` in equal bins that start at a multiple of `size`. */
export function bins(values, size) {
  const first = Math.floor(Math.min(...values) / size), last = Math.floor(Math.max(...values) / size);
  const out = Array.from({ length: last - first + 1 }, (_, i) => ({ from: (first + i) * size, to: (first + i + 1) * size, n: 0 }));
  values.forEach((v) => { out[Math.floor(v / size) - first].n += 1; });
  return out;
}

/** mark: {value, text} draws one labelled reference line, such as the average. */
export function Histogram({ label, values, size, axis, format, unit, mark }) {
  const [box, width] = useWidth();
  const [at, setAt] = useState(null);
  const data = bins(values, size);
  const marks = ticks(0, Math.max(...data.map((b) => b.n)), 4).filter(Number.isInteger);
  const x = scale(data[0].from, data[data.length - 1].to, LEFT, width - RIGHT);
  const y = scale(0, marks[marks.length - 1], HEIGHT - BOTTOM, TOP);
  const slot = x(data[0].to) - x(data[0].from), bar = Math.min(24, slot - 2);
  const range = (b) => `${format(b.from)} to ${format(b.to)}`;
  const flip = mark && x(mark.value) > width * 0.6;
  const every = Math.ceil(56 / slot);

  return (
    <div className="chart" ref={box}>
      <div className="plot">
        <svg width={width} height={HEIGHT} role="group" aria-label={label} onPointerLeave={() => setAt(null)}>
          {marks.map((v) => (
            <g key={v}>
              <line className={v === 0 ? 'baseline' : 'grid'} x1={LEFT} x2={width - RIGHT} y1={y(v)} y2={y(v)} />
              <text className="tick" x={LEFT - 8} y={y(v)} dy="0.32em" textAnchor="end">{v}</text>
            </g>
          ))}
          {data.map((b, i) => {
            const mid = (x(b.from) + x(b.to)) / 2, top = y(b.n), r = Math.min(4, y(0) - top);
            return (
              <g key={b.from} className={at === i ? 'bar hot' : 'bar'} role="img" tabIndex={b.n ? 0 : undefined}
                aria-label={`${range(b)}: ${b.n} ${unit}`} onPointerEnter={() => setAt(i)}
                onFocus={() => setAt(i)} onBlur={() => setAt(null)}>
                <rect className="hit" x={x(b.from)} width={slot} y={TOP} height={HEIGHT - BOTTOM - TOP} />
                {b.n > 0 && <path className="fill gap" d={`M${mid - bar / 2},${y(0)}V${top + r}q0,${-r} ${r},${-r}h${bar - 2 * r}q${r},0 ${r},${r}V${y(0)}Z`} />}
              </g>
            );
          })}
          {data.map((b, i) => i % every === 0 && (
            <text key={b.from} className="tick" x={x(b.from)} y={HEIGHT - BOTTOM + 16} textAnchor="middle">{format(b.from)}</text>
          ))}
          <text className="tick" x={(LEFT + width - RIGHT) / 2} y={HEIGHT - 6} textAnchor="middle">{axis}</text>
          {mark && (
            <g>
              <line className="reference" x1={x(mark.value)} x2={x(mark.value)} y1={TOP - 12} y2={y(0)} />
              <text className="end-label" x={x(mark.value) + (flip ? -6 : 6)} y={TOP - 14} textAnchor={flip ? 'end' : 'start'}>{mark.text}</text>
            </g>
          )}
        </svg>
        {at !== null && (
          <div className="tooltip" role="status"
            style={x(data[at].from) > width / 2 ? { right: width - x(data[at].from) + 8 } : { left: x(data[at].to) + 8 }}>
            <p>{range(data[at])}</p><strong>{data[at].n}</strong> {unit}
          </div>
        )}
      </div>
      <AsTable caption={label} rows={data} rowKey={(b) => b.from} columns={[
        { title: axis, cell: range }, { title: 'Number', number: true, cell: (b) => b.n }]} />
    </div>
  );
}

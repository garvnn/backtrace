import { useState } from 'react';
import { AsTable } from '../components/Table.jsx';
import { day } from '../format.js';
import { monthStarts, scale, spread, ticks } from './scale.js';
import { useWidth } from './useWidth.js';

const TOP = 12, BOTTOM = 26, LEFT = 52;

/** SVG path through the points that exist, with a break where one is missing. */
function path(values, x, y) {
  let pen = 'M';
  return values.map((v, i) => {
    if (v === null) { pen = 'M'; return ''; }
    const step = `${pen}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = 'L';
    return step;
  }).join('');
}

/**
 * series: [{name, tone, values}], values aligned with dates, null where there is none.
 * format writes a value in the tooltip and the table, tick one on the axis.
 */
export function LineChart({ label, dates, series, format, tick = format, height = 300 }) {
  const [box, width] = useWidth();
  const [at, setAt] = useState(null);
  const named = series.length > 1 && width >= 640;
  const right = named ? 136 : 12;
  const all = series.flatMap((s) => s.values).filter((v) => v !== null);
  const marks = ticks(Math.min(0, ...all), Math.max(0, ...all));
  const x = scale(0, dates.length - 1, LEFT, width - right);
  const y = scale(marks[0], marks[marks.length - 1], height - BOTTOM, TOP);
  const ends = series.map((s) => y(s.values[s.values.length - 1] ?? 0));
  const labels = spread(ends, 17, TOP, height - BOTTOM);

  const nearest = (clientX, element) => {
    const from = element.getBoundingClientRect().left;
    const i = Math.round(((clientX - from - LEFT) / (width - right - LEFT)) * (dates.length - 1));
    return Math.max(0, Math.min(dates.length - 1, i));
  };
  const onKeyDown = (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1, PageUp: -20, PageDown: 20, Home: -Infinity, End: Infinity }[e.key];
    if (e.key === 'Escape') setAt(null);
    if (move === undefined) return;
    e.preventDefault();
    setAt((i) => Math.max(0, Math.min(dates.length - 1, (i ?? dates.length - 1) + move)));
  };

  return (
    <div className="chart" ref={box}>
      {series.length > 1 && (
        <ul className="legend">{series.map((s) => <li key={s.name}><i className={`key ${s.tone}`} />{s.name}</li>)}</ul>
      )}
      <div className="plot">
        <svg width={width} height={height} role="img" tabIndex={0}
          aria-label={`${label}. ${series.map((s) => `${s.name}: ${format(s.values[s.values.length - 1])} on ${day(dates[dates.length - 1])}`).join('. ')}. Arrow keys read each day.`}
          onPointerMove={(e) => setAt(nearest(e.clientX, e.currentTarget))} onPointerLeave={() => setAt(null)}
          onKeyDown={onKeyDown} onBlur={() => setAt(null)}>
          {marks.map((v) => (
            <g key={v}>
              <line className={v === 0 ? 'baseline' : 'grid'} x1={LEFT} x2={width - right} y1={y(v)} y2={y(v)} />
              <text className="tick" x={LEFT - 8} y={y(v)} dy="0.32em" textAnchor="end">{tick(v)}</text>
            </g>
          ))}
          {monthStarts(dates, Math.max(3, Math.floor(width / 90))).map((i) => (
            <text key={i} className="tick" x={x(i)} y={height - 8} textAnchor="middle">
              {new Date(`${dates[i]}T00:00:00Z`).toLocaleDateString('en-US', { month: 'short', timeZone: 'UTC' })}
            </text>
          ))}
          {at !== null && <line className="crosshair" x1={x(at)} x2={x(at)} y1={TOP} y2={height - BOTTOM} />}
          {series.map((s) => <path key={s.name} className={`line ${s.tone}`} d={path(s.values, x, y)} />)}
          {named && series.map((s, i) => (
            <g key={s.name}>
              {Math.abs(labels[i] - ends[i]) > 2 && (
                <path className="leader" d={`M${width - right + 6},${ends[i]}L${width - right + 14},${labels[i]}`} />
              )}
              <circle className={`dot ${s.tone}`} cx={x(dates.length - 1)} cy={ends[i]} r="4" />
              <text className="end-label" x={width - right + 18} y={labels[i]} dy="0.32em">
                <tspan className="strong">{format(s.values[s.values.length - 1])}</tspan> {s.short ?? s.name}
              </text>
            </g>
          ))}
          {at !== null && series.map((s) => s.values[at] !== null && (
            <circle key={s.name} className={`dot ${s.tone}`} cx={x(at)} cy={y(s.values[at])} r="4" />
          ))}
        </svg>
        {at !== null && (
          <div className="tooltip" role="status"
            style={x(at) > width / 2 ? { right: width - x(at) + 12 } : { left: x(at) + 12 }}>
            <p>{day(dates[at])}</p>
            <ul>{series.map((s) => (
              <li key={s.name}><i className={`key ${s.tone}`} /><strong>{format(s.values[at])}</strong> {s.name}</li>
            ))}</ul>
          </div>
        )}
      </div>
      <AsTable caption={label} rows={dates.map((d, i) => i)} columns={[
        { title: 'Date', cell: (i) => day(dates[i]) },
        ...series.map((s) => ({ title: s.name, number: true, cell: (i) => format(s.values[i]) })),
      ]} />
    </div>
  );
}

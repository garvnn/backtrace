import { useId } from 'react';

export function Card({ title, note, wide = false, children }) {
  const id = useId();
  return (
    <section className={wide ? 'card wide' : 'card'} aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {note && <p className="note">{note}</p>}
      {children}
    </section>
  );
}

export function Stat({ label, value, detail }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd><span className="stat-value">{value}</span>{detail && <span className="stat-detail">{detail}</span>}</dd>
    </div>
  );
}

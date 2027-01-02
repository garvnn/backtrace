const MARK = { ok: '✓', warning: '!', failing: '✕', unknown: '?' };

/** A state, as an icon and words. The colour repeats them and is never the only sign. */
export function Status({ value, label }) {
  const level = MARK[value] ? value : 'unknown';
  return (
    <span className={`status status-${level}`}>
      <span className="status-mark" aria-hidden="true">{MARK[level]}</span>{label}
    </span>
  );
}

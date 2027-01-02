/**
 * columns: [{title, cell(row), number?, secondary?}]. secondary columns give way on a phone.
 */
export function Table({ caption, columns, rows, rowKey, scroll = false }) {
  const style = (c) => [c.number && 'number', c.secondary && 'secondary'].filter(Boolean).join(' ') || undefined;
  return (
    <div className={scroll ? 'table-box scroll' : 'table-box'} tabIndex={scroll ? 0 : undefined}
      role={scroll ? 'region' : undefined} aria-label={scroll ? caption : undefined}>
      <table>
        <caption className="sr-only">{caption}</caption>
        <thead><tr>{columns.map((c) => <th key={c.title} scope="col" className={style(c)}>{c.title}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={rowKey ? rowKey(row) : i}>
              {columns.map((c) => <td key={c.title} className={style(c)}>{c.cell(row)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The numbers behind a chart, for anyone who would rather read them. */
export function AsTable(props) {
  return (
    <details className="as-table">
      <summary>Show the numbers</summary>
      <Table {...props} scroll />
    </details>
  );
}

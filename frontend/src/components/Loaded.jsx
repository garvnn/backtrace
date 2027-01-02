/**
 * One card's content in whichever state its request is in. The children are a function of
 * the data, called only when there is some.
 */
export function Loaded({ request, height = 120, empty, children }) {
  const { data, error, loading } = request;
  if (data === undefined) {
    return (
      <div className="placeholder" style={{ minHeight: height }} role={error ? 'alert' : 'status'}>
        {loading ? 'Loading…' : <><strong>Could not load this.</strong> {error}</>}
      </div>
    );
  }
  const nothing = data === null || (Array.isArray(data) && data.length === 0);
  return (
    <>
      {error && <p className="stale" role="status">Showing the last answer received. {error}</p>}
      {nothing && empty ? <div className="placeholder">{empty}</div> : children(data)}
    </>
  );
}

/** A request whose data is one field of another's. */
export const pick = (request, choose) => ({
  ...request, data: request.data === undefined ? undefined : choose(request.data) });

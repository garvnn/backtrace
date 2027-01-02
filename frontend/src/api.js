import { useEffect, useState } from 'react';

export const API = import.meta.env.REACT_APP_API_URL
  || (import.meta.env.PROD ? 'https://backtrace-production.up.railway.app' : 'http://localhost:8000');

const REFRESH_MS = 60_000;

async function get(path, signal) {
  const response = await fetch(API + path, { signal });
  // /health answers 503 when something is wrong, and the body says what.
  if (!response.ok && !(path === '/health' && response.status === 503)) {
    throw new Error(`The API answered ${response.status} for ${path}.`);
  }
  return response.json();
}

/**
 * {data, error, loading} for one address. With live: true it is read again every minute.
 * If a later read fails, the last good answer stays and the error is shown beside it.
 */
export function useApi(path, { live = false } = {}) {
  const [state, setState] = useState({ data: undefined, error: null, loading: true });
  useEffect(() => {
    const stop = new AbortController();
    const load = () => get(path, stop.signal).then(
      (data) => setState({ data, error: null, loading: false }),
      (error) => {
        if (stop.signal.aborted) return;
        const message = error instanceof TypeError ? 'The API could not be reached.' : error.message;
        setState((s) => ({ ...s, error: message, loading: false }));
      });
    load();
    const timer = live && setInterval(load, REFRESH_MS);
    return () => { stop.abort(); clearInterval(timer); };
  }, [path, live]);
  return state;
}

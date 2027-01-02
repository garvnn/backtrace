import { useEffect, useState } from 'react';
import { useApi } from './api.js';
import { Status } from './components/Status.jsx';
import { Divergence } from './pages/Divergence.jsx';
import { Operations } from './pages/Operations.jsx';
import { Overview } from './pages/Overview.jsx';

const PAGES = [
  { path: '', title: 'Overview', Page: Overview },
  { path: 'divergence', title: 'Divergence', Page: Divergence },
  { path: 'operations', title: 'Execution & data', Page: Operations },
];

const here = () => window.location.hash.replace(/^#\/?/, '');

function usePage() {
  const [path, setPath] = useState(here);
  useEffect(() => {
    const changed = () => { setPath(here()); window.scrollTo(0, 0); };
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  return PAGES.find((p) => p.path === path) ?? PAGES[0];
}

function HealthBadge({ health }) {
  if (health.loading) return null;
  const status = health.data && !health.error ? health.data.status : 'unknown';
  return (
    <a className="health-badge" href="#/operations">
      <Status value={status} label={{
        ok: 'All systems working', warning: 'Needs attention', failing: 'Something is failing',
        unknown: 'Status unavailable' }[status]} />
    </a>
  );
}

export default function App() {
  const { path, title, Page } = usePage();
  const study = useApi('/divergence');
  const account = useApi('/account', { live: true });
  const health = useApi('/health', { live: true });
  const [windowKey, setWindowKey] = useState('full');

  useEffect(() => { document.title = `${title} · BackTrace`; }, [title]);

  return (
    <>
      <a className="skip" href="#main" onClick={(e) => {
        e.preventDefault(); document.getElementById('main').focus(); }}>Skip to content</a>
      <header className="top">
        <div className="top-inner">
          <a className="brand" href="#/">BackTrace</a>
          <nav aria-label="Pages">
            {PAGES.map((p) => (
              <a key={p.path} href={`#/${p.path}`} aria-current={p.path === path ? 'page' : undefined}>{p.title}</a>
            ))}
          </nav>
          <HealthBadge health={health} />
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <Page study={study} account={account} health={health} windowKey={windowKey} setWindowKey={setWindowKey} />
      </main>
      <footer>
        <p>Paper trading only: simulated money, real market prices. Not investment advice.</p>
        <p><a href="https://github.com/garvnn/backtrace">Code, method and incident reports on GitHub</a></p>
      </footer>
    </>
  );
}

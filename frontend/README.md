# Dashboard

React and Vite. Charts are plain SVG. It reads the API and has no way to change anything.

```bash
npm ci
npm start        # http://localhost:3000, reading http://localhost:8000
npm test
npm run build    # into build/
```

`REACT_APP_API_URL` sets the API address when building. `vercel.json` sets the security headers and lists the
addresses the page may contact, so a different API address has to be added there too.

`src/content/incidents.js` is the short form of [docs/incidents.md](../docs/incidents.md). Change both together.

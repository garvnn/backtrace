import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  // The names Vercel was already set up with.
  envPrefix: 'REACT_APP_',
  build: { outDir: 'build' },
  server: { port: 3000, strictPort: true },
  test: { environment: 'jsdom', setupFiles: './test/setup.js' },
});

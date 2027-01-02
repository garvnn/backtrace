import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

window.scrollTo = () => {};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.location.hash = ''; });

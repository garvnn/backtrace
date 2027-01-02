import { useLayoutEffect, useRef, useState } from 'react';

/** The element's width, kept current. */
export function useWidth(initial = 720) {
  const ref = useRef(null);
  const [width, setWidth] = useState(initial);
  useLayoutEffect(() => {
    if (!ref.current || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width) || initial));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [initial]);
  return [ref, width];
}

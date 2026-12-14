import React, {useEffect, useRef, useState} from 'react';

/** Number that eases up to its value (skipped when the visitor prefers reduced motion). */
export default function CountUp({value, format = v => Math.round(v).toLocaleString('en-IN'), ms = 700}) {
  const reduce = typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const [shown, setShown] = useState(value);
  const from = useRef(0);
  useEffect(() => {
    if (!Number.isFinite(value) || reduce) return undefined;
    const start = performance.now(), a = from.current;
    let raf;
    const tick = now => {
      const t = Math.min(1, (now - start) / ms);
      setShown(a + (value - a) * (1 - Math.pow(1 - t, 3)));
      if (t < 1) raf = requestAnimationFrame(tick); else from.current = value;
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, ms, reduce]);
  return <>{Number.isFinite(value) ? format(reduce ? value : shown) : '—'}</>;
}
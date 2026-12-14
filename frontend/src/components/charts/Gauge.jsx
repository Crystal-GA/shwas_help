import React, {useEffect, useId, useState} from 'react';
import {AQI_RAMP, getAQIColorSmooth, getCategory} from '../../utils/aqi';
import './charts.css';

/** Semi-circle AQI gauge. The needle eases to the value on mount and on change. */
export default function Gauge({value, size = 220, caption}) {
  const id = useId();
  const valid = Number.isFinite(value);
  const [shown, setShown] = useState(0);
  useEffect(() => { const t = requestAnimationFrame(() => setShown(valid ? Math.min(500, Math.max(0, value)) : 0)); return () => cancelAnimationFrame(t); }, [value, valid]);
  const R = 90, cx = 110, cy = 105;
  const angle = -90 + (shown / 500) * 180;            // -90 (left) .. +90 (right)
  const arc = `M ${cx - R} ${cy} A ${R} ${R} 0 0 1 ${cx + R} ${cy}`;
  const cat = getCategory(value);
  return (
    <figure className="gauge" style={{width: size}} aria-label={valid ? `AQI ${value}, ${cat.label}` : 'AQI not available'}>
      <svg viewBox="0 0 220 128" role="img" aria-hidden="true">
        <defs>
          <linearGradient id={id} x1="0" x2="1">
            {AQI_RAMP.map(([v, c]) => <stop key={v} offset={`${(v / 500) * 100}%`} stopColor={c} />)}
          </linearGradient>
        </defs>
        <path d={arc} className="gauge__track" />
        <path d={arc} className="gauge__ramp" stroke={`url(#${id})`} />
        <g className="gauge__needle" style={{transform: `rotate(${angle}deg)`, transformOrigin: `${cx}px ${cy}px`}}>
          <line x1={cx} y1={cy} x2={cx} y2={cy - R + 10} />
          <circle cx={cx} cy={cy} r="7" fill={valid ? getAQIColorSmooth(value) : '#9aa8a0'} />
        </g>
        <text x="22" y="124" className="gauge__tick">0</text>
        <text x="198" y="124" className="gauge__tick" textAnchor="end">500</text>
      </svg>
      <figcaption>
        <strong style={{color: valid ? getAQIColorSmooth(value) : undefined}}>{valid ? Math.round(value) : '—'}</strong>
        <span>{valid ? cat.label : 'No reading'}</span>
        {caption && <small>{caption}</small>}
      </figcaption>
    </figure>
  );
}
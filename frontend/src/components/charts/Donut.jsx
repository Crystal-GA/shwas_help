import React from 'react';
import './charts.css';

/** Simple donut: slices = [{label, value, color}]. Centre shows the total or a custom label. */
export default function Donut({slices, size = 132, centre, sub}) {
  const total = slices.reduce((n, s) => n + s.value, 0);
  const r = 46, c = 2 * Math.PI * r;
  let offset = 0;
  return (
    <figure className="donut" style={{width: size}}>
      <svg viewBox="0 0 120 120" role="img" aria-label={slices.map(s => `${s.label}: ${s.value}`).join(', ')}>
        <circle cx="60" cy="60" r={r} className="donut__bg" />
        {total > 0 && slices.filter(s => s.value > 0).map(s => {
          const len = (s.value / total) * c;
          const el = <circle key={s.label} cx="60" cy="60" r={r} fill="none" stroke={s.color} strokeWidth="14" strokeDasharray={`${Math.max(0, len - 2)} ${c - len + 2}`} strokeDashoffset={-offset} transform="rotate(-90 60 60)" className="donut__slice" />;
          offset += len;
          return el;
        })}
        <text x="60" y="58" textAnchor="middle" className="donut__num">{centre ?? total}</text>
        <text x="60" y="73" textAnchor="middle" className="donut__sub">{sub ?? 'total'}</text>
      </svg>
    </figure>
  );
}
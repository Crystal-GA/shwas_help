import React, {useMemo, useState} from 'react';
import {CATS, getAQIColorSmooth} from '../../utils/aqi';
import './charts.css';

const W = 340, H = 170, P = {l: 30, r: 10, t: 10, b: 24};
const hourFmt = t => new Date(t).toLocaleTimeString('en-IN', {hour: 'numeric', hour12: true, timeZone: 'Asia/Kolkata'}).toUpperCase();

/** Smooth path through points (Catmull-Rom to cubic Bezier). */
function smooth(pts) {
  if (pts.length < 2) return '';
  let d = `M ${pts[0][0]} ${pts[0][1]}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] ?? p2;
    d += ` C ${p1[0] + (p2[0] - p0[0]) / 6} ${p1[1] + (p2[1] - p0[1]) / 6}, ${p2[0] - (p3[0] - p1[0]) / 6} ${p2[1] - (p3[1] - p1[1]) / 6}, ${p2[0]} ${p2[1]}`;
  }
  return d;
}

/** past = solid line, future = dashed line with optional range band. Hover or touch to read a point. */
export default function TrendChart({past = [], future = [], now}) {
  const [hover, setHover] = useState(null);
  const model = useMemo(() => {
    const all = [...past, ...future];
    if (!all.length) return null;
    const top = Math.max(100, ...all.map(p => p.hi ?? p.v));
    const yMax = Math.ceil((top * 1.12) / 50) * 50;
    const t0 = all[0].t, t1 = Math.max(all.at(-1).t, t0 + 3600000);
    const x = t => P.l + ((t - t0) / (t1 - t0)) * (W - P.l - P.r);
    const y = v => P.t + (1 - v / yMax) * (H - P.t - P.b);
    return {all, yMax, x, y, t0, t1};
  }, [past, future]);
  if (!model) return null;
  const {all, yMax, x, y} = model;
  const line = pts => smooth(pts.map(p => [x(p.t), y(p.v)]));
  const joined = future.length && past.length ? [past.at(-1), ...future] : future;
  const band = future.filter(p => Number.isFinite(p.lo) && Number.isFinite(p.hi));
  const bandPath = band.length > 2
    ? `${smooth(band.map(p => [x(p.t), y(p.hi)]))} L ${x(band.at(-1).t)} ${y(band.at(-1).lo)} ${smooth(band.map(p => [x(p.t), y(p.lo)]).reverse()).replace(/^M/, 'L')} Z`
    : null;
  const nowX = x(Math.min(Math.max(now, model.t0), model.t1));
  const active = hover == null ? null : all[hover];
  const onMove = e => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    let best = 0;
    all.forEach((p, i) => { if (Math.abs(x(p.t) - px) < Math.abs(x(all[best].t) - px)) best = i; });
    setHover(best);
  };
  const ticks = [0, 0.33, 0.66, 1].map(f => model.t0 + f * (model.t1 - model.t0));
  return (
    <div className="trend">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="AQI trend chart" onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        {CATS.filter(c => c.max <= 500).map((c, i, arr) => {
          const lo = i === 0 ? 0 : arr[i - 1].max;
          if (lo >= yMax) return null;
          return <rect key={c.label} x={P.l} width={W - P.l - P.r} y={y(Math.min(c.max, yMax))} height={y(lo) - y(Math.min(c.max, yMax))} fill={c.color} opacity=".13" />;
        })}
        {[0, 100, 200, 300, 400].filter(v => v <= yMax).map(v => (
          <g key={v}><line x1={P.l} x2={W - P.r} y1={y(v)} y2={y(v)} className="trend__grid" /><text x={P.l - 5} y={y(v) + 3} textAnchor="end" className="trend__axis">{v}</text></g>
        ))}
        {ticks.map(t => <text key={t} x={x(t)} y={H - 7} textAnchor="middle" className="trend__axis">{hourFmt(t)}</text>)}
        {bandPath && <path d={bandPath} className="trend__band" />}
        {past.length > 1 && <path d={line(past)} className="trend__line" />}
        {joined.length > 1 && <path d={line(joined)} className="trend__line trend__line--future" />}
        <line x1={nowX} x2={nowX} y1={P.t} y2={H - P.b} className="trend__now" />
        <text x={nowX + 4} y={P.t + 9} className="trend__nowlabel">now</text>
        {all.map((p, i) => (i === hover || i === all.length - 1 || all.length <= 8) && (
          <circle key={p.t} cx={x(p.t)} cy={y(p.v)} r={i === hover ? 5 : 3.2} fill={getAQIColorSmooth(p.v)} stroke="#fff" strokeWidth="1.5" />
        ))}
      </svg>
      <div className="trend__readout" aria-live="polite">
        {active ? <><b style={{color: getAQIColorSmooth(active.v)}}>{Math.round(active.v)}</b> at {hourFmt(active.t)}{active.t > now ? ' (forecast)' : ''}</> : <span>Hover or touch the chart to read a value</span>}
      </div>
    </div>
  );
}
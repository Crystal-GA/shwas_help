import React, {useEffect, useMemo, useState} from 'react';
import {ResponsiveContainer, ComposedChart, Area, Line, CartesianGrid, XAxis, YAxis, Tooltip, ReferenceArea, ReferenceLine} from 'recharts';
import {CATS, getAQIColorSmooth, getCategory} from '../utils/aqi';
import {LABELS, unitLabel, predictionSeries} from '../utils/predictionView';
import {upcomingHours} from '../utils/forecastWindow';
import {chooseSeries, direction} from '../utils/trend';
import {hasBands, bandsFor, bandColor, bandIndex, BAND_LABELS, niceMax} from '../utils/pollutantBands';
import './ForecastGraph.css';

const hour = t => new Date(t).toLocaleTimeString('en-IN', {hour: 'numeric', hour12: true, timeZone: 'Asia/Kolkata'}).toUpperCase();

/** AQI band edges for the background colour. */
function aqiBands(yMax) {
  let lo = 0;
  return CATS.filter(c => c.max <= 500).map(c => { const b = {y1: lo, y2: Math.min(c.max, yMax), color: c.color, label: c.label}; lo = c.max; return b; }).filter(b => b.y1 < yMax);
}

/**
 * One graph for the next 24 hours. Pick AQI or any pollutant; the chart is coloured by
 * health band. With no forecast it shows recorded values instead, and says so in one word.
 */
export default function ForecastGraph({forecast, history, analysis, loading}) {
  const [metric, setMetric] = useState('aqi');
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 60000); return () => clearInterval(id); }, []);

  const aqi = useMemo(() => chooseSeries({forecast, history, now}), [forecast, history, now]);
  const pollutants = useMemo(() => Object.fromEntries(Object.keys(LABELS).map(p => [p,
    upcomingHours(predictionSeries(analysis, p, false), now)
      .map(r => ({t: Date.parse(r.time), v: r.value, lo: Array.isArray(r.range) ? r.range[0] : null, hi: Array.isArray(r.range) ? r.range[1] : null}))
      .filter(r => Number.isFinite(r.t) && Number.isFinite(r.v)).sort((a, b) => a.t - b.t)])), [analysis, now]);

  const choices = ['aqi', ...Object.keys(LABELS).filter(p => pollutants[p].length >= 3)];
  const active = choices.includes(metric) ? metric : 'aqi';
  const isAqi = active === 'aqi';
  const past = isAqi ? aqi.past : [];
  const future = isAqi ? aqi.future : pollutants[active];
  const mode = isAqi ? aqi.mode : 'forecast';
  const unit = isAqi ? '' : unitLabel(active);
  const colorOf = v => (isAqi ? getAQIColorSmooth(v) : bandColor(active, v) === '#4a6b5c' ? '#17634b' : bandColor(active, v));

  const all = [...past, ...future];
  const dataMax = Math.max(0, ...all.map(p => p.hi ?? p.v));
  const coloured = isAqi || hasBands(active);
  const yMax = isAqi ? Math.ceil(Math.max(100, dataMax * 1.2) / 50) * 50 : coloured ? niceMax(Math.max(dataMax * 1.25, bandsFor(active, Infinity)[1]?.y1 ?? 0)) : undefined;
  const bands = !coloured ? [] : isAqi ? aqiBands(yMax) : bandsFor(active, yMax);
  const peak = all.reduce((a, p) => (!a || p.v > a.v ? p : a), null);
  const line = peak ? colorOf(peak.v) : '#17634b';

  const rows = [
    ...past.map(p => ({t: p.t, v: p.v, past: p.v})),
    ...(past.length && future.length ? [{t: past.at(-1).t, v: past.at(-1).v, future: past.at(-1).v}] : []),
    ...future.map(p => ({t: p.t, v: p.v, future: p.v})),
  ].sort((a, b) => a.t - b.t);
  const t0 = rows[0]?.t, t1 = Math.max(rows.at(-1)?.t ?? 0, (t0 ?? 0) + 3600000);
  const ticks = rows.length ? [0, 0.25, 0.5, 0.75, 1].map(f => Math.round(t0 + f * (t1 - t0))) : [];
  const trend = direction(mode === 'forecast' ? [past.at(-1) ?? future[0], ...future].filter(Boolean) : all);
  const monitors = analysis?.evidence?.[isAqi ? 'pm25' : active]?.station_ids?.length;

  const renderTip = ({active: on, payload}) => {
    if (!on || !payload?.length) return null;
    const p = payload[0].payload;
    const label = isAqi ? `AQI ${Math.round(p.v)}, ${getCategory(p.v).label}` : `${LABELS[active]} ${p.v.toFixed(1)} ${unit} · ${BAND_LABELS[bandIndex(active, p.v)] ?? ''}`;
    return <div className="fg-tip"><b style={{color: colorOf(p.v)}}>{label}</b><span>{hour(p.t)} · {p.t > now ? 'forecast' : 'recorded'}</span></div>;
  };

  return (
    <section className="fg" aria-label="Air quality over time">
      <header className="fg-head">
        <h3>{mode === 'history' ? 'Recent history' : 'Next 24 hours'}</h3>
        {rows.length > 1 && <span className={`fg-trend fg-trend--${trend}`}>{trend === 'rising' ? '▲ rising' : trend === 'falling' ? '▼ falling' : '● steady'}</span>}
      </header>

      {choices.length > 1 && (
        <div className="fg-pills" role="group" aria-label="What to show">
          {choices.map(c => <button key={c} type="button" aria-pressed={c === active} onClick={() => setMetric(c)}>{c === 'aqi' ? 'AQI' : LABELS[c]}</button>)}
        </div>
      )}

      {rows.length > 1 ? (
        <>
          <div className="fg-chart">
            <ResponsiveContainer width="100%" height={190}>
              <ComposedChart data={rows} margin={{top: 8, right: 10, bottom: 0, left: -8}}>
                <defs>
                  <linearGradient id="fgFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={line} stopOpacity={0.5} />
                    <stop offset="100%" stopColor={line} stopOpacity={0.04} />
                  </linearGradient>
                </defs>
                {bands.map(b => <ReferenceArea key={b.label} y1={b.y1} y2={b.y2} fill={b.color} fillOpacity={0.16} stroke="none" ifOverflow="hidden" />)}
                <CartesianGrid strokeDasharray="3 4" vertical={false} stroke="#183e33" strokeOpacity={0.1} />
                <XAxis type="number" dataKey="t" domain={[t0, t1]} ticks={ticks} tickFormatter={hour} tick={{fontSize: 10, fill: '#5b7367'}} tickLine={false} axisLine={{stroke: '#c6d6cc'}} />
                <YAxis domain={[0, yMax ?? 'auto']} tick={{fontSize: 10, fill: '#5b7367'}} tickLine={false} axisLine={false} width={42} />
                <Tooltip content={renderTip} cursor={{stroke: '#183e33', strokeDasharray: '3 3'}} />
                {now > t0 && now < t1 && <ReferenceLine x={now} stroke="#183e33" strokeDasharray="2 3" label={{value: 'now', position: 'insideTopLeft', fontSize: 10, fill: '#183e33'}} />}
                <Area dataKey="v" type="monotone" fill="url(#fgFill)" stroke="none" isAnimationActive={false} />
                <Line dataKey="past" type="monotone" stroke="#183e33" strokeWidth={3} dot={false} connectNulls isAnimationActive={false} />
                <Line dataKey="future" type="monotone" stroke={line} strokeWidth={3} strokeDasharray={mode === 'forecast' ? '7 5' : undefined}
                  dot={({cx, cy, payload, index}) => (Number.isFinite(cx) && Number.isFinite(cy) && payload.future != null && (index % 4 === 0 || index === rows.length - 1)
                    ? <circle key={index} cx={cx} cy={cy} r={4.5} fill={colorOf(payload.v)} stroke="#fff" strokeWidth={1.6} /> : <g key={index} />)}
                  activeDot={{r: 6.5, stroke: '#fff', strokeWidth: 2}} connectNulls isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="fg-foot">
            <ul className="fg-key" aria-label="Colour key">{bands.map(b => <li key={b.label}><i style={{background: b.color}} />{b.label}</li>)}</ul>
            <div className="fg-chips">
              {mode === 'forecast' && <span>{future.length}/24 hours</span>}
              {mode === 'history' && <span>Recorded values</span>}
              {monitors > 0 && <span>{monitors} monitors</span>}
            </div>
          </div>
        </>
      ) : (
        <div className="fg-empty">
          {loading ? <span className="fg-spin" aria-label="Loading" /> : <span aria-hidden="true">📈</span>}
          <p>{loading ? 'Loading…' : mode === 'single' ? 'One reading so far. The chart appears with the next one.' : 'No readings to chart yet.'}</p>
        </div>
      )}
    </section>
  );
}
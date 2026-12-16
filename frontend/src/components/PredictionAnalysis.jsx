import React, { useEffect, useMemo, useState } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  Area,
  Line,
  CartesianGrid,
  XAxis,
  YAxis,
  Tooltip,
  ReferenceArea,
} from "recharts";
import {hasBands, bandsFor, bandColor, niceMax} from '../utils/pollutantBands';
import {
  LABELS,
  unitLabel,
  finite,
  predictionSeries,
  changeFromCurrent,
} from "../utils/predictionView";
import { ist, number } from "../utils/coreApi";
import "./PredictionAnalysis.css";
import {upcomingHours} from '../utils/forecastWindow';
import {RecordedHistory} from './StationBulletin';
import {unitText,matchedInput,readingDetails} from '../utils/readingTrust';

export default function PredictionAnalysis({ analysis, station }) {
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),60000);return()=>clearInterval(timer);},[]);
  const [pollutant, setPollutant] = useState("pm25"),
    [relative, setRelative] = useState(false),
    [horizon, setHorizon] = useState(6);
  const series = useMemo(
    () => upcomingHours(predictionSeries(analysis, pollutant, relative),now)
      .map(r=>({...r,hour:(Date.parse(r.time)-now)/3600000})),
    [analysis, pollutant, relative, now],
  );
  const current =
    analysis?.current_pollutants ?? station?.current_pollutants ?? {};
  const rows = upcomingHours(analysis?.chart ?? analysis?.forecast ?? [],now);
  const desired = now+horizon*3600000;
  const target = rows.filter(r=>Math.abs(Date.parse(r.target_time_utc??r.timestamp)-desired)<=3600000)
    .sort((a,b)=>Math.abs(Date.parse(a.target_time_utc??a.timestamp)-desired)-Math.abs(Date.parse(b.target_time_utc??b.timestamp)-desired))[0];
  const evidence = analysis?.evidence?.[pollutant];
  const count = series.filter((r) => finite(r.value)).length;
  const ranges = series.filter((r) => r.range).length;
  const isPoint = !!analysis?.evidence;
  const oldest = Math.max(
    ...Object.values(current)
      .filter((v) => finite(v?.value))
      .map((v) => v.age_hours_at_issue ?? v.age_hours)
      .filter(finite),
  );
  const unit = relative ? "%" : unitLabel(pollutant);
    // Colour: bands behind the line only for a concentration in ug/m3 with known CPCB limits.
  const coloured = !relative && hasBands(pollutant) && /µg|ug/i.test(String(unit));
  const dataMax = Math.max(0, ...series.flatMap(r => [r.value, Array.isArray(r.range) ? r.range[1] : null]).filter(Number.isFinite));
  const yMax = coloured ? niceMax(Math.max(dataMax * 1.25, bandsFor(pollutant, Infinity)[1]?.y1 ?? 0)) : undefined;
  const bands = coloured ? bandsFor(pollutant, yMax) : [];
  const peak = series.reduce((a, r) => (Number.isFinite(r.value) && (!a || r.value > a.value) ? r : a), null);
  const lineColor = coloured && peak ? bandColor(pollutant, peak.value) : 'var(--forest)';
  return (
    <section
      className="prediction-analysis"
      aria-label="Pollutant forecast"
    >
      <div className="pa-head">
        <h3>Estimated pollutant forecast</h3>
        <span>{isPoint ? "Map estimate" : "Station forecast"}</span>
      </div>
      <div className="pa-status">
        <span>{count}/24 forecast hours</span>
        <span>
          {isPoint
            ? `${evidence?.station_ids?.length ?? 0} supporting monitors`
            : finite(oldest)
              ? `Oldest displayed reading: ${number(oldest)} h`
              : "Reading age unavailable"}
        </span>
      </div>
      {analysis?.feature_origin_utc && (
        <p className="pa-note">
          Input calculation origin: {ist(analysis.feature_origin_utc)} IST
        </p>
      )}
      {analysis?.error && <p className="pa-notice">{analysis.error}</p>}
      <div className="pa-controls">
        <label>
          Pollutant
          <select
            value={pollutant}
            onChange={(e) => setPollutant(e.target.value)}
          >
            {Object.entries(LABELS).map(([p, l]) => (
              <option key={p} value={p}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label>
          Display
          <select
            value={relative ? "change" : "concentration"}
            onChange={(e) => setRelative(e.target.value === "change")}
          >
            <option value="concentration">Concentration</option>
            <option value="change">Change from current (%)</option>
          </select>
        </label>
      </div>
      {count > 0 ? (
        <>
          <div className="pa-chart-title">
            {LABELS[pollutant]} · {unit}
          </div>
          <ResponsiveContainer width="100%" height={190}>
            <ComposedChart
              data={series}
              margin={{ top: 10, right: 8, left: -18, bottom: 0 }}
            >
              <defs>
                <linearGradient id="paArea" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={lineColor} stopOpacity={0.55} />
                  <stop offset="100%" stopColor={lineColor} stopOpacity={0.04} />
                </linearGradient>
              </defs>
              {bands.map(b => <ReferenceArea key={b.label} y1={b.y1} y2={b.y2} fill={b.color} fillOpacity={0.16} stroke="none" ifOverflow="hidden" />)}
              <CartesianGrid strokeDasharray="3 4" vertical={false} />              <XAxis
                dataKey="hour"
                type="number"
                domain={[0,24]}
                ticks={[1, 6, 12, 18, 24]}
                tickFormatter={(v) => `+${v}h`}
                tick={{ fontSize: 10 }}
              />
              <YAxis
                tick={{ fontSize: 10 }}
                domain={relative ? ["auto", "auto"] : [0, coloured ? yMax : "auto"]}
              />
              <Tooltip
                labelFormatter={(v, payload) =>
                  `${ist(payload?.[0]?.payload?.time)} IST`
                }
                formatter={(v, key) => [
                  Array.isArray(v)
                    ? `${number(v[0])}–${number(v[1])}`
                    : number(v),
                  key === "range" ? "Estimated range" : unit,
                ]}
              />
              <Area
                dataKey="range"
                type="linear"
                fill="var(--sage)"
                fillOpacity={0.22}
                stroke="none"
                connectNulls={false}
              />
              <Area dataKey="value" type="monotone" fill="url(#paArea)" stroke="none" connectNulls={false} isAnimationActive={false} />
              <Line
                dataKey="value"
                type="monotone"
                stroke={lineColor}
                strokeWidth={3}
                dot={coloured ? ({cx, cy, payload, index}) => (Number.isFinite(cx) && Number.isFinite(cy) && index % 3 === 0
                  ? <circle key={index} cx={cx} cy={cy} r={4} fill={bandColor(pollutant, payload.value)} stroke="#fff" strokeWidth={1.5} /> : <g key={index} />) : false}
                activeDot={{ r: 6, stroke: "#fff", strokeWidth: 2 }}
                connectNulls={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
          {coloured && (
            <ul className="pa-bands" aria-label="Colour key">
              {bands.map(b => <li key={b.label}><i style={{ background: b.color }} />{b.label}</li>)}
            </ul>
          )}
        </>
      ) : station && analysis?.history ? (
        <RecordedHistory key={`${station.id}:${pollutant}`} history={analysis.history} initialParameter={pollutant} notice="No qualified prediction is available for this pollutant. Showing its recorded observations instead."/>
      ) : (
        <p className="pa-notice">
          {relative
            ? "Percentage change needs a positive, compatible current reading and a forecast."
            : "A forecast is not available for this pollutant yet."}
        </p>
      )}
      <p className="pa-note">
        {ranges
          ? "Shading shows the estimated range. Actual levels may fall outside it."
          : isPoint
            ? "An uncertainty range is not available for this location yet."
            : "An uncertainty range is not available yet."}
        {relative
          ? " Change is compared with the current reading."
          : ""}
      </p>
      {ranges>0&&target?.pollutants?.[pollutant]?.rolling_calibration?.status==='insufficient_matured_feedback'&&<p className="pa-note">Recent measurements are still being collected to check this range.</p>}
      <div className="pa-controls">
        <label>
          Compare
          <select
            value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}
          >
            {[1, 6, 12, 24].map((h) => (
              <option key={h} value={h}>
                About {h} hours ahead
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="pa-table">
        <table>
          <thead>
            <tr>
              <th>Pollutant</th>
              <th>{isPoint?'Spatial estimate':'Latest model input'}</th>
              <th>Forecast estimate</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(LABELS).map(([p, label]) => {
              const a = current[p],
                b = target?.pollutants?.[p],
                delta = changeFromCurrent(a, b);
              const input=matchedInput(a,station?.current_pollutants?.[p]);
              const detail=readingDetails(input,now);
              return (
                <tr key={p}>
                  <td>
                    {label}
                    <small>{unitLabel(p)}</small>
                  </td>
                  <td>{finite(a?.value)?<>{number(a.value,p==='co'?2:1)}<small>{unitText(a.unit)} · {isPoint?'Estimated':'Measured input'}</small><small>{ist(isPoint?analysis.feature_origin_utc:a.observed_at_utc)} IST</small>{!isPoint&&<details className="pa-input-details"><summary>Input source and completeness</summary><small>{detail.source}</small><small>{detail.freshness}</small><small>Sampling: {detail.sampling}</small></details>}</>:'See dated records below'}</td>
                  <td>{finite(b?.value)?<>{number(b.value,p==='co'?2:1)}<small>{unitText(b.unit)} · Estimated</small><small>Model: {b.model??'Route not supplied'}</small></>:'Forecast not issued'}</td>
                  <td
                    className={delta > 0 ? "pa-up" : delta < 0 ? "pa-down" : ""}
                  >
                    {finite(delta)
                      ? `${delta > 0 ? "+" : ""}${number(delta, p === "co" ? 2 : 1)}`
                      : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {target && (
        <p className="pa-note">
          Comparison target: {ist(target.target_time_utc ?? target.timestamp)}{" "}
          IST. Change uses the current displayed concentration.
        </p>
      )}
      <p className="pa-note">Forecast values are model estimates at the target time. Sampling completeness applies to the measured inputs, not to a prediction. Source, sampling coverage and observation times are listed in the reading details.</p>
    </section>
  );
}

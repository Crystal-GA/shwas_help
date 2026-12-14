/**
 * RightPanel.jsx
 * Attribution + station detail panel.
 * Slides in when a station or click-point is selected.
 *
 * Shows real API data only — never renders mock text as real.
 * On error: "Explanation is unavailable right now" + Retry button.
 */
import React, { useState, useEffect, useRef } from 'react';
import { getCategory } from '../utils/aqi';
import { describeAirMass } from '../utils/airMass';
import './RightPanel.css';
import './StationDetail.css';
import ForecastChart24 from './ForecastChart24';
import ForecastBars from './ForecastBars';
import PredictionAnalysis from './PredictionAnalysis';
import ExplainCard from './ExplainCard';
import PollutantBars from './PollutantsBars';
import ProviderReadings from './ProviderReadings';
import {StationBulletin, StationReadings, RecordedHistory} from './StationBulletin';
import {aqiDisplay, forecastNotice, retainedHistory, recordedSeries} from '../utils/availability';
import {pointReadings} from '../utils/readingTrust';
import PlaceSnapshot from './PlaceSnapshot';
// ── Compass helper ───────────────────────────────────────────────────
const COMPASS_LABELS = [
  'north', 'north-east', 'east', 'south-east',
  'south', 'south-west', 'west', 'north-west',
];
function compassWords(deg) {
  if (deg == null) return null;
  const idx = Math.round(((deg % 360) + 360) % 360 / 45) % 8;
  return COMPASS_LABELS[idx];
}

// ── Wind arrow icon (inline SVG, rotated to wind direction) ─────────
function WindArrowIcon({ deg }) {
  const rotate = (deg ?? 0) + 180; // Arrow points INTO wind
  return (
    <svg className="rp-wind-icon" width="20" height="20"
      viewBox="0 0 24 24" aria-hidden="true"
      style={{ transform: `rotate(${rotate}deg)` }}>
      <path d="M12 3 L12 21 M12 3 L7 10 M12 3 L17 10"
        stroke="var(--sage)" strokeWidth="2.2"
        strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </svg>
  );
}


// ── Source apportionment pill ────────────────────────────────────────
function Skeleton() {
  return (
    <div className="rp-skeleton" aria-busy="true" aria-label="Loading attribution">
      <span className="skeleton" style={{ width: '90%', height: 14, marginBottom: 8 }} />
      <span className="skeleton" style={{ width: '100%', height: 14, marginBottom: 8 }} />
      <span className="skeleton" style={{ width: '75%', height: 14, marginBottom: 20 }} />
      <span className="skeleton" style={{ width: 120, height: 12, marginBottom: 12 }} />
      <span className="skeleton" style={{ width: '60%', height: 12, marginBottom: 12 }} />
      <span className="skeleton" style={{ width: '50%', height: 12, marginBottom: 20 }} />
      {[1, 2, 3].map(i => (
        <span key={i} className="skeleton" style={{ width: '85%', height: 13, marginBottom: 8 }} />
      ))}
    </div>
  );
}

// ── Main exported panel ─────────────────────────────────────────────
export default function RightPanel({
  selectedStation,   // full station object (has pollutants) | null
  selectedContext,   // { name, lat, lon, aqi } — station or clicked point
  attribution,       // real API data | null
  loading,
  error,
  onRetry,
  forecast,
  forecastLoading,
  forecastOffset,
  analysis,
  referenceAqi,
}) {
  const isOpen = !!(selectedContext || loading || error);
  const [width,setWidth]=useState(380);
  const [collapsed,setCollapsed]=useState(false);
  const [techOpen,setTechOpen]=useState(false);
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),60000);return()=>clearInterval(timer);},[]);
  const dragRef=useRef(null);
  useEffect(()=>{setCollapsed(false);},[selectedContext?.lat,selectedContext?.lon,selectedStation?.id]);
  useEffect(()=>()=>{dragRef.current?.();},[]);
  function resize(event){
    event.preventDefault();
    dragRef.current?.();
    const start=event.clientX,initial=width;
    const move=e=>{
      setWidth(Math.max(300,Math.min(window.innerWidth*.65,initial+start-e.clientX)));
      window.dispatchEvent(new Event('resize'));
    };
    const stop=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',stop);dragRef.current=null;window.dispatchEvent(new Event('resize'));};
    dragRef.current=stop;window.addEventListener('pointermove',move);window.addEventListener('pointerup',stop);
  }

  const aqi = selectedContext?.aqi ?? null;
  const airPath = describeAirMass(attribution?.air_mass);
  const cat = getCategory(aqi);
  const name = selectedContext?.name ?? null;
  const reference=analysis?.display_reference;
  const record=selectedStation?aqiDisplay(selectedStation):reference?{
    value:reference.aqi,kind:reference.basis==='historical_station_reference'?'historical':'reference',
    label:'Nearby-station reference',
    as_of_utc:reference.recorded_at_utc,source_label:reference.reference_station.name,
    age_hours:(now-Date.parse(reference.recorded_at_utc))/3600000,
    description:`The location estimate is unavailable. Showing the recorded AQI from ${reference.reference_station.name}, ${reference.reference_station.distance_km} km away, as context only. It is not a measurement or model estimate at this location.`
  }:null;
  const futureAqi=(forecast??[]).filter(r=>Number.isFinite(r.aqi)&&Date.parse(r.timestamp)>now).length;
  const futurePollutants=(analysis?.chart??analysis?.forecast??[]).some(r=>Date.parse(r.target_time_utc??r.timestamp)>now&&Object.values(r.pollutants??{}).some(p=>Number.isFinite(p.value)));
  // Visual summary inputs. History falls back to retained station records when the API has none.
  const snapshotHistory = recordedSeries(analysis?.history ?? (selectedStation ? retainedHistory(selectedStation) : null), 'aqi');
  const rawPollutants = selectedStation?.display_pollutants ?? selectedStation?.current_pollutants ?? pointReadings(analysis);
  const snapshotPollutants = Object.fromEntries(Object.entries(rawPollutants ?? {}).map(([k, v]) => [k, typeof v === 'number' ? v : v?.value]));
  for (const k of ['pm25', 'pm10', 'no2', 'so2', 'o3']) if (!Number.isFinite(snapshotPollutants[k]) && Number.isFinite(selectedStation?.[k])) snapshotPollutants[k] = selectedStation[k];
  const fmtTime = iso => {
    try {
      return new Date(iso ?? now).toLocaleTimeString('en-IN', {
        hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata',
      });
    } catch { return ''; }
  };

  return (
    <aside className={`right-panel${isOpen ? ' right-panel--open' : ''}${collapsed?' right-panel--collapsed':''}`}
      style={{'--panel-width':`${width}px`}}
      aria-label="Air quality attribution">
      {isOpen && <div className="rp-controls">
        <button type="button" aria-label={collapsed?'Expand details panel':'Collapse details panel'} onClick={()=>{setCollapsed(v=>!v);setTimeout(()=>window.dispatchEvent(new Event('resize')),280);}}>{collapsed?'‹':'›'}</button>
        {!collapsed && <div role="separator" aria-label="Resize details panel" aria-orientation="vertical" tabIndex={0} onPointerDown={resize} onKeyDown={e=>{if(e.key==='ArrowLeft')setWidth(v=>Math.min(window.innerWidth*.65,v+30));if(e.key==='ArrowRight')setWidth(v=>Math.max(300,v-30));window.dispatchEvent(new Event('resize'));}}>⋮</div>}
      </div>}

      {/* Header */}
      <div className="rp-head">
        <div className="rp-head__main">
          <span className="rp-aqi-chip" style={{ '--aqi': cat.color }}>
            <b>{aqi ?? '—'}</b>
            <small>{aqi == null ? (selectedStation ? 'Record pending' : 'Pending') : cat.label}</small>
          </span>
          <div className="rp-head__text">
            <h2 className="rp-title">
              {record?.kind==='reference'?'Area reference':reference?'Nearby station reference':!selectedStation?'Estimated air quality':record?.kind==='historical'?'Recorded air quality':'Calculated station air quality'}
            </h2>
            {name && <div className="rp-subtitle">{name}</div>}
          </div>
        </div>
        {attribution?.fetched_at && (
          <span className="rp-updated">Checked {fmtTime(attribution.fetched_at)}</span>
        )}
      </div>

      <div className="rp-body">
        {selectedContext && (
          <PlaceSnapshot
            name={name}
            aqi={aqi}
            asOf={record?.as_of_utc ?? analysis?.current_aqi?.issue_time_utc}
            estimated={!selectedStation && !reference}
            forecast={forecast}
            history={snapshotHistory}
            pollutants={snapshotPollutants}
            wind={attribution?.wind}
            fires={attribution?.fires}
            loadingForecast={forecastLoading}
          />
        )}
        <details className="rp-tech" open={techOpen || !!error} onToggle={e => setTechOpen(e.currentTarget.open)}>
          <summary>Technical details and data sources</summary>
        {selectedStation && <StationBulletin station={selectedStation} referenceAqi={referenceAqi}/>}
        {!selectedStation&&record&&<StationBulletin station={{name,display_aqi:record}}/>}
        {!selectedStation&&reference&&analysis?.history&&<RecordedHistory history={analysis.history} notice={`Recorded observations at ${reference.reference_station.name}; not measurements at the clicked location.`}/>}

        {/* 24-hour forecast: always shown for any station or clicked point.
            When the model has no usable hours the chart says so itself. */}
        {selectedContext && (
          <ForecastChart24
            forecast={forecast}
            loading={forecastLoading}
            nowAqi={analysis?.current_aqi?.aqi ?? (selectedStation?.is_current_aqi ? aqi : null)}
            nowAsOf={analysis?.current_aqi?.issue_time_utc??selectedStation?.aqi_record?.issue_time_utc}
            issuedAt={analysis?.issued_at_utc}
            estimated={!selectedStation}
          />
        )}

        {/* Second view of the same live forecast: hourly bars */}
        {selectedContext && (
          <ForecastBars forecast={forecast} loading={forecastLoading}
            nowAqi={analysis?.current_aqi?.aqi ?? (selectedStation?.is_current_aqi ? aqi : null)} />
        )}

        {selectedStation && <RecordedHistory key={selectedStation.id} history={analysis?.history??retainedHistory(selectedStation)} notice={record?.kind==='reference'?`Area reference observations: ${record.source_label}.`:futureAqi<6?forecastNotice(analysis):'Station observations for comparison with the forecast.'}/>}

        {selectedContext && ((!selectedStation&&!reference) || futurePollutants) && (
          <PredictionAnalysis analysis={analysis} station={selectedStation}
          />
        )}
        {selectedStation && <StationReadings station={selectedStation}/>}
        {selectedStation && Object.keys(selectedStation.provider_readings || {}).length > 0 && <details className="prediction-analysis"><summary>Provider details and additional parameters</summary><ProviderReadings station={selectedStation} /></details>}

        {/* Station pollutant grid (only when the station has readings) */}
        {selectedStation && Number.isFinite(selectedStation.aqi) && (
          <>
            <PollutantBars aqi={selectedStation.aqi_record}/>
            <div className="rp-divider" />
          </>
        )}

        {/* Clicked point (no station): pollutants estimated from nearby stations */}
        {!selectedStation && selectedContext && !reference && (
          <>
            <StationReadings station={{estimated:true,display_pollutants:pointReadings(analysis)}}/>
            <PollutantBars aqi={analysis?.current_aqi} estimated/>
            <div className="rp-divider" />
          </>
        )}

        {/* Attribution: loading */}
        {loading && <Skeleton />}

        {/* Attribution: error */}
        {error && !loading && (
          <div className="rp-error" role="alert">
            <svg width="32" height="32" viewBox="0 0 24 24" fill="none"
              stroke="var(--border)" strokeWidth="1.5" strokeLinecap="round"
              style={{ marginBottom: 10 }}>
              <circle cx="12" cy="12" r="10" />
              <line x1="12" y1="8" x2="12" y2="12" />
              <line x1="12" y1="16" x2="12.01" y2="16" />
            </svg>
            <p className="rp-error__msg">Explanation is unavailable right now.</p>
            <button className="rp-retry" onClick={onRetry}>Try again</button>
          </div>
        )}

        {/* Attribution: data */}
        {attribution && !loading && !error && (
          <>
            {/* Plain-English explanation */}
            <ExplainCard text={attribution.explanation} aqi={aqi} />
            <div className="rp-divider" />

            {/* Wind row */}
            <div className="rp-row">
              <div className="rp-row__icon">
                <WindArrowIcon deg={attribution.wind?.direction_deg} />
              </div>
              <div className="rp-row__body">
                <div className="rp-row__label">Wind</div>
                {attribution.wind ? (
                  <div className="rp-row__val">
                    <strong>{attribution.wind.speed_mps?.toFixed(1)} m/s</strong>
                    {' '}from the{' '}
                    {compassWords(attribution.wind.direction_deg) ?? attribution.wind.compass}
                  </div>
                ) : (
                  <div className="rp-row__val rp-muted">No wind data</div>
                )}
              </div>
            </div>

            {/* Air path row (back-trajectory) */}
            {airPath && (
              <div className="rp-row">
                <div className="rp-row__icon">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
                    stroke="#1D5C8C" strokeWidth="2"
                    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <circle cx="5" cy="18" r="2" />
                    <circle cx="19" cy="6" r="2" />
                    <path d="M7 17c4-1 3-5 6-6s4-2 4-3" strokeDasharray="2 3" />
                  </svg>
                </div>
                <div className="rp-row__body">
                  <div className="rp-row__label">Where this air came from</div>
                  <div className="rp-row__val"><strong>{airPath.headline}</strong></div>
                  {airPath.detail && <div className="rp-row__sub">{airPath.detail}</div>}
                </div>
              </div>
            )}

            {/* Fires row */}
            {attribution.fires?.length > 0 && <div className="rp-row">
              <div className="rp-row__icon">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
                  stroke="var(--sage)" strokeWidth="2"
                  strokeLinecap="round" strokeLinejoin="round">
                  <path d="M8.5 14.5A3.5 3.5 0 0 0 12 18a3.5 3.5 0 0 0 3.5-3.5c0-2-1.5-4-3.5-7-2 3-3.5 5-3.5 7z" />
                  <path d="M12 11c0-2 1.5-3.5 3-5" />
                </svg>
              </div>
              <div className="rp-row__body">
                <div className="rp-row__label">Nearby heat detections</div>
                {attribution.fires?.length > 0 ? (
                  <>
                    <div className="rp-row__val">
                      <strong>{attribution.fires.length}</strong> detected nearby
                    </div>
                    <div className="rp-fires-list">
                      {attribution.fires.slice(0, 3).map((f, i) => (
                        <div key={i} className="rp-fire-item">
                          <span className="rp-fire-dot" />
                          <span>
                            {f.distance_km != null ? `${f.distance_km} km away` : 'Nearby'}
                            {f.frp_mw != null && ` · ${Number(f.frp_mw).toFixed(1)} MW`}
                          </span>
                          {f.upwind === true && <span className="rp-fire-tag">upwind</span>}
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <div className="rp-row__val rp-muted">{attribution.fires_status === 'available' ? 'No active fires detected nearby' : 'Fire feed unavailable'}</div>
                )}
              </div>
            </div>}

            {/* News */}
            {attribution.news?.length > 0 && (
              <>
                <div className="rp-divider" />
                <div className="rp-news">
                  <div className="rp-news__label section-label">Related news</div>
                  {attribution.news.slice(0, 3).map((item, i) => (
                    <a key={i} href={item.url} target="_blank" rel="noopener noreferrer"
                      className="rp-news-item">
                      <span className="rp-news-item__title">{item.title}</span>
                      {item.domain && (
                        <span className="rp-news-item__source">{item.domain}</span>
                      )}
                    </a>
                  ))}
                </div>
              </>
            )}
          </>
        )}
        </details>
      </div>
    </aside>
  );
}
    
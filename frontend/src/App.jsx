/**
 * App.jsx — root component
 *
 * Data strategy:
 *  - On mount: useLiveData handles checking backend and pulling real AQI data.
 *  - Refresh every 5 minutes.
 *  - Forecast: /api/forecast/{station_id}. Falls back to null (no mock chart).
 *  - Attribution: /api/attribution. Error state shown; never mock text.
 *  - All API keys live in the backend; frontend has none.
 */
import React, { useState, useCallback, useMemo, useEffect } from 'react';
import './index.css';
import './App.css';
import './components/ShwasMap.css';

import TopBar from './components/TopBar';
import LeftPanel, { Legend } from './components/LeftPanel';
import RightPanel from './components/RightPanel';
const WardPriorityBoard = React.lazy(() => import('./components/WardPriorityBoard'));
const ShwasMap = React.lazy(() => import('./components/ShwasMap'));
const LocalityReport = React.lazy(() => import('./components/LocalityReport'));
const CommunityReports = React.lazy(() => import('./components/CommunityReports'));
import { getCategory } from './utils/aqi';
import {citySummary} from './utils/readingTrust';
import { ptInFeature } from './utils/geo';
import { loadWardData } from './data/wardData';
import { useLiveData } from './hooks/useLiveData';
import { forecastCoordinate } from './utils/api';

const DEFAULT_LAYERS = {
  stations: true,
  heatmap: true,
  boundaries: true,
  population: false,
  slums: false,
  windFires: false,
  hotspots: false,
  sensors: false,
  wasteBurn: false,
};


// Which ward contains this point? Name comes from live /api/wards data.
async function placeNameAt(lat, lon, wardExposure) {
  try {
    const { geojson } = await loadWardData();
    const feat = geojson.features.find(f => ptInFeature(lon, lat, f)); // lon first
    const code = feat?.properties.wardCode;
    return wardExposure?.wards?.find(w => w.ward_id === code)?.ward_name ?? null;
  } catch {
    return null;
  }
}
// Align exposure with the ward AQI shown on the map: wards holding live
// stations use the measured value, the rest keep the backend estimate.
function reconcileExposure(wardExposure, wardAqi) {
  if (!wardExposure?.wards?.length || !wardAqi) return wardExposure;
  const byCategory = {};
  let total = 0;
  const wards = wardExposure.wards.map(w => {
    const aqi = wardAqi[w.ward_id]?.aqi ?? w.aqi;
    const pop = w.population ?? 0;
    const category = getCategory(aqi).label;
    byCategory[category] = (byCategory[category] ?? 0) + pop;
    total += pop;
    return { ...w, aqi, category };
  });
  return { ...wardExposure, wards, population_by_category: byCategory, total_population: total };
}

// Average AQI weighted by ward population (same basis as the exposure bar)
export default function App() {
  const [view, setView] = useState('map');
  const {
    readingChanges,
    situation,
    stations,
    wardAqi,
    wardExposure,
    hotspots,
    sensorSites,
    wasteBurning,
    featureStatus,
    allForecasts,
    forecastDetails,
    lastUpdated,
    dataSource,
    streamState,
    backendDown,
    loading,
    retry,
    attribution,
    attributionLoading,
    attributionError,
    fetchAttributionFor,
    fetchForecastFor,
    forecastLoadingId,
  } = useLiveData();

  // ── Layer toggles
  const [layers, setLayers] = useState(DEFAULT_LAYERS);

  // ── Station selection
  const [selectedStation, setSelectedStation] = useState(null);

  // ── Click-to-estimate
  const [clickEstimate, setClickEstimate] = useState(null);
  const [hintVisible, setHintVisible] = useState(true);

  // ── Time slider
  // The time slider was removed: the map always shows live readings.
  const forecastOffset = 0;

  // 24-hour forecast for a clicked map point (a point has no station)
  const [pointForecast, setPointForecast] = useState(null);
  const [pointAnalysis, setPointAnalysis] = useState(null);
  const [pointForecastLoading, setPointForecastLoading] = useState(false);
  useEffect(() => {
    if (!clickEstimate) { setPointAnalysis(null); setPointForecast(null); setPointForecastLoading(false); return undefined; }
    let alive = true;
    setPointForecast(null);
    setPointAnalysis(null);
    setPointForecastLoading(true);
    const { lat, lon } = clickEstimate;
    forecastCoordinate(lat, lon)
      .then(d => { if (alive) { setPointForecast(d?.forecast ?? null); setPointAnalysis(d); } })
      .catch(() => { if (alive) setPointForecast(null); })
      .finally(() => { if (alive) setPointForecastLoading(false); });
    return () => { alive = false; };
  }, [clickEstimate]);

  // Attribution request context for a station / a clicked point.
  // A clicked point has no pollutant readings, so it borrows the dominant
  // pollutant of the nearest station that does.
  const stationCtx = useCallback(st => ({
    station_id: st.id, lat: st.lat, lon: st.lon, aqi: st.aqi, name: st.name,
    dominantPollutant: st.aqi_record?.dominant_pollutants?.join(', ') || undefined,
  }), []);

  const pointCtx = useCallback(est => {
    return {
      lat: est.lat, lon: est.lon,
      aqi: est.estimated_aqi == null ? null : Math.round(est.estimated_aqi),
      name: est.place ? `${est.place}, Mumbai` : 'this location',
      dominantPollutant: est.current_aqi?.dominant_pollutants?.join(', ') || undefined,
    };
  }, []);

  const handleSelectStation = useCallback(async (station) => {
    setSelectedStation(station);
    setClickEstimate(null);
    // Lazy-load forecast if it wasn't captured in the initial pre-fetch
    await fetchAttributionFor(stationCtx(station));
  }, [fetchAttributionFor, stationCtx]);

  // Refresh the selected station and its forecast when the source snapshot refreshes.
  useEffect(() => {
    if (!selectedStation?.id) return;
    const latest = stations.find(s => s.id === selectedStation.id);
    if (latest) setSelectedStation(latest);
    fetchForecastFor(selectedStation.id,latest?.display_aqi?.reference_station_id);
  }, [stations, selectedStation?.id, fetchForecastFor]);

  const handleClickEstimate = useCallback(async (result) => {
    const place = await placeNameAt(result.lat, result.lon, wardExposure);
    const withPlace = { ...result, place };
    setClickEstimate(withPlace);
    setSelectedStation(null);
    setHintVisible(false);
    fetchAttributionFor(pointCtx(withPlace));
  }, [fetchAttributionFor, pointCtx, wardExposure]);

  const handleCloseEstimate = useCallback(() => {
    setClickEstimate(null);
  }, []);

  const handleRetryAttribution = useCallback(() => {
    if (selectedStation) {
      fetchAttributionFor(stationCtx(selectedStation));
    } else if (clickEstimate) {
      fetchAttributionFor(pointCtx(clickEstimate));
    }
  }, [selectedStation, clickEstimate, fetchAttributionFor, stationCtx, pointCtx]);

  const handleLayerChange = useCallback((key, val) =>
    setLayers(prev => ({ ...prev, [key]: val })), []);

  // ── Derived ───────────────────────────────────────────────────────
  const liveStations = stations.filter(s => s.is_current_aqi !== false && s.aqi != null && s.aqi >= 0);
  const exposure = useMemo(() => reconcileExposure(wardExposure, wardAqi), [wardExposure, wardAqi]);
  const overview=citySummary(stations,exposure,backendDown);
  const cAqi = overview.value;
  const overviewHistorical=overview.historical;
  const ranked=liveStations.length?liveStations:stations.filter(s=>Number.isFinite(s.aqi));
  const cleanest = ranked.length ? [...ranked].sort((a, b) => a.aqi - b.aqi)[0] : null;
  const worst = ranked.length ? [...ranked].sort((a, b) => b.aqi - a.aqi)[0] : null;


  const selectedContext = selectedStation
    ? { name: selectedStation.name, lat: selectedStation.lat, lon: selectedStation.lon, aqi: selectedStation.aqi }
    : clickEstimate
      ? { name: clickEstimate.place ? `${clickEstimate.place}, Mumbai` : null, lat: clickEstimate.lat, lon: clickEstimate.lon, aqi: clickEstimate.estimated_aqi == null ? null : Math.round(clickEstimate.estimated_aqi) }
      : null;

  // When backend is down, hide heatmap (it would only show interpolated mock values)
  const effectiveLayers = backendDown
    ? { ...layers, heatmap: false }
    : layers;

  const stationForecast = selectedStation ? (allForecasts || {})[selectedStation.id] : null;
  const forecast = selectedStation ? stationForecast : pointForecast;
  const forecastLoading = selectedStation
    ? forecastLoadingId === selectedStation.id && !stationForecast
    : pointForecastLoading;

  if (view === 'operations') return <div className="app"><TopBar lastUpdated={lastUpdated} dataSource={dataSource} streamState={streamState} view={view} onNavigate={setView}/><React.Suspense fallback={<main className="wpb"><div className="wpb-skeleton"/></main>}><WardPriorityBoard wards={exposure?.wards ?? []} stations={stations} lastUpdated={lastUpdated} loading={loading}/></React.Suspense></div>;

  if (view === 'community') return <div className="app"><TopBar lastUpdated={lastUpdated} dataSource={dataSource} streamState={streamState} view={view} onNavigate={setView}/><React.Suspense fallback={<main className="cr"><div className="cr-skel"/></main>}><CommunityReports wards={exposure?.wards ?? []}/></React.Suspense></div>;
  if (view === 'report') return (
    <div className="app">
      <TopBar lastUpdated={lastUpdated} dataSource={dataSource} streamState={streamState} view={view} onNavigate={setView} />
      <React.Suspense fallback={<main className="loc-report"><div className="loc-report__skeleton" /></main>}>
        <LocalityReport
          wards={exposure?.wards ?? []}
          populationByCategory={exposure?.population_by_category ?? {}}
          totalPopulation={exposure?.total_population ?? 0}
          lastUpdated={lastUpdated}
          loading={loading}
        />
      </React.Suspense>
    </div>
  );

  return (
    <div className="app">
      <TopBar lastUpdated={lastUpdated} dataSource={dataSource} streamState={streamState} view={view} onNavigate={setView} />

      {/* Backend-unreachable banner */}
      {backendDown && (
        <div className="backend-banner" role="alert" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '10px' }}>
          <span>Connection unavailable. Showing retained records with their original dates.</span>
          <button onClick={retry} style={{ padding: '2px 8px', borderRadius: '4px', border: '1px solid currentColor', background: 'transparent', color: 'inherit', cursor: 'pointer' }}>Retry</button>
        </div>
      )}

      <div className="app__body">
        {/* Left panel */}
        <LeftPanel
          readingChanges={readingChanges}
          situation={situation}
          backendDown={backendDown}
          loading={loading}
          layers={effectiveLayers}
          onLayerChange={handleLayerChange}
          cityAqi={cAqi}
          overviewHistorical={overviewHistorical}
          overview={overview}
          featureStatus={featureStatus}
          cleanest={cleanest}
          worst={worst}
          wardExposure={exposure}
          stations={stations}
          selectedStation={selectedStation}
          onSelectStation={handleSelectStation}
          forecast={forecast}
          forecastLoading={forecastLoading}
          clickEstimate={clickEstimate}
          onCloseEstimate={handleCloseEstimate}
          forecastOffset={forecastOffset}
        />

        {/* Map + overlays */}
        <main className="app__map" aria-label="Mumbai AQI map">
          <React.Suspense fallback={<div role="status">Loading map…</div>}>
          <ShwasMap
            wardAqi={wardAqi}
            layers={effectiveLayers}
            stationPoints={stations}
            selectedStation={selectedStation}
            onStationClick={props => {
              const full = stations.find(s => s.id === props.id) ?? props;
              handleSelectStation(full);
            }}
            onClickEstimate={handleClickEstimate}
            clickEstimate={clickEstimate}
            forecastOffset={forecastOffset}
            allForecasts={allForecasts}
            windData={clickEstimate ? null : attribution?.wind}
            firesData={clickEstimate ? null : attribution?.fires}
            airMass={clickEstimate ? null : attribution?.air_mass}
            hotspots={hotspots}
            sensorSites={sensorSites}
            wasteBurning={wasteBurning}
          />
          </React.Suspense>
          


          <Legend />

          {layers.population && (
            <div className="pop-legend">
              <div className="pop-legend-title">Population</div>
              <div className="pop-legend-bar" />
              <div className="pop-legend-labels"><span>Low</span><span>High</span></div>
            </div>
          )}



          <div className={`map-hint${hintVisible ? '' : ' hidden'}`} aria-hidden="true">
            Click anywhere on the map to estimate its air quality
          </div>
        </main>

        {/* Right panel — attribution + station detail */}
        <RightPanel
          referenceAqi={cAqi}
          analysis={selectedStation ? forecastDetails[selectedStation.id] : pointAnalysis}
          stations={stations}
          selectedStation={selectedStation}
          selectedContext={selectedContext}
          attribution={attribution}
          loading={attributionLoading}
          error={attributionError}
          onRetry={handleRetryAttribution}
          forecast={forecast}
          forecastLoading={forecastLoading}
          forecastOffset={forecastOffset}
        />
      </div>
    </div>
  );
}

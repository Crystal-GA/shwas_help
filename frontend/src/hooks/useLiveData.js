import { subscribeLive } from '../utils/liveStream';
import { useState, useEffect, useCallback, useRef } from 'react';
import {trackReadingChanges} from '../utils/livePriorities';
import {coreApi} from '../utils/coreApi';
import {
  fetchLiveStations, forecastStation, getAttributionFor,
  fetchWardExposure, fetchHotspots, fetchSensorSites, fetchWasteBurning, stationHistory,
} from '../utils/api';

import { loadWardData } from '../data/wardData';
import { computeWardAqi } from '../utils/geo';
import { wardMapSnapshot } from '../utils/presentation';

const REFRESH_MS = 60 * 1000;

export function useLiveData({includeHotspots = false, includeSensors = false, includeWasteChecks = false} = {}) {
  const layerFlags=useRef({includeHotspots,includeSensors,includeWasteChecks});
  const readingHistory=useRef(new Map()),refreshing=useRef(false);
  const layerRequests=useRef({}), layerRefreshed=useRef({});
  const forecastRequests=useRef(new Map()), forecastFetched=useRef(new Map());
  const attributionVersion=useRef(0);
  const [readingChanges,setReadingChanges]=useState(new Map());
  const [situation,setSituation]=useState(null);
  const [stations, setStations] = useState([]);
  const [wardAqi, setWardAqi] = useState({});
  const [wardExposure, setWardExposure] = useState(null);   // /api/wards summary
  const [hotspots, setHotspots] = useState(null);            // /api/analytics/hotspots (null = not loaded yet)
  const [sensorSites, setSensorSites] = useState([]);        // /api/recommendations/sensor-placement
  const [wasteBurning, setWasteBurning] = useState([]);
  const [allForecasts, setAllForecasts] = useState({});
  const [forecastDetails, setForecastDetails] = useState({});
  const [lastUpdated, setLastUpdated] = useState(null);
  const [backendDown, setBackendDown] = useState(false);
  const [dataSource, setDataSource] = useState(null);
  const [streamState, setStreamState] = useState('connecting');
  const [featureStatus,setFeatureStatus]=useState({sensors:{available:true},wasteBurn:{available:true}});
  const [loading, setLoading] = useState(true);

  // For attribution
  const [attribution, setAttribution] = useState(null);
  const [attributionLoading, setAttributionLoading] = useState(false);
  const [attributionError, setAttributionError] = useState(false);
  const [forecastLoadingId, setForecastLoadingId] = useState(null);
  const fetchLiveData = useCallback(async (isInitial = false) => {
    if(refreshing.current)return;
    refreshing.current=true;
    try {
      // The display adapter can retain dated records while the API is busy.
      const live = await fetchLiveStations();
      const valid = live;
      setDataSource({kind:live.source??'live',fetchedAt:new Date().toISOString(),capturedAt:live.capturedAt??null});
      readingHistory.current=trackReadingChanges(readingHistory.current,valid);
      setReadingChanges(readingHistory.current);
      setStations(valid);
      if(!valid.length){setWardAqi({});setWardExposure(null);setLastUpdated(null);}

      if (valid.length > 0) {

        // Prefer the authoritative ward exposure from the backend
        fetchWardExposure().then(wardData => {
          setWardExposure(wardData);
          // Build a wardId → { aqi, count, estimated } map for ShwasMap tooltips.
          // Wards containing live stations use the measured mean; others use
          // the backend GNN/IDW estimate.
          setWardAqi(wardMapSnapshot(wardData));
        }).catch(async () => {
          // Fallback to client-side centroid calculation if backend unreachable
          try {
            const { geojson } = await loadWardData();
            setWardAqi(computeWardAqi(geojson, valid));
          } catch (err) {
            console.error('Failed to compute ward AQI:', err);
          }
        });

        // Use the current time as the "last fetched" timestamp so the TopBar
        // always shows when the frontend last successfully refreshed from the backend,
        // not the (potentially stale) station reading time from the DB.
        setLastUpdated(live.map(s => s.updated_at).filter(Boolean).sort().at(-1) || null);
      }

      setBackendDown(live.source==='snapshot');
      coreApi('/situation').then(setSituation).catch(()=>{});

      // Hotspots depend on live readings, so they refresh every cycle
      // (the backend caches the grid scan for 30 min). Keep the last list on failure.
      if (layerFlags.current.includeHotspots) {
        fetchHotspots()
          .then(h => setHotspots(h ?? []))
          .catch(() => { });
      }

      if (layerFlags.current.includeWasteChecks && !layerRequests.current.wasteBurn && Date.now()-(layerRefreshed.current.wasteBurn??0)>=60000) {
        layerRequests.current.wasteBurn=true;
        fetchWasteBurning()
          .then(d => {layerRefreshed.current.wasteBurn=Date.now();setWasteBurning(d?.sites ?? []);setFeatureStatus(prev=>({...prev,wasteBurn:{available:true,count:d?.sites?.length??0,mappedSites:d?.sites?.filter(s=>s.kind==='mapped_waste_site').length??0,observations:d?.sites?.filter(s=>s.kind==='thermal_observation').length??0,source:d?.__source,thermal:d?.thermal_collection}}));})
          .catch(() => {setFeatureStatus(prev=>({...prev,wasteBurn:{...prev.wasteBurn,available:false,error:true}}));})
          .finally(()=>{layerRequests.current.wasteBurn=false;});
      }

      // Pre-fetch forecasts and sensor sites (initial only)
      // Sensor-site suggestions (initial only).
      // Forecasts are no longer pre-fetched: the chart loads one when you click a place.
      if (layerFlags.current.includeSensors && !layerRequests.current.sensors && Date.now()-(layerRefreshed.current.sensors??0)>=15*60000) {
        layerRequests.current.sensors=true;
        fetchSensorSites()
          .then(v => {layerRefreshed.current.sensors=Date.now();setSensorSites(v ?? []);setFeatureStatus(prev=>({...prev,sensors:{available:true,count:v?.length??0,source:v?.source,sourceTime:v?.sourceTime}}));})
          .catch(() => {setFeatureStatus(prev=>({...prev,sensors:{...prev.sensors,available:false,error:true}}));})
          .finally(()=>{layerRequests.current.sensors=false;});
      }
    } catch {
      setBackendDown(true);
      setStations(prev=>prev.map(s=>s.aqi==null?s:{...s,is_current_aqi:false,current_aqi_value:null,display_aqi:{...s.display_aqi,kind:'historical',label:'Saved station record',current_available:false,description:'The connection is unavailable. Showing the retained station record at its original observation date.'}}));
      // Keep last good real data, but set lastUpdated to null to trigger "No live data"
      setLastUpdated(null);
    } finally {
      refreshing.current=false;
      if (isInitial) setLoading(false);
    }
  }, []);

  // A layer toggle must not tear down/reopen the live stream or polling timer.
  useEffect(()=>{
    const previous=layerFlags.current;
    layerFlags.current={includeHotspots,includeSensors,includeWasteChecks};
    if((includeHotspots&&!previous.includeHotspots)||(includeSensors&&!previous.includeSensors)||(includeWasteChecks&&!previous.includeWasteChecks))fetchLiveData(false);
  },[includeHotspots,includeSensors,includeWasteChecks,fetchLiveData]);

  useEffect(() => {
    fetchLiveData(true);
    const interval = setInterval(() => { if (!document.hidden) fetchLiveData(false); }, REFRESH_MS);
    const onVisible = () => { if (!document.hidden) fetchLiveData(false); };
    document.addEventListener('visibilitychange', onVisible);
    // The backend pushes an event the moment a new batch lands; polling stays as a safety net.
    const unsubscribe = subscribeLive(() => fetchLiveData(false), setStreamState);
    return () => { clearInterval(interval); document.removeEventListener('visibilitychange', onVisible); unsubscribe(); };
  }, [fetchLiveData]);

  const retry = useCallback(() => {
    setLoading(true);
    fetchLiveData(false).finally(() => setLoading(false));
  }, [fetchLiveData]);

  const fetchAttributionFor = useCallback(async (ctx) => {
    if (!ctx) return;
    const version=++attributionVersion.current;
    if (!Number.isFinite(ctx.lat) || !Number.isFinite(ctx.lon)) {
      setAttribution({explanation:'The station’s location has not been verified. Dated station records are shown without substituting readings from another location.'});
      setAttributionError(false);setAttributionLoading(false);return;
    }
    setAttribution(null);
    setAttributionError(false);
    setAttributionLoading(true);

    try {
      const data = await getAttributionFor(ctx);
      if(version===attributionVersion.current)setAttribution({ ...data, fetched_at: new Date().toISOString() });
    } catch {
      if(version===attributionVersion.current)setAttributionError(true);
    } finally {
      if(version===attributionVersion.current)setAttributionLoading(false);
    }
  }, []);

  // Ward estimates finish asynchronously; refresh them without waiting a full minute.
  useEffect(() => {
    if (!wardExposure?.estimates_loading) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const data = await fetchWardExposure(controller.signal);
        if (!controller.signal.aborted) {
          setWardExposure(data);
          setWardAqi(wardMapSnapshot(data));
        }
      } catch { /* The normal refresh retries if the backend is unavailable. */ }
    }, 2000);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [wardExposure]);

  // Lazy-load forecast for a station when it's selected and not yet cached
  const fetchForecastFor = useCallback(async (stationId, referenceId) => {
    if (!stationId) return;
    const requestKey=`${stationId}:${referenceId??''}`;
    if(forecastRequests.current.has(requestKey))return;
    if(Date.now()-(forecastFetched.current.get(requestKey)??0)<60000)return;
    forecastRequests.current.set(requestKey,true);
    if(!referenceId)setForecastLoadingId(stationId);
    try {
      const historyRequest=stationHistory(referenceId??stationId);
      historyRequest.then(history=>setForecastDetails(prev=>({...prev,[stationId]:{...prev[stationId],history}})),()=>{});
      const predictionRequest=referenceId?Promise.resolve({forecast:[],reference_only:true}):forecastStation(stationId);
      const [prediction,records] = await Promise.allSettled([predictionRequest,historyRequest]);
      const data = prediction.status==='fulfilled' ? prediction.value : {error:'A qualified current forecast is unavailable. Latest recorded station data is shown instead.'};
      if(prediction.status==='fulfilled')forecastFetched.current.set(requestKey,Date.now());
      if(records.status==='fulfilled')data.history=records.value;
      else data.history_error=true;
      const fc = data.forecast ?? data.forecasts ?? (Array.isArray(data) ? data : null);
      if (fc) setAllForecasts(prev => ({ ...prev, [stationId]: fc }));
      else setAllForecasts(prev=>({...prev,[stationId]:null}));
      setForecastDetails(prev => ({...prev,[stationId]:{...data,history:data.history??prev[stationId]?.history}}));
    } catch {
      setAllForecasts(prev => ({...prev,[stationId]:null}));
      setForecastDetails(prev => ({...prev,[stationId]:{error:'Fresh inputs or model support are insufficient for a forecast at this station.'}}));
    } finally {
      forecastRequests.current.delete(requestKey);
      setForecastLoadingId(prev => (prev === stationId ? null : prev));
    }
  }, []);

  return {
    situation,
    readingChanges,
    stations,
    wardAqi,
    wardExposure,
    hotspots,
    sensorSites,
    featureStatus,
    wasteBurning,
    allForecasts,
    forecastDetails,
    lastUpdated,
    backendDown,
    loading,
    forecastLoadingId,
    retry,
    attribution,
    attributionLoading,
    attributionError,
    fetchAttributionFor,
    fetchForecastFor,
    dataSource,
    streamState,
  };
}

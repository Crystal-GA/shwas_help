"""Development-only geography ablation and withheld-monitor replay. No deployment writes."""

import argparse
import json
import sys
import copy
import math
from datetime import timedelta
from pathlib import Path
import numpy as np
import lightgbm as lgb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.monitoring_plan import build_plan, conditional_gain
from app.deployment import SelectedService
from app.expanded import START, TRAIN_END, DEV_END, DEV_GEO, FINAL_GEO, HOUR, spatial_features, ordinary_kriging, scores, clean, km
from app.services.inference import load
from app.services.spatial_evidence import initialize, audit, geography, BACKEND, FEATURE_NAMES


def paired_day_bootstrap(rows, actual, predictions, mask, repetitions=1000):
    """Resample whole dates, preserving within-day correlation across stations."""
    days=sorted({r[1].date() for r,ok in zip(rows,mask) if ok})
    rng=np.random.default_rng(42)
    pairs={}
    for a,b in [('kriging_gnn_average','gnn_distance'),('gnn_distance','ordinary_kriging'),('tree_geography','tree_base')]:
        totals=[]
        for day in days:
            selected=mask & np.array([r[1].date()==day for r in rows])
            delta=np.abs(predictions[a][selected]-actual[selected])-np.abs(predictions[b][selected]-actual[selected])
            totals.append((delta.sum(),len(delta)))
        if len(days)<2:continue
        values=[]
        for _ in range(repetitions):
            chosen=rng.integers(0,len(days),len(days))
            values.append(sum(totals[i][0] for i in chosen)/sum(totals[i][1] for i in chosen))
        pairs[a+'_minus_'+b]=dict(mae_difference=sum(t[0] for t in totals)/sum(t[1] for t in totals),
            descriptive_95pct_day_bootstrap=np.quantile(values,[.025,.975]).tolist(),days=len(days),
            interpretation='Negative favors first model; development-only descriptive interval, not a corrected significance test or new final evaluation.')
    return pairs


def development():
    geography.refresh()
    missing = [k for k in ('water', 'restricted', 'receptors', 'emissions')
               if not geography.layers[k]]
    if missing:
        result = dict(status='blocked_missing_features', missing_layers=missing,
                      models_promoted=0, reason='No comparison with empty or invented geographic inputs.')
        audit('spatial_development', result)
        return result
    print('Loading measured development history', flush=True)
    data = load(history_start=START, include_weather=False)
    service = SelectedService(BACKEND)
    service.artifact()
    train = sorted(set(data.spatial) - set(FINAL_GEO) - set(DEV_GEO))
    geo = {s: geography.features(*data.coords[s]) for s in data.coords}
    reports = []
    additional = sorted(train, key=lambda s:data.coords[s][0])[::max(1,len(train)//6)][:6]
    targets_all = list(DEV_GEO) + additional
    # Extra monitored locations are robustness probes, not unseen stations for
    # the frozen production GNN/variogram, which have previously seen them.
    donors = sorted(set(train) - set(additional))
    print('Development targets: '+str(targets_all)+'; final holdouts excluded', flush=True)
    for pollutant in ('pm25', 'pm10'):
        sets = []
        for begin, end, targets in [(START, TRAIN_END, donors), (TRAIN_END + HOUR, DEV_END, targets_all)]:
            rows = []
            step = 6 if end==TRAIN_END else 1
            for t in (begin + i * step * HOUR for i in range(int((end - begin) / (step * HOUR)) + 1)):
                for sid in targets:
                    actual = data.value(sid, pollutant, t)
                    if not np.isfinite(actual) or sid not in data.coords:
                        continue
                    query = spatial_features(data, data.coords[sid], pollutant, t, [
                                             s for s in donors if s != sid])
                    if query is None:
                        continue
                    rows.append((sid, t, float(actual), query))
            sets.append(rows)
        fit, dev = sets
        if len(fit) < 200 or len(dev) < 20:
            reports.append(dict(pollutant=pollutant, status='insufficient_cases',
                           train_n=len(fit), development_n=len(dev)))
            continue
        y = np.array([r[2] - r[3]['idw'] for r in fit])
        base_fit = np.array([r[3]['x'] for r in fit])
        base_dev = np.array([r[3]['x'] for r in dev])
        geo_fit = np.array([geo[r[0]] for r in fit])
        geo_dev = np.array([geo[r[0]] for r in dev])
        actual = np.array([r[2] for r in dev])
        base = np.array([r[3]['idw'] for r in dev])
        predictions = {'idw':base}
        for label, x, xx in [('tree_base', base_fit, base_dev), ('tree_geography', np.c_[base_fit, geo_fit], np.c_[base_dev, geo_dev])]:
            model = lgb.LGBMRegressor(n_estimators=100, num_leaves=15, min_child_samples=30,
                                      learning_rate=.04, random_state=42, n_jobs=2, verbosity=-1)
            model.fit(x, y)
            prediction = np.maximum(0, base + model.predict(xx))
            predictions[label] = prediction
        params = service.bundle['spatial']['variograms'].get(pollutant)
        if params is not None:
            predicted = [ordinary_kriging(data, data.coords[r[0]], r[3], params) for r in dev]
            predictions['ordinary_kriging'] = np.asarray(predicted)
        print('Evaluating frozen GNN on '+str(len(dev))+' '+pollutant+' cases',flush=True)
        proxy=copy.copy(data)
        proxy.origin=DEV_END+HOUR
        gnn=[]
        production_tree=[]
        for i,r in enumerate(dev):
            out,_=service.spatial_predictions(proxy,data.coords[r[0]],pollutant,r[1],donors,explain=False)
            gnn.append(out.get('gnn_distance',np.nan))
            production_tree.append(out.get('spatial_tree',np.nan))
        predictions['gnn_distance']=np.asarray(gnn)
        if np.isfinite(production_tree).any():
            predictions['production_tree']=np.asarray(production_tree)
        predictions['kriging_gnn_average']=(predictions['gnn_distance']+predictions['ordinary_kriging'])/2
        matched=np.logical_and.reduce([np.isfinite(v) for v in predictions.values()])
        metrics={m:scores(actual[matched],v[matched]) for m,v in predictions.items()}
        station_metrics={}
        for sid in targets_all:
            mask=matched & np.array([r[0]==sid for r in dev])
            if mask.any():
                station_metrics[str(sid)]=dict(n=int(mask.sum()),station=data.stations[sid]['name'],
                    role='strict_unseen_development' if sid in DEV_GEO else 'previously_seen_robustness_probe',
                    metrics={m:scores(actual[mask],v[mask]) for m,v in predictions.items()})
        strict=matched & np.array([r[0] in DEV_GEO for r in dev])
        strict_metrics={m:scores(actual[strict],v[strict]) for m,v in predictions.items()}
        daily={}
        for day in sorted({r[1].date() for r in dev}):
            mask=matched & np.array([r[1].date()==day for r in dev])
            if mask.any():daily[str(day)]={m:scores(actual[mask],v[mask]) for m,v in predictions.items()}
        reports.append(dict(pollutant=pollutant, unit='ug/m3', train_n=len(fit), development_n=len(dev),
                       matched_n=int(matched.sum()),strict_unseen_metrics=strict_metrics,per_station=station_metrics,per_day=daily,
                       production_tree_available=bool(np.isfinite(production_tree).any()),
                       strict_paired_comparison=paired_day_bootstrap(dev,actual,predictions,strict),
                       metrics=metrics, geo_improves_base=metrics['tree_geography']['mae'] < metrics['tree_base']['mae']))
    result = dict(status='development_only', training_end_utc=TRAIN_END, development_end_utc=DEV_END, development_station_ids=list(DEV_GEO),additional_seen_station_ids=additional, untouched_final_station_ids=list(FINAL_GEO), target_history_features=False, sampling_hours=1,training_sampling_hours=6, seed=42, results=reports, models_promoted=0, geographic_feature_names=FEATURE_NAMES,
                  geographic_snapshot_ids=[s['id'] for s in geography.snapshots], policy='Matched complete cases; hourly development targets. Strict unseen scores separately exclude previously seen robustness probes. Frozen production GNN and covariance not retrained; new residual trees exclude all nine targets. Present-day OSM is retrospective sensitivity, not historical publication-verified evidence. Final holdouts untouched; no model promotion.')
    audit('spatial_development', result)
    return clean(result)


def replay():
    data = load(history_start=TRAIN_END, include_weather=False)
    service = SelectedService(BACKEND)
    service.artifact()
    donors = sorted(set(data.spatial) - set(FINAL_GEO) - set(DEV_GEO))
    geography.refresh()
    reports = []
    candidates = sorted(donors,key=lambda s:data.coords[s][0])[::max(1,len(donors)//6)][:6]
    donors = sorted(set(donors)-set(candidates))
    for p in ('pm25', 'pm10'):
        params = service.bundle['spatial']['variograms'].get(p)
        if params is None:
            continue
        for candidate in candidates:
            changes = []
            absolute_changes=[]
            expected = []
            others = [s for s in DEV_GEO if s in data.coords]
            for i in range(int((DEV_END - TRAIN_END) / (3 * HOUR))):
                t = TRAIN_END + (i + 1) * 3 * HOUR
                if not all(np.isfinite(data.value(s,p,t)) for s in candidates):
                    continue
                # Reveal only the candidate's actual contemporaneous observation.
                cv = data.value(candidate, p, t)
                if not np.isfinite(cv):
                    continue
                for target in others:
                    actual = data.value(target, p, t)
                    if not np.isfinite(actual):
                        continue
                    before = spatial_features(data, data.coords[target], p, t, donors)
                    after = spatial_features(data, data.coords[target], p, t, donors + [candidate])
                    if before is None or after is None:
                        continue
                    b = ordinary_kriging(data, data.coords[target], before, params)
                    a = ordinary_kriging(data, data.coords[target], after, params)
                    changes.append((b - actual)**2 - (a - actual)**2)
                    absolute_changes.append(abs(b-actual)-abs(a-actual))
                    expected.append(float(conditional_gain([data.coords[target]], [
                                    data.coords[s] for s in before['donors']], [data.coords[candidate]], params)[0]) if candidate in after['donors'] else 0.)
            reports.append(dict(pollutant=p, station_id=candidate, measured_cases=len(changes), mean_measured_squared_error_reduction=float(
                np.mean(changes)) if changes else None, mean_measured_absolute_error_reduction=float(np.mean(absolute_changes)) if changes else None,
                mean_expected_variance_reduction=float(np.mean(expected)) if expected else None,
                nearest_existing_km=min(km(data.coords[candidate],data.coords[s]) for s in donors),
                receptors_1km=geography.point(*data.coords[candidate])['receptors_1km']))
    from scipy.stats import spearmanr
    ranking=[]
    for p in ('pm25','pm10'):
        rows=[r for r in reports if r['pollutant']==p and r['measured_cases']]
        if not rows:continue
        methods={
            'conditional_variance':lambda r:r['mean_expected_variance_reduction'],
            'distance_gap':lambda r:r['nearest_existing_km'],
            'gap_receptors':lambda r:r['nearest_existing_km']*math.log1p(r['receptors_1km']),
        }
        for method,key in methods.items():
            selected=max(rows,key=key)
            x=[key(r) for r in rows]; y=[r['mean_measured_absolute_error_reduction'] for r in rows]
            correlation=float(spearmanr(x,y).statistic) if len(set(x))>1 and len(set(y))>1 else None
            ranking.append(dict(pollutant=p,method=method,candidates=len(rows),selected_station_id=selected['station_id'],
                selected_mae_reduction=selected['mean_measured_absolute_error_reduction'],rank_correlation=correlation,
                selection_regret=max(y)-selected['mean_measured_absolute_error_reduction']))
    result = dict(status='retrospective_development_replay', results=reports,
                  ranking_comparison=ranking,ranking_validated=False,sampling_hours=3,
                  candidate_station_ids=candidates,evaluation_target_ids=list(DEV_GEO),final_holdouts_excluded=list(FINAL_GEO),
                  policy='Six candidate monitors withheld from background donors and revealed one at a time, against the same three receiving stations on common candidate-available hours. Expected gain is zero when the serving nearest-eight rule would not use a candidate. Frozen covariance; compare variance, distance and receptor rankings. Reused development data; no independent guarantee or promotion. Negative gains retained.')
    audit('sensor_replay', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', choices=['development', 'replay', 'planning', 'reliability', 'all'])
    args = parser.parse_args()
    initialize()
    if args.task in ('reliability','all'):
        from app.services.reliability import diagnostic_report
        result=diagnostic_report()
        audit('uncertainty_calibration',result)
        print(json.dumps(clean(result),default=str),flush=True)
    if args.task in ('development', 'all'):
        print(json.dumps(development(), default=str), flush=True)
    if args.task in ('replay', 'all'):
        print(json.dumps(replay(), default=str), flush=True)
    if args.task in ('planning', 'all'):
        result = build_plan(SelectedService(BACKEND))
        audit('planning', result)
        print(json.dumps(result, default=str), flush=True)

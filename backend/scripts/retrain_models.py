"""Weekly rolling-origin maintenance trials. Promote only validated components."""
import argparse
import copy
import hashlib
import json
import os
import pickle
import sys
from datetime import timedelta
from pathlib import Path
import numpy as np
import torch
import lightgbm as lgb

BACKEND=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BACKEND))
from app.expanded import START,HOUR,POLS,DEV_GEO,FINAL_GEO,make_dataset,tree_matrix,neural_inputs,predict_sequence,predict_trees,clean
from app.comparison_models import spatial_item,spatial_inputs
from app.core_models import predict_batches,finite_quantile
from app.services.inference import load
from app.services.spatial_evidence import audit
from app.database.connection import connect


def improves(actual,incumbent,candidate,min_n=100):
    valid=np.isfinite(actual)&np.isfinite(incumbent)&np.isfinite(candidate)
    if valid.sum()<min_n:return dict(accepted=False,n=int(valid.sum()),reason='insufficient_matched_validation')
    y,a,b=actual[valid],incumbent[valid],candidate[valid]
    mae=lambda p:float(np.mean(abs(y-p)))
    rmse=lambda p:float(np.sqrt(np.mean((y-p)**2)))
    old,new=mae(a),mae(b)
    return dict(accepted=new<.98*old and rmse(b)<=rmse(a),n=len(y),incumbent_mae=old,candidate_mae=new,
                incumbent_rmse=rmse(a),candidate_rmse=rmse(b),reason='2pct_MAE_gain_and_no_RMSE_regression')


def fine_tune(model,inputs,y,validation,epochs=8):
    model=copy.deepcopy(model)
    torch.manual_seed(42)
    optimizer=torch.optim.AdamW(model.parameters(),lr=2e-4,weight_decay=1e-3)
    best=None;best_loss=float('inf');stale=0
    xx,yy=validation
    for epoch in range(epochs):
        model.train()
        for indices in np.array_split(np.random.default_rng(42+epoch).permutation(len(y)),max(1,int(np.ceil(len(y)/128)))):
            actual=torch.as_tensor(y[indices],dtype=torch.float32)
            valid=torch.isfinite(actual)
            if not valid.any():continue
            output=model(*[torch.as_tensor(v[indices],dtype=torch.float32) for v in inputs])
            loss=torch.nn.functional.smooth_l1_loss(output[valid],actual[valid])
            optimizer.zero_grad();loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),1.);optimizer.step()
        predicted=predict_batches(model,xx)
        mask=np.isfinite(yy)
        score=float(np.mean(abs(predicted[mask]-yy[mask]))) if mask.any() else float('inf')
        if score<best_loss:
            best_loss=score;best=copy.deepcopy(model.state_dict());stale=0
        else:stale+=1
        if stale>=3:break
    if best is not None:model.load_state_dict(best)
    model.eval()
    return model


def times(a,b,step):
    return [a+i*step*HOUR for i in range(max(0,int((b-a)/(step*HOUR))+1))]


def run(force=False):
    torch.set_num_threads(2)
    with connect() as lease:
        with lease.cursor() as c:
            c.execute("SELECT GET_LOCK('shwas_v2_model_maintenance',0) acquired")
            if c.fetchone()['acquired']!=1:return dict(status='already_running')
            c.execute("SELECT completed_at_utc FROM spatial_evidence_audits WHERE kind='model_retraining' ORDER BY id DESC LIMIT 1")
            previous=c.fetchone()
        from app.expanded import utcnow
        if previous and not force and (utcnow()-previous['completed_at_utc']).total_seconds()<7*86400:
            return dict(status='not_due')
        try:return experiment()
        except Exception as error:
            audit('model_retraining',dict(status='failed',error_type=type(error).__name__,models_promoted=0))
            raise
        finally:
            with lease.cursor() as c:c.execute("SELECT RELEASE_LOCK('shwas_v2_model_maintenance')")


def experiment():
    if (BACKEND/'models/challenger.pkl').exists():
        return dict(status='pending_forward_challenger',models_promoted=0)
    path=BACKEND/'models/production.pkl'
    original=path.read_bytes();sha=hashlib.sha256(original).hexdigest()
    if path.with_suffix('.sha256').read_text().strip()!=sha:raise RuntimeError('Production checksum mismatch')
    saved=pickle.loads(original);candidate=pickle.loads(original)
    from app.expanded import utcnow
    data=load(history_start=START,include_weather=True,weather_history_start=utcnow()-timedelta(days=21))
    latest=max((max(v) for v in data.hist.values() if v),default=START)
    # Exclude the most recent incomplete day. Seven validation days, then six
    # separate calibration days. All training labels finish before validation.
    end=latest-timedelta(days=1);cal_start=end-timedelta(days=6)
    val_start=cal_start-timedelta(days=7);train_end=val_start-24*HOUR
    stations=sorted(set(data.temporal)-set(DEV_GEO)-set(FINAL_GEO))
    print('Building chronological maintenance datasets',flush=True)
    datasets=[make_dataset(data,times(a,b,step),stations,stop) for a,b,step,stop in
              [(START+48*HOUR,train_end-24*HOUR,12,train_end),
               (val_start,cal_start-24*HOUR,6,cal_start-HOUR),
               (cal_start,end-24*HOUR,6,end)]]
    train,val,cal=datasets
    report=dict(status='evaluated',training_labels_end_utc=train_end,validation_start_utc=val_start,
                calibration_start_utc=cal_start,calibration_labels_end_utc=end,input_sha256=data.sha,
                incumbent_sha256=sha,temporal=[],spatial=[],models_promoted=0,
                policy='Rolling operational development comparison, not a new independent final test. Fixed architecture, early stopping and disjoint label windows. Final spatial holdouts excluded. Tree replacements must pass every horizon against incumbent and persistence; GNN must pass both particulate targets. Changed intervals recalibrated on separate dates; one rollback checkpoint retained.')
    promoted=[]
    x,_=tree_matrix(train,'core');vx,_=tree_matrix(val,'core')
    for j,p in enumerate(POLS):
        model=saved['bundle']['trees'].get('core',{}).get(p)
        if model is None:continue
        y=train['y'][:,:,j].reshape(-1);mask=np.isfinite(y)
        if mask.sum()<500:continue
        params=dict(n_jobs=2,verbosity=-1,random_state=42,n_estimators=150,
                    num_leaves=15,min_child_samples=30,learning_rate=.04,reg_lambda=1.)
        challenger=lgb.LGBMRegressor(**params);challenger.fit(x[mask],y[mask])
        pred=np.maximum(0,challenger.predict(vx)).reshape(-1,24)
        inc=np.maximum(0,model.predict(vx)).reshape(-1,24)
        persistence=np.repeat(val['seq'][:,-1,j,None],24,axis=1)
        horizons=[]
        for h in range(24):
            result=improves(val['y'][:,h,j],inc[:,h],pred[:,h])
            result.update(horizon=h+1,persistence=improves(val['y'][:,h,j],persistence[:,h],pred[:,h]))
            horizons.append(result)
        report['temporal'].append(dict(model='tree_core',pollutant=p,horizons=horizons))
        if all(r['accepted'] and r['persistence']['accepted'] for r in horizons):
            cx,_=tree_matrix(cal,'core');cp=np.maximum(0,challenger.predict(cx)).reshape(-1,24)
            specs={}
            for h in range(24):
                err=abs(cal['y'][:,h,j]-cp[:,h]);n=int(np.isfinite(err).sum())
                radius=finite_quantile(err,.1)
                if n<100 or radius is None:break
                specs[h+1]=dict(radius90=radius,n=n,status='rolling_model_matched_calibration',coverage_guaranteed=False)
            if len(specs)==24:
                candidate['bundle']['trees']['core'][p]=challenger
                for h,spec in specs.items():candidate['model_intervals'][f'{p}|{h}|tree_core']=spec
                promoted.append('tree_core:'+p)
        print('Tree trial '+p,flush=True)
    sequence=copy.deepcopy(saved['bundle']['sequence'])
    state=sequence['state']
    tx=neural_inputs(train,state);vxx=neural_inputs(val,state)
    y=state['y'].target(train['y'].reshape(len(train['meta']),-1))
    vy=state['y'].target(val['y'].reshape(len(val['meta']),-1))
    sequence['model']=fine_tune(sequence['model'],tx,y,(vxx,vy))
    inc=predict_sequence(saved['bundle']['sequence'],val);pred=predict_sequence(sequence,val)
    weather_models=saved['bundle']['trees'].get('weather',{})
    weather_base=predict_trees(weather_models,val,'weather')
    sequence_gates=[]
    sequence_specs={}
    cal_seq=predict_sequence(sequence,cal)
    cal_weather=predict_trees(weather_models,cal,'weather')
    weather_coverage=float(np.isfinite(val['weather']).all(axis=2).mean())
    graph_specs={}
    graph_checks=[]
    for j,p in enumerate(POLS):
        report['temporal'].append(dict(model='bigru',pollutant=p,horizons=[dict(horizon=h+1,**improves(val['y'][:,h,j],inc[:,h,j],pred[:,h,j])) for h in range(24)]))
        for h in range(24):
            for model,old,new,calibrated in [('bigru',inc[:,h,j],pred[:,h,j],cal_seq[:,h,j]),
                ('tree_bigru_blend',(weather_base[:,h,j]+inc[:,h,j])/2,(weather_base[:,h,j]+pred[:,h,j])/2,(cal_weather[:,h,j]+cal_seq[:,h,j])/2)]:
                if model not in saved['rankings'].get((p,h+1),[]):continue
                check=improves(val['y'][:,h,j],old,new)
                errors=abs(cal['y'][:,h,j]-calibrated);n=int(np.isfinite(errors).sum());radius=finite_quantile(errors,.1)
                sequence_gates.append(check['accepted'] and n>=100 and radius is not None)
                sequence_specs[f'{p}|{h+1}|{model}']=dict(radius90=radius,n=n,status='rolling_model_matched_calibration',coverage_guaranteed=False)
    sequence_ready=bool(sequence_gates) and all(sequence_gates) and weather_coverage>=.8
    report['sequence_promotion_gate']=dict(passed=sequence_ready,routes_checked=len(sequence_gates),verified_validation_weather_fraction=weather_coverage,
        policy='All affected direct and blend/fallback routes must improve, have separate calibration and at least 80% publication-checked validation weather coverage.')
    if sequence_ready:
        candidate['bundle']['sequence']=sequence
        candidate['model_intervals'].update(sequence_specs)
        promoted.append('bigru_and_blend_components')
    print('BiGRU trial completed',flush=True)
    # Mask every query's history; train only allowed donor/target locations.
    graph_data=copy.copy(data)
    from app.expanded import WEATHER_NAMES
    graph_data.weather_vector=lambda *a,**k:[np.nan]*len(WEATHER_NAMES)
    spatial=[]
    for a,b,targets in [(train_end-14*24*HOUR,train_end,stations),(val_start,cal_start-HOUR,list(DEV_GEO)),(cal_start,end,stations)]:
        items=[item for t in times(a,b,12) for s in targets if s in data.coords
               for item in [spatial_item(graph_data,s,t)] if item is not None]
        spatial.append({k:np.asarray([r[k] for r in items],np.float32) for k in ('nodes','query','distance','wind','anchor','y')})
    incumbent=saved['compared']['spatial']['distance'];state=incumbent['state']
    xx=[spatial_inputs(ds,state,'distance') for ds in spatial]
    yy=[state['y'].target(ds['y']) for ds in spatial]
    graph=fine_tune(incumbent['model'],xx[0],yy[0],(xx[1],yy[1]))
    old=state['y'].restore(predict_batches(incumbent['model'],xx[1]));new=state['y'].restore(predict_batches(graph,xx[1]))
    for j,p in enumerate(POLS):
        if p not in ('pm25','pm10'):continue
        result=improves(spatial[1]['y'][:,j],old[:,j],new[:,j],30)
        calibrated=state['y'].restore(predict_batches(graph,xx[2]))[:,j]
        radius=finite_quantile(abs(spatial[2]['y'][:,j]-calibrated),.1)
        report['spatial'].append(dict(model='gnn_distance',pollutant=p,**result,calibration_radius90=radius))
        n=int(np.isfinite(spatial[2]['y'][:,j]).sum())
        graph_checks.append(result['accepted'] and n>=100 and radius is not None)
        graph_specs[p]=dict(radius90=radius,n=n,status='rolling_model_matched_spatial_calibration',coverage_guaranteed=False)
    if len(graph_checks)==2 and all(graph_checks):
        candidate['compared']['spatial']['distance']['model']=graph
        candidate['compared']['spatial']['distance']['pollutant_only_query']=True
        candidate['bundle']['spatial_intervals'].update(graph_specs)
        promoted.append('gnn_distance:pm25_pm10')
    if promoted:
        if hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise RuntimeError('Incumbent changed during trial')
        from app.services.controlled_learning import stage_candidate
        report['shadow_trial']=stage_candidate(BACKEND,saved,candidate,sha,promoted)
    report['recommendation']='Development improvements can stage one private challenger only. Serving weights remain unchanged until paired prospective evidence passes every changed temporal route. Spatial promotion requires independent geographic acceptance.'
    report['graph_feature_policy']='Distance graph trial uses missing weather channels; any promoted graph keeps these channels masked at serving for feature parity.'
    audit('model_retraining',report)
    return clean(report)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--force',action='store_true')
    args=parser.parse_args();print(json.dumps(run(args.force),default=str),flush=True)

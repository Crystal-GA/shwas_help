"""Bounded, reproducible historical architecture comparison; never deploys a model.

PM2.5 six-hour forecasts only. Time splits are frozen before fitting. This is a
small retrospective experiment, not independent prospective or all-season evidence.
Run from backend: .venv/Scripts/python -B scripts/review_architectures.py
"""
import argparse
import copy
import hashlib
import json
import math
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
import torch
from torch import nn
from app.expanded import HOUR, km
from app.services.inference import load

TRAIN_END=datetime(2026,11,20,18,30)
DEV_END=datetime(2026,11,23,18,30)
TEST_END=datetime(2026,11,27,18,30)


class Sequence(nn.Module):
    def __init__(self,kind):
        super().__init__();self.kind=kind
        if kind=='dnn_attention':
            self.net=nn.Linear(2,16);self.attention=nn.Linear(16,1);size=16
        elif kind=='transformer':
            self.net=nn.Linear(2,16)
            self.position=nn.Parameter(torch.zeros(1,24,16))
            self.encoder=nn.TransformerEncoder(nn.TransformerEncoderLayer(16,2,32,dropout=0,batch_first=True),1)
            size=16
        elif kind.startswith('masked_donor_gnn'):
            self.net=nn.Sequential(nn.Linear(3,16),nn.Tanh(),nn.Linear(16,16))
            size=17
        else:
            cls=nn.LSTM if kind=='lstm' else nn.GRU
            self.net=cls(2,16,batch_first=True,bidirectional=kind=='bigru')
            size=32 if kind=='bigru' else 16
        self.head=nn.Linear(size,1)

    def forward(self,x,nodes):
        if self.kind=='dnn_attention':
            h=torch.tanh(self.net(x));h=(h*torch.softmax(self.attention(h),dim=1)).sum(1)
        elif self.kind=='transformer':
            h=self.encoder(self.net(x)+self.position).mean(1)
        elif self.kind.startswith('masked_donor_gnn'):
            valid=nodes[:,:,1:2]
            weights=valid if self.kind.endswith('no_distance') else valid/(.1+nodes[:,:,2:3]).square()
            features=nodes.clone()
            if self.kind.endswith('no_distance'):features[:,:,2]=0
            h=(self.net(features)*weights).sum(1)/weights.sum(1).clamp(min=1e-6)
            h=torch.cat([h,x[:,-1,0:1]],dim=1)
        else:
            output,_=self.net(x);h=output[:,-1,:]
        return self.head(h).squeeze(-1)


def metrics(actual,predicted):
    valid=np.isfinite(actual)&np.isfinite(predicted)
    if not valid.any():return {'n':0,'mae':None,'rmse':None,'bias':None}
    error=predicted[valid]-actual[valid]
    return {'n':int(valid.sum()),'mae':float(np.abs(error).mean()),'rmse':float(np.sqrt((error**2).mean())), 'bias':float(error.mean())}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--epochs',type=int,default=16)
    parser.add_argument('--output',default='reports/architecture_review.json')
    args=parser.parse_args()
    if not 1<=args.epochs<=100:raise ValueError('Use 1–100 epochs.')
    torch.set_num_threads(2);np.random.seed(42);torch.manual_seed(42)
    begin=datetime(2026,11,8,18,30)
    ids={1,2,9,12}
    data=load(history_start=begin-HOUR,include_weather=False,station_history_ids=ids)
    ids=sorted(s for s in ids if s in data.coords)
    histories={s:data.hist.get((s,'pm25'),{}) for s in ids}
    samples=[]
    for s in ids:
        for t in sorted(histories[s]):
            if not begin+24*HOUR<=t<=TEST_END-6*HOUR or t.hour%6!=0:continue
            target=histories[s].get(t+6*HOUR,np.nan)
            lag=np.array([histories[s].get(t-(23-i)*HOUR,np.nan) for i in range(24)])
            if not np.isfinite(target) or target<0 or np.isfinite(lag).sum()<18 or not np.isfinite(lag[-1]):continue
            nodes=[]
            for donor in ids:
                if donor==s:continue
                # Target station is masked out of every donor graph.
                values=[(histories[donor].get(t-age*HOUR,np.nan),age) for age in range(4)]
                value=next((v for v,_ in values if np.isfinite(v)),np.nan)
                nodes.append([value,float(np.isfinite(value)),km(data.coords[s],data.coords[donor])/10])
            samples.append({'sid':s,'origin':t,'target':t+6*HOUR,'lag':lag,'nodes':nodes,'y':target})
    samples.sort(key=lambda r:(r['origin'],r['sid']))
    train=np.array([r['target']<=TRAIN_END for r in samples])
    dev=np.array([r['origin']>TRAIN_END and r['target']<=DEV_END for r in samples])
    test=np.array([r['origin']>DEV_END and r['target']<=TEST_END for r in samples])
    if min(train.sum(),dev.sum(),test.sum())<12:raise ValueError('The fixed periods do not have enough qualified cases; no result generated.')
    lag=np.array([r['lag'] for r in samples],np.float32)
    y=np.array([r['y'] for r in samples],np.float32)
    mean=float(np.nanmean(lag[train]));std=max(float(np.nanstd(lag[train])),1)
    normal=np.nan_to_num((lag-mean)/std,nan=0)
    x=np.stack([normal,np.isfinite(lag).astype(np.float32)],axis=-1)
    nodes=np.array([r['nodes'] for r in samples],np.float32)
    nodes[:,:,0]=np.nan_to_num((nodes[:,:,0]-mean)/std,nan=0)
    yn=(y-mean)/std
    tx,tn,ty=[torch.tensor(v) for v in (x,nodes,yn)]
    predictions={'persistence':lag[:,-1].copy(),'daily_seasonal_persistence':lag[:,-19].copy()}
    timing={}
    # Tree feature ablation: same observations and split, with/without coordinates.
    from lightgbm import LGBMRegressor
    flat=x.reshape(len(samples),-1)
    geo=np.array([data.coords[r['sid']] for r in samples],np.float32)
    for name,features in [('tree_lags',flat),('tree_lags_coordinates',np.c_[flat,geo])]:
        start=time.monotonic()
        tree=LGBMRegressor(n_estimators=80,num_leaves=15,max_depth=5,learning_rate=.05,n_jobs=2,verbosity=-1,random_state=42)
        tree.fit(features[train],y[train]);predictions[name]=np.maximum(0,tree.predict(features));timing[name]=round(time.monotonic()-start,3)
        print(name,'completed',flush=True)
    for kind in ('dnn_attention','gru','bigru','lstm','transformer','masked_donor_gnn','masked_donor_gnn_no_distance'):
        torch.manual_seed(42);net=Sequence(kind);optimizer=torch.optim.Adam(net.parameters(),lr=.005)
        best=None;loss_best=float('inf');start=time.monotonic()
        indices=np.where(train)[0]
        for _ in range(args.epochs):
            net.train()
            for batch in np.array_split(indices,max(1,math.ceil(len(indices)/64))):
                optimizer.zero_grad();loss=((net(tx[batch],tn[batch])-ty[batch])**2).mean();loss.backward();optimizer.step()
            net.eval()
            with torch.no_grad():loss=float(torch.abs(net(tx[dev],tn[dev])-ty[dev]).mean())
            if loss<loss_best:loss_best=loss;best=copy.deepcopy(net.state_dict())
        net.load_state_dict(best);net.eval()
        with torch.no_grad():predictions[kind]=np.maximum(0,net(tx,tn).numpy()*std+mean)
        timing[kind]=round(time.monotonic()-start,3);print(kind,'completed',flush=True)
    # Frozen statistical parameters are fitted only on training observations.
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    for name,seasonal in [('arima_100',(0,0,0,0)),('sarima_daily',(1,0,0,24))]:
        start=time.monotonic();pred=np.full(len(samples),np.nan)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            for s in ids:
                end=TRAIN_END;series=[histories[s].get(begin+i*HOUR,np.nan) for i in range(int((end-begin)/HOUR)+1)]
                if np.isfinite(series).sum()<48:continue
                try:
                    fitted=SARIMAX(series,order=(1,0,0),seasonal_order=seasonal,trend='c',enforce_stationarity=True).fit(disp=False,maxiter=35,low_memory=True,cov_type='none')
                    for i,r in enumerate(samples):
                        if r['sid']!=s or not(dev[i] or test[i]):continue
                        prefix=[histories[s].get(begin+j*HOUR,np.nan) for j in range(int((r['origin']-begin)/HOUR)+1)]
                        filtered=fitted.model.clone(prefix).filter(fitted.params,low_memory=True,cov_type='none')
                        pred[i]=max(0,float(filtered.forecast(6)[-1]))
                except (ValueError,RuntimeError,np.linalg.LinAlgError) as error:
                    print(name,s,type(error).__name__,flush=True)
        predictions[name]=pred;timing[name]=round(time.monotonic()-start,3)
        print(name,'completed; warnings',len(caught),flush=True)
    # Paired scores on the intersection, rather than easier subsets per model.
    paired=dev.copy()|test.copy()
    for pred in predictions.values():paired &= np.isfinite(pred)
    scores=[{'model':name,'validation':metrics(y[dev&paired],pred[dev&paired]),'test':metrics(y[test&paired],pred[test&paired]),'seconds':timing.get(name)} for name,pred in predictions.items()]
    eligible=[r for r in scores if r['validation']['n']>=12]
    selected=min(eligible,key=lambda r:r['validation']['mae'])['model'] if eligible else None
    receipts=[{'station_id':r['sid'],'origin_utc':r['origin'].isoformat()+'Z','target_utc':r['target'].isoformat()+'Z','actual':float(r['y']), 'predictions':{name:float(pred[i]) if np.isfinite(pred[i]) else None for name,pred in predictions.items()}} for i,r in enumerate(samples) if test[i]]
    protocol={'pollutant':'pm25','unit':'ug/m3','horizon_hours':6,'stations':ids,'train_target_end_utc':str(TRAIN_END),'validation_target_end_utc':str(DEV_END),'test_target_end_utc':str(TEST_END),'epochs_max':args.epochs,'seed':42,'normalisation':'Training lag values only; missing values have a separate mask. Targets are never imputed.','selection':'Validation MAE only; test scores do not select the winner. No production model is changed.','donor_masking':'Target station excluded; donor values available at issue time, at most three hours old.'}
    report={'completed_at_utc':datetime.now(timezone.utc).isoformat(),'protocol':protocol,'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'input_sha256':data.sha,'samples':{'train':int(train.sum()),'validation':int(dev.sum()),'test':int(test.sum()),'paired_test':int((test&paired).sum())},'scores':scores,'selected_on_validation':selected,'production_changed':False,'test_receipts':receipts,'limits':['Small retrospective November experiment; the period has been examined previously.','PM2.5 and a six-hour horizon only, four stations, coarse six-hourly origins; not an all-pollutant or all-season validation.','No live traffic, active construction inventory or verified burning emissions were available; they were not invented.','Coordinates and distance ablations test predictive association, not a causal pollution mechanism.','Independent spatial holdout and prospective evaluation are still required before promoting experimental models.']}
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps({'output':str(path),'samples':report['samples'],'selected_on_validation':selected,'scores':scores}),flush=True)


if __name__=='__main__':main()

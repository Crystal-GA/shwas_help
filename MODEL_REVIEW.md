# Model evidence and architecture review

This is a bounded retrospective investigation, not a new production certification.

## New experiment

PM2.5 at a six-hour horizon, four verified station identities, November 2026.
Training targets end 20 November, validation targets end 23 November, and test targets end 27 November. Normalisation uses training inputs only. Target values are not imputed; target stations are excluded from donor graphs.

Cases: 151 training, 33 validation, 43 test; 41 common test cases across all candidates. Selection uses validation MAE; test data does not select the winner.

| Candidate | Validation MAE | Test MAE | Test RMSE |
| --- | ---: | ---: | ---: |
| persistence | 18.27 | 22.08 | 33.00 |
| daily_seasonal_persistence | 16.46 | 22.22 | 42.85 |
| tree_lags | 14.26 | 18.72 | 35.41 |
| tree_lags_coordinates | 14.05 | 18.70 | 35.23 |
| dnn_attention | 15.83 | 20.63 | 35.40 |
| gru | 15.22 | 19.76 | 31.95 |
| bigru | 15.08 | 19.32 | 31.18 |
| lstm | 15.45 | 19.79 | 32.47 |
| transformer | 15.96 | 20.14 | 36.00 |
| masked_donor_gnn | 14.49 | 20.77 | 34.43 |
| masked_donor_gnn_no_distance | 15.74 | 21.25 | 32.61 |
| arima_100 | 17.76 | 22.61 | 32.27 |
| sarima_daily | 14.11 | 19.56 | 31.04 |

Errors above are concentration errors in ?g/m?, not AQI points.

The validation winner was `tree_lags_coordinates`. Its paired test MAE was lower than persistence, but its RMSE was worse than persistence. This does not support a claim of universal superiority. The coordinate ablation produced only a small difference; the distance ablation is specific to the small masked-donor architecture.

The GNN experiment is a star donor graph with the target excluded and observed donor masks. It is a forecast-context comparison, not an independent station-held-out interpolation trial. The Transformer and recurrent models are small candidates with a fixed short training budget; this is not a large hyperparameter search.

## Existing production evidence

The checksum-verified checkpoint retains seven temporal candidates: pollutant/geographic/weather trees, SARIMAX, BiGRU and two tree/sequence/statistical blends. Routes were frozen from development scores. Its embedded retrospective AQI comparison has 2,346 cases per candidate; tree/SARIMAX blend MAE is about 7.98 AQI points and tree/BiGRU blend MAE about 8.06. Those are a different task and case set from the concentration experiment above and cannot be compared directly.

The existing summary explicitly states that independent spatial validation remains outstanding. The core benchmark SQL tables were empty at inspection; embedded checkpoint metrics therefore do not establish a complete reproducible SQL experiment archive.

Production checkpoint: `93ef396073e7d09050410ce21100ae3d4685e3fdc6d59f50e9877f5e7f95ded9`. It was not replaced by this review.

## Environmental inputs

- Verified monitor distance, values, missingness and age are available and checked.
- Published weather is used only where the existing publication/freshness gates permit it. Wind/heat alignment is an explicitly labelled inspection screen, not a causal or validated dispersion estimate.
- Stored road, industrial, landfill and construction geometry can describe context. Geometry alone does not establish current emissions, dust generation, traffic density or active construction.
- No verified live traffic-density feed, complete active construction inventory, source-specific emission rates or confirmed waste-burning plume dataset was established. These are not added as fictional model inputs.
- New independent spatial holdouts, prospective scoring, seasonal coverage and additional field evidence are required before expanding causal claims or promoting a challenger.

## Reproduction

`cd backend` then `.venv/Scripts/python -B scripts/review_architectures.py`.
The output JSON records code/input receipts, split rules, scores and per-case test predictions. Running the comparison does not deploy a model.

"""Propagate existing pollutant ranges; do not invent calibrated AQI coverage."""

import math
from app.expanded import POLS, rolling_aqi


def attach_aqi_ranges(chart, history, origin):
    lower, upper = [], []
    complete = []
    supported = True
    for row in chart:
        lo, hi = {}, {}
        for p in POLS:
            reading = row['pollutants'].get(p, {})
            value = reading.get('value')
            valid = value is not None and math.isfinite(value)
            interval = reading.get('interval90')
            bounds = (interval or {}).get('lower'), (interval or {}).get('upper')
            has_range = valid and all(v is not None and math.isfinite(v) for v in bounds) and 0 <= bounds[0] <= value <= bounds[1]
            if valid and not has_range:
                supported = False
            lo[p] = bounds[0] if has_range else None
            hi[p] = bounds[1] if has_range else None
        lower.append(lo)
        upper.append(hi)
        complete.append(supported)
    lows = rolling_aqi(history, lower, origin)
    highs = rolling_aqi(history, upper, origin)
    for row, lo, hi, eligible in zip(chart, lows, highs, complete):
        center = row['aqi'].get('aqi')
        a, b = lo.get('aqi'), hi.get('aqi')
        row['aqi_range'] = None
        if eligible and center is not None and a is not None and b is not None and a <= center <= b:
            row['aqi_range'] = {
                'lower': a, 'upper': b,
                'kind': 'propagated_pollutant_range',
                'nominal_coverage': None,
                'coverage_guaranteed': False,
                'history_uncertainty_included': False,
                'description': 'Envelope from marginal pollutant prediction intervals with measured history fixed; not a calibrated AQI confidence interval.',
            }
    return chart

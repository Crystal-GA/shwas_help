"""Record eligible station forecasts now and score matured registered targets."""
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.deployment import SelectedService
from app.services.forward_validation import run_cycle

if __name__ == '__main__':
    print(json.dumps(run_cycle(SelectedService(BACKEND)), indent=2), flush=True)

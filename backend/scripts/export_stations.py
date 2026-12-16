"""Export the stations Shwas shows, so they can be checked against the official lists.

    python scripts/export_stations.py                 -> shwas_stations_for_verification.csv
    python scripts/export_stations.py --json other.json

It reads the station snapshot the app already keeps (frontend/public/data/station-bulletins.json),
writes one CSV row per station, and prints counts per agency. Compare the CSV with:
  * CPCB daily AQI bulletin (PDF): cpcb.nic.in -> Downloads -> AQI Bulletin; look for the Mumbai row,
    which gives "stations participated / total stations".
  * data.gov.in "Real time Air Quality Index from various locations": filter city = Mumbai, count unique station names.
  * CPCB CAAQMS dashboard (airquality.cpcb.gov.in): choose Maharashtra > Mumbai and read the station list.
"""
import argparse, csv, json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "frontend/public/data/station-bulletins.json"


def agency(name):
    return name.rsplit(" - ", 1)[-1].strip() if " - " in name else "unknown"


def place(name):
    return name.split(",")[0].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=str(DEFAULT))
    ap.add_argument("--out", default="shwas_stations_for_verification.csv")
    args = ap.parse_args()
    stations = json.loads(Path(args.json).read_text(encoding="utf-8"))["stations"]

    rows = []
    for s in stations:
        shown = s.get("display_aqi") or {}
        rows.append({
            "id": s.get("id"), "station_name": s.get("name"), "agency": agency(s.get("name", "")),
            "place": place(s.get("name", "")), "latitude": s.get("latitude"), "longitude": s.get("longitude"),
            "has_coordinates": s.get("latitude") is not None and s.get("longitude") is not None,
            "latest_reading_utc": s.get("latest_observed_at_utc"), "data_status": s.get("data_status"),
            "aqi_shown": shown.get("value"),
        })
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

    by_agency = Counter(r["agency"] for r in rows)
    places = Counter(r["place"] for r in rows)
    print(f"Stations listed in Shwas: {len(rows)}")
    for name, n in by_agency.most_common():
        print(f"  {name}: {n}")
    print(f"Without coordinates: {sum(not r['has_coordinates'] for r in rows)}")
    shared = {p: n for p, n in places.items() if n > 1}
    if shared:
        print("Place names listed by more than one agency or entry (check if they are the same site):")
        for p, n in sorted(shared.items()):
            print(f"  {p}: {n}  -> " + ", ".join(r["station_name"] for r in rows if r["place"] == p))
    print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
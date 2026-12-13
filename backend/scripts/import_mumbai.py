"""Import Mumbai CPCB workbooks, preserve originals, reconcile hours and audit AQI."""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from reconcile_cpcb import (
    BACKEND,
    PROJECT,
    read_export,
    LEGACY_STATION_FOLDERS,
    PARAMETERS,
)
from compare_official_aqi import read_official, summarize
from reconcile_sources import connect, initialize, document, resolve, calculate_selected
from helpers.serialization import digest, encoded

ROOT = PROJECT / "data/download/cpcb/Mumbai"
# CPCB NAQI mass units. These are protocol interpretations, NOT printed workbook labels.
UNITS = {
    "PM2.5": "ug/m3",
    "PM10": "ug/m3",
    "NO2": "ug/m3",
    "SO2": "ug/m3",
    "CO": "mg/m3",
    "OZONE": "ug/m3",
    "NH3": "ug/m3",
}
UNIT_REFERENCE = "https://airquality.cpcb.gov.in/ccr_docs/About_AQI.pdf"
PARAMS = {**PARAMETERS, "NH3": "nh3", "PB": "pb"}


def identity(folder):
    paths = sorted((folder / "aqi").glob("AQI_Data_Station_Level_Site_*_Hourly.xlsx"))
    if not paths:
        raise ValueError("No official site identity: " + folder.name)
    identities = {}
    expected = re.sub(r"[^A-Za-z0-9]+", "_", folder.name).strip("_")
    for path in paths:
        match = re.fullmatch(
            r"AQI_Data_Station_Level_Site_(\d+)_(.+)_([A-Za-z]+)_(\d{4})_Hourly.xlsx",
            path.name,
        )
        if not match or match[2] != expected:
            raise ValueError("Station/agency filename mismatch: " + path.name)
        identities[int(match[1])] = match[2]
    if len(identities) != 1:
        raise ValueError("Ambiguous CPCB site identity")
    return identities, paths


def import_rows(cursor, rows):
    if not rows:
        return {"inserted": 0, "unchanged": 0}
    doc = rows[0]["document_id"]
    cursor.execute(
        "SELECT station_id,provider_column,interval_start_utc,content_sha256 FROM cpcb_export_values WHERE document_id=%s",
        (doc,),
    )
    old = {
        (r["station_id"], r["provider_column"], r["interval_start_utc"]): r[
            "content_sha256"
        ]
        for r in cursor.fetchall()
    }
    pending = []
    for row in rows:
        checksum = digest(
            {k: str(v) if isinstance(v, datetime) else v for k, v in row.items()}
        )
        key = (row["station_id"], row["provider_column"], row["interval_start_utc"])
        if key in old:
            if old[key] != checksum:
                raise ValueError("Immutable source interpretation changed")
        else:
            pending.append(tuple(row.values()) + (checksum,))
    columns = list(rows[0]) + ["content_sha256"]
    sql = (
        "INSERT INTO cpcb_export_values ("
        + ",".join(columns)
        + ") VALUES ("
        + ",".join(["%s"] * len(columns))
        + ")"
    )
    for i in range(0, len(pending), 2000):
        cursor.executemany(sql, pending[i : i + 2000])
    return {"inserted": len(pending), "unchanged": len(rows) - len(pending)}


def restore_reference_files(cursor):
    """Recover only exact previously ingested originals required by frozen reference checks."""
    cursor.execute(
        "SELECT artifact_path,payload,sha256 FROM source_documents WHERE source_code IN ('cpcb_export','cpcb_official_aqi')"
    )
    restored = 0
    for row in cursor.fetchall():
        relative = Path(row["artifact_path"])
        parts = relative.parts
        if len(parts) != 5 or parts[3] not in LEGACY_STATION_FOLDERS:
            continue
        path = (
            ROOT
            / LEGACY_STATION_FOLDERS[parts[3]]
            / ("aqi" if parts[4].startswith("AQI_Data_") else "pollutants")
            / parts[4]
        )
        if path.exists():
            continue
        body = bytes(row["payload"])
        if hashlib.sha256(body).hexdigest() != row["sha256"]:
            raise ValueError("Corrupt original document")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        restored += 1
    return restored


def main():
    report = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Mumbai only",
        "stations": [],
        "unit_basis": UNIT_REFERENCE,
        "unit_warning": "CPCB protocol-interpreted mass units, not explicit workbook labels. NO/NOx and weather units remain unresolved unless independently verified.",
        "formulas_changed": "Existing six constituents unchanged; NH3 added using government calculator D20",
        "missing_values_imputed": False,
        "forecast_accuracy_tested": False,
    }
    with connect() as connection:
        with connection.cursor() as c:
            initialize(c)
            for migration in (
                "006_mumbai_data.sql",
                "007_weather_and_latency.sql",
                "008_data_use_gates.sql",
            ):
                for sql in (
                    (BACKEND / "sql" / migration)
                    .read_text(encoding="utf-8-sig")
                    .split(";")
                ):
                    if sql.strip():
                        c.execute(sql)
            c.execute("SELECT GET_LOCK('shwas_v2_source_sync',0) locked")
            if c.fetchone()["locked"] != 1:
                raise RuntimeError("Source collector is busy")
            report["reference_originals_restored"] = restore_reference_files(c)
            c.execute("SELECT id FROM sources WHERE code='cpcb_export'")
            source = c.fetchone()["id"]
        connection.commit()
        folders = sorted(p for p in ROOT.iterdir() if p.is_dir())
        for folder in folders:
            identities, aqi_files = identity(folder)
            site = next(iter(identities))
            record = {"station": folder.name, "cpcb_site_id": site, "files": []}
            with connection.cursor() as c:
                c.execute(
                    "SELECT id,upstream_location_id FROM stations WHERE name=%s",
                    (folder.name,),
                )
                matches = c.fetchall()
                if len(matches) > 1:
                    raise ValueError("Ambiguous station identity")
                if matches:
                    station = matches[0]["id"]
                    location = matches[0]["upstream_location_id"]
                else:
                    c.execute(
                        "INSERT INTO stations(source_id,upstream_location_id,name,provider_name,owner_name,timezone,is_monitor,is_mobile,metadata,retrieved_at_utc) VALUES(%s,%s,%s,%s,%s,%s,1,0,%s,%s)",
                        (
                            source,
                            site,
                            folder.name,
                            "CPCB",
                            folder.name.rsplit(" - ", 1)[1],
                            "Asia/Kolkata",
                            encoded(
                                {
                                    "identity_namespace": "CPCB site ID",
                                    "site_id": site,
                                    "coordinates_status": "not_supplied_in_export",
                                }
                            ),
                            datetime.now(timezone.utc).replace(tzinfo=None),
                        ),
                    )
                    station = c.lastrowid
                    location = site
                record["station_id"] = station
                # Only full-period upload(s); frozen short reference documents remain immutable.
                exports = []
                for path in sorted(
                    (folder / "pollutants").glob("Advance_Search_*.xlsx")
                ):
                    export = read_export(path, {folder.name: location})
                    if (export["end"] - export["start"]).days >= 28:
                        exports.append((path, export))
                if not exports:
                    raise ValueError(
                        "Full-period pollutant export missing: " + folder.name
                    )
                record["coverage"] = []
                for path, export in exports:
                    doc = document(
                        c,
                        "cpcb_export",
                        path.relative_to(PROJECT).as_posix(),
                        path.read_bytes(),
                        {
                            **export["metadata"],
                            "unit_basis": UNIT_REFERENCE,
                            "unit_interpretation": "protocol; workbook has no explicit units",
                        },
                    )
                    rows = []
                    counts = Counter()
                    nonnull = Counter()
                    for r in export["rows"]:
                        for header, value in r["values"].items():
                            parameter = PARAMS.get(header, header.lower())
                            unit = UNITS.get(header)
                            kind = (
                                "concentration"
                                if header in PARAMS
                                or header
                                in (
                                    "BENZENE",
                                    "TOLUENE",
                                    "XYLENE",
                                    "MP-Xylene",
                                    "O-Xylene",
                                    "ETH-BENZENE",
                                )
                                else "weather_or_other"
                            )
                            rows.append(
                                dict(
                                    document_id=doc,
                                    station_id=station,
                                    provider_column=header,
                                    parameter_name=parameter,
                                    value_kind=kind,
                                    interval_start_utc=r["start"],
                                    interval_end_utc=r["end"],
                                    reported_value=value,
                                    reported_unit=None,
                                    interpreted_unit=unit,
                                    semantics_verified=unit is not None,
                                )
                            )
                            counts[parameter] += 1
                            nonnull[parameter] += value is not None
                    result = import_rows(c, rows)
                    record["files"].append(
                        {
                            "file": path.name,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            **result,
                        }
                    )
                    record["coverage"].append(
                        {
                            "start_utc": str(export["start"]),
                            "end_exclusive_utc": str(export["end"]),
                            "returned_hours": len(export["rows"]),
                            "absent_intervals": len(export["missing_intervals"]),
                            "parameters": {
                                p: {
                                    "slots": counts[p],
                                    "reported": nonnull[p],
                                    "missing": counts[p] - nonnull[p],
                                    "interpreted_unit": UNITS.get(
                                        next(
                                            (
                                                h
                                                for h in export["rows"][0]["values"]
                                                if PARAMS.get(h, h.lower()) == p
                                            ),
                                            "",
                                        )
                                    ),
                                }
                                for p in counts
                            },
                        }
                    )
                for path in aqi_files:
                    doc = document(
                        c,
                        "cpcb_official_aqi",
                        path.relative_to(PROJECT).as_posix(),
                        path.read_bytes(),
                        {
                            "station": folder.name,
                            "site": site,
                            "timestamp_basis": "IST as-of hour",
                        },
                    )
                    rows = [
                        dict(
                            document_id=doc,
                            station_id=station,
                            provider_column="AQI",
                            parameter_name="aqi",
                            value_kind="official_aqi",
                            interval_start_utc=t,
                            interval_end_utc=t,
                            reported_value=v,
                            reported_unit="index",
                            interpreted_unit="index",
                            semantics_verified=True,
                        )
                        for t, v in read_official(path, identities).items()
                    ]
                    record["files"].append(
                        {
                            "file": path.name,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            **import_rows(c, rows),
                        }
                    )
                c.execute(
                    "SELECT id FROM source_documents WHERE source_code='cpcb_export' AND sha256=%s",
                    (record["files"][0]["sha256"],),
                )
                evidence = c.fetchone()["id"]
                c.execute(
                    "SELECT station_id,provider_station_name FROM station_source_identifiers WHERE source_code=%s AND provider_station_id=%s",
                    ("cpcb_export", str(site)),
                )
                old = c.fetchone()
                if old and (
                    old["station_id"] != station
                    or old["provider_station_name"] != folder.name
                ):
                    raise ValueError("Changed canonical identity")
                if not old:
                    c.execute(
                        "INSERT INTO station_source_identifiers VALUES(%s,%s,%s,%s,%s)",
                        ("cpcb_export", str(site), station, folder.name, evidence),
                    )
            connection.commit()
            print("Imported " + folder.name, flush=True)
            with connection.cursor() as c:
                # Reuse the newest full-history native policy, never a recent-only live policy.
                c.execute(
                    "SELECT id FROM normalization_policies WHERE JSON_UNQUOTE(JSON_EXTRACT(definition,'$.kind'))='openaq_native_history_v1' AND JSON_UNQUOTE(JSON_EXTRACT(definition,'$.station_id'))=%s ORDER BY JSON_UNQUOTE(JSON_EXTRACT(definition,'$.start_utc')) ASC,JSON_UNQUOTE(JSON_EXTRACT(definition,'$.end_utc')) DESC,id DESC LIMIT 1",
                    (str(station),),
                )
                native = c.fetchone()
                selection = resolve(
                    c,
                    station_id=station,
                    native_policy=native["id"] if native else None,
                )
                aqi = calculate_selected(c, selection["policy_id"])
                record["selection"] = selection
                record["aqi"] = aqi
                c.execute(
                    "SELECT status,COUNT(*) n FROM calculated_station_aqi WHERE run_id=%s GROUP BY status",
                    (aqi["run_id"],),
                )
                record["aqi_statuses"] = {r["status"]: r["n"] for r in c.fetchall()}
                c.execute(
                    "SELECT interval_start_utc,reported_value FROM cpcb_export_values WHERE station_id=%s AND value_kind='official_aqi' AND reported_value IS NOT NULL ORDER BY id",
                    (station,),
                )
                official = {
                    r["interval_start_utc"]: r["reported_value"] for r in c.fetchall()
                }
                c.execute(
                    "SELECT issue_time_utc,aqi FROM calculated_station_aqi WHERE run_id=%s",
                    (aqi["run_id"],),
                )
                calculated = {r["issue_time_utc"]: r["aqi"] for r in c.fetchall()}
                pairs = [
                    {"official_aqi": v, "calculated_aqi": calculated[t]}
                    for t, v in official.items()
                    if calculated.get(t) is not None
                ]
                record["official_aqi_comparison"] = {
                    **summarize(pairs),
                    "official_nonmissing": len(official),
                    "official_without_calculated": sum(
                        calculated.get(t) is None for t in official
                    ),
                }
            connection.commit()
            report["stations"].append(record)
            (BACKEND / "reports/mumbai_data_completion.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            print(
                "Reconciled "
                + folder.name
                + ": "
                + json.dumps(record["official_aqi_comparison"]),
                flush=True,
            )
        report["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
        report["complete_station_processing"] = len(report["stations"]) == len(folders)
        report["totals"] = {
            "stations": len(report["stations"]),
            "files": sum(len(s["files"]) for s in report["stations"]),
            "inserted_archive_fields": sum(
                f["inserted"] for s in report["stations"] for f in s["files"]
            ),
            "unchanged_archive_fields": sum(
                f["unchanged"] for s in report["stations"] for f in s["files"]
            ),
        }
        (BACKEND / "reports/mumbai_data_completion.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(report["totals"]), flush=True)


if __name__ == "__main__":
    main()

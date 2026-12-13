"""Public pilot preparation. Documents/candidates never become dispatch inventory."""

import argparse
import hashlib
import io
import json
from datetime import datetime, timezone
import httpx
from pypdf import PdfReader
from app.database.connection import connect
from app.services.operations_store import road_candidates, resources
from app.services.operations_evidence import distance

DOCUMENTS = [
    {
        "key": "mumbai_jetting_tanker_requirements_2026",
        "title": "BMC citywide jetting tanker tender, March 2026",
        "url": "https://www.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000105266_040326.pdf",
        "required_terms": ["jetting", "150", "5000"],
        "finding": "Scope table lists L ward in Zone V with 0, 4 and 4 under 2 KL, 5 KL and 10 KL trip-requirement columns. These are tender requirements, not identified available vehicles. Scope specifies approximately 20–30 L/min delivery, early-morning/late-night deployment, non-potable water and GPS tracking.",
    },
    {
        "key": "l_ward_road_washing_2026",
        "title": "L ward road-washing quotation notice, 4 April 2026",
        "url": "https://portal.mcgm.gov.in/irj/go/km/docs/documents/Tenders/OTH/OTH_8000107558_1_070426.pdf",
        "required_terms": ["164", "171", "ward"],
        "finding": "Official notice seeks jetting tankers for road washing in L-ward beats 164–171. This does not establish award, today’s fleet, depot or availability.",
    },
    {
        "key": "colaba_reuse_eoi_2023",
        "title": "BMC treated wastewater expression of interest, December 2023",
        "url": "https://www.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000058563_021223.pdf",
        "required_terms": ["colaba", "filling"],
        "finding": "Historical BMC document identifies a tanker filling arrangement at Colaba STP, Nanabhai Moos Marg near Afghan Church. Today’s permission, quality, capacity, hours and vehicle access remain unverified. Colaba is outside ward L.",
    },
]


def refresh_public_evidence():
    outcomes = []
    for spec in DOCUMENTS:
        try:
            response = httpx.get(
                spec["url"],
                timeout=30,
                follow_redirects=True,
                headers={"User-Agent": "Shwas-v2-public-municipal-research"},
            )
            response.raise_for_status()
            if (
                not response.content.startswith(b"%PDF")
                or len(response.content) > 12_000_000
            ):
                raise ValueError(
                    "Expected a bounded public PDF, not an HTML error page."
                )
            reader = PdfReader(io.BytesIO(response.content))
            text = " ".join((p.extract_text() or "") for p in reader.pages).lower()
            if not all(term in text for term in spec["required_terms"]):
                raise ValueError(
                    "Document content did not match the expected evidence."
                )
            metadata = {
                **spec,
                "status": "public_document_content_checked",
                "dispatch_resource_verified": False,
                "pages": len(reader.pages),
            }
            checksum = hashlib.sha256(response.content).hexdigest()
            with connect() as db:
                with db.cursor() as c:
                    c.execute(
                        """INSERT INTO source_documents(source_code,sha256,retrieved_at_utc,payload,metadata)
                                 VALUES('operations_public_policy',%s,UTC_TIMESTAMP(3),%s,%s)
                                 ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)""",
                        (checksum, response.content, json.dumps(metadata)),
                    )
                    document_id = c.lastrowid
                db.commit()
            outcomes.append(
                {
                    "key": spec["key"],
                    "status": "verified_document",
                    "document_id": document_id,
                    "sha256": checksum,
                }
            )
        except (httpx.HTTPError, ValueError) as error:
            outcomes.append(
                {
                    "key": spec["key"],
                    "status": "unavailable",
                    "reason": str(error)[:200],
                }
            )
    return outcomes


def pilot(ward):
    candidates = road_candidates(ward)["roads"]
    preferred = (
        [
            "Lal Bahadur Shastri Marg",
            "Kherani Road",
            "S G Barve Marg (C S T Road)",
            "Kalina Kurla Road",
            "Lokmanya Tilak Terminus Road",
        ]
        if ward == "L"
        else []
    )
    chosen = []
    for name in preferred + list(dict.fromkeys(r["name"] for r in candidates)):
        if len(chosen) >= 5 or any(r["name"] == name for r in chosen):
            continue
        options = [r for r in candidates if r["name"] == name]
        if options:
            r = max(
                options,
                key=lambda r: sum(
                    distance((a[1], a[0]), (b[1], b[0]))
                    for a, b in zip(
                        r["geometry"]["coordinates"], r["geometry"]["coordinates"][1:]
                    )
                ),
            )
            chosen.append(
                {
                    **r,
                    "selection_basis": "Accessible in saved public road geometry; selected for field survey, not verified dusty or tanker-accessible.",
                }
            )
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT id,sha256,retrieved_at_utc,metadata FROM source_documents WHERE source_code='operations_public_policy' ORDER BY id DESC"
            )
            documents = []
            seen = set()
            for row in c.fetchall():
                meta = json.loads(row["metadata"])
                if meta["key"] not in seen:
                    documents.append(
                        {
                            **meta,
                            "document_id": row["id"],
                            "sha256": row["sha256"],
                            "retrieved_at_utc": row["retrieved_at_utc"]
                            .replace(tzinfo=timezone.utc)
                            .isoformat(),
                        }
                    )
                    seen.add(meta["key"])
    inventory = resources()
    return {
        "ward": ward,
        "survey_roads": chosen,
        "public_documents": documents,
        "documented_water_candidates": [
            {
                "name": "Colaba STP",
                "address": "Nanabhai Moos Marg, near Afghan Church, Colaba, Mumbai 400005",
                "documented_collection": "Tanker filling by pipe and pump",
            },
            {
                "name": "Banganga STP",
                "address": "Banganga Pumping Station, Dr Bhagwanlal Indrajeet Road, Walkeshwar, Mumbai 400006",
                "documented_collection": "Tanker filling by pipe and pump",
            },
            {
                "name": "Charkop STP",
                "address": "Near Sun & Shell Society, Akshara School Road, Charkop Sector 8, Kandivali, Mumbai 400067",
                "documented_collection": "Tanker filling by pipe and pump",
            },
            {
                "name": "Mahul STP",
                "address": "Mahul SRA Residence, Mahul Village Road, Chembur, Mumbai 400074",
                "documented_collection": "Outlet pipe only; tanker filling access not established",
            },
            {
                "name": "Videocon STP",
                "address": "Videocon Athithi Shelter SRA, Gadkari Quarry Road, Mahul, Chembur, Mumbai 400071",
                "documented_collection": "Piping outlet only; tanker filling access not established",
            },
        ],
        "water_candidate_policy": "Historical December 2023 BMC EOI, Annexure I. No current supply entitlement, usable daily inventory, filling rate, opening hours, access coordinates or road-washing approval is inferred.",
        "record_counts": {
            k: len(
                [
                    r
                    for r in rows
                    if r.get("active", True) and (k == "water" or r["ward"] == ward)
                ]
            )
            for k, rows in inventory.items()
        },
        "requirements": [
            "Inspect each proposed stretch: deposited dust, actual treatment width, access and nearby receptors.",
            "Record equipment-approved application rate and treatment speed; no universal default rate.",
            "Confirm one real tanker, depot, capacity, shift and driver/operator availability.",
            "Confirm permitted non-potable supply: road access coordinate, quality/permission, available litres, filling rate and hours.",
            "Complete and record sweeping before water application.",
            "Review routed trips and compare against reference schedules before approval.",
            "Record actual litres, GPS/work reference, distance and service times.",
            "For environmental evaluation, collect calibrated before/after readings at treated and comparison locations with weather/traffic notes.",
        ],
        "dispatch_ready": False,
        "policy": "Public research and survey preparation only. Readiness requires fresh field records and per-plan officer approval. No operational fleet, supply entitlement or measured benefit is inferred.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            refresh_public_evidence() if args.refresh else pilot("L"),
            default=str,
            ensure_ascii=True,
        )
    )

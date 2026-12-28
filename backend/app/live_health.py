"""Why is the live data not updating? A plain checklist, safe to show in the UI.

Run it from a terminal too:   python -m app.live_health        (add --deep to test the network)
It never returns secrets: only whether a key exists, and log lines with keys masked.
"""
import json, re, sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import dotenv_values
from app.services.collection_health import read_report

BACKEND = Path(__file__).resolve().parents[1]
PLACEHOLDER = re.compile(r"^(|your[-_ ]?key.*|changeme|xxx+|<.*>)$", re.I)


def _check(key, label, status, detail, fix=None):
    return {"key": key, "label": label, "status": status, "detail": detail, "fix": fix}


def _has(env, name):
    value = (env.get(name) or "").strip()
    return bool(value) and not PLACEHOLDER.match(value)


def _mask(line, secrets):
    for secret in secrets:
        if secret and len(secret) > 3:
            line = line.replace(secret, "***")
    line = re.sub(r"(?i)(api[-_ ]?key|token|password)(\"?\s*[:=]\s*\"?)[^\s\"&,]+", r"\1\2***", line)
    return line[:300]


def _age_hours(iso):
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - t).total_seconds() / 3600
    except (AttributeError, ValueError):
        return None


def _last_sync(backend):
    report = read_report(backend)
    if 'last_successful_at_utc' in report:
        return report['last_successful_at_utc']
    return report.get("completed_at_utc") or report.get("last_completed_at_utc")


def _log_tail(backend, secrets, lines=12):
    try:
        text = (backend / "reports/source_sync.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [_mask(line, secrets) for line in text.strip().splitlines()[-lines:] if line.strip()]


def _deep_checks(env, backend):
    out = []
    try:
        from app.database.connection import connect
        with connect() as db:
            with db.cursor() as c:
                c.execute("SELECT 1")
        out.append(_check("database", "MySQL database", "ok", "Connected."))
    except Exception as exc:  # noqa: BLE001 - we report the type only, never the message (may hold credentials)
        out.append(_check("database", "MySQL database", "fail", f"Could not connect ({type(exc).__name__}).",
                          "Start MySQL 8 on 127.0.0.1:3306 and check MYSQL_USER and MYSQL_PASSWORD in backend/.env."))
    if _has(env, "OPENAQ_API_KEY"):
        try:
            import httpx
            r = httpx.get("https://api.openaq.org/v3/locations", params={"limit": 1},
                          headers={"X-API-Key": env["OPENAQ_API_KEY"].strip()}, timeout=8)
            if r.status_code == 200:
                out.append(_check("openaq", "OpenAQ reachable", "ok", "OpenAQ accepted the key."))
            elif r.status_code in (401, 403):
                out.append(_check("openaq", "OpenAQ reachable", "fail", f"OpenAQ rejected the key (HTTP {r.status_code}).",
                                  "Create a new key at explore.openaq.org and paste it as OPENAQ_API_KEY in backend/.env."))
            elif r.status_code == 429:
                out.append(_check("openaq", "OpenAQ reachable", "warn", "OpenAQ is rate-limiting this key (HTTP 429).",
                                  "Wait a few minutes; do not press Refresh repeatedly."))
            else:
                out.append(_check("openaq", "OpenAQ reachable", "warn", f"Unexpected answer (HTTP {r.status_code}).", "Try again later."))
        except Exception as exc:  # noqa: BLE001
            out.append(_check("openaq", "OpenAQ reachable", "fail", f"Could not reach api.openaq.org ({type(exc).__name__}).",
                              "Check this computer's internet, VPN or firewall."))
    return out


def diagnose(backend=BACKEND, collector=None, deep=False):
    backend = Path(backend)
    env = dotenv_values(backend / ".env")
    secrets = [v for k, v in env.items() if v and any(w in k.upper() for w in ("KEY", "TOKEN", "PASSWORD", "SECRET"))]
    checks = []

    checks.append(_check("env", "Settings file", "ok" if (backend / ".env").exists() else "fail",
                         "backend/.env found." if (backend / ".env").exists() else "backend/.env is missing.",
                         None if (backend / ".env").exists() else "Create backend/.env (copy backend/.env.example if you have one)."))
    checks.append(_check("openaq_key", "OpenAQ API key", "ok" if _has(env, "OPENAQ_API_KEY") else "fail",
                         "OPENAQ_API_KEY is set." if _has(env, "OPENAQ_API_KEY") else "OPENAQ_API_KEY is missing or still a placeholder.",
                         None if _has(env, "OPENAQ_API_KEY") else "Get a free key at explore.openaq.org, add OPENAQ_API_KEY=... to backend/.env, then restart."))
    cpcb_ok = _has(env, "CPCB_API_KEY") and _has(env, "CPCB_RESOURCE_ID")
    checks.append(_check("cpcb_key", "CPCB (government) feed", "ok" if cpcb_ok else "warn",
                         "CPCB_API_KEY and CPCB_RESOURCE_ID are set." if cpcb_ok else "CPCB_API_KEY or CPCB_RESOURCE_ID is missing.",
                         None if cpcb_ok else "Optional but recommended: add them from data.gov.in to backend/.env."))

    status = collector.status() if collector else {}
    if collector is not None:
        running = status.get("running")
        checks.append(_check("collector", "Background collector", "ok" if running else "fail",
                             "Running." if running else "Not running.",
                             None if running else "Restart the backend (Start-Shwas.ps1). Collection only works while the backend is running."))
        code = status.get("last_exit_code")
        if code not in (None, 0):
            checks.append(_check("last_run", "Last sync run", "fail", f"The last sync ended with an error (exit code {code}); it retries automatically.",
                                 "See the log lines below for the reason."))

    last = _last_sync(backend)
    age = _age_hours(last) if last else None
    if age is None:
        checks.append(_check("last_sync", "Last successful sync", "fail", "No successful sync has been recorded yet.",
                             "Fix the red items above, then press Refresh now."))
    elif age > 3:
        checks.append(_check("last_sync", "Last successful sync", "fail", f"{age:.1f} hours ago, so readings are no longer current.",
                             "Press Refresh now. If it keeps failing, read the log lines below."))
    else:
        checks.append(_check("last_sync", "Last successful sync", "ok", f"{age:.1f} hours ago."))

    if deep:
        checks.extend(_deep_checks(env, backend))

    failing = [c for c in checks if c["status"] == "fail"]
    warn = [c for c in checks if c["status"] == "warn"]
    return {
        "ok": not failing,
        "headline": (failing[0]["fix"] or failing[0]["detail"]) if failing else ("Live feed is healthy." if not warn else warn[0]["detail"]),
        "last_sync_utc": last,
        "age_hours": None if age is None else round(age, 2),
        "checks": checks,
        "log_tail": _log_tail(backend, secrets),
        "collector": status,
        "deep": deep,
    }


if __name__ == "__main__":
    result = diagnose(deep="--deep" in sys.argv)
    mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    for c in result["checks"]:
        print(f"[{mark[c['status']]}] {c['label']}: {c['detail']}" + (f"\n        -> {c['fix']}" if c["fix"] and c["status"] != "ok" else ""))
    print("\n" + result["headline"])
    if result["log_tail"]:
        print("\nLast log lines:\n  " + "\n  ".join(result["log_tail"]))
    sys.exit(0 if result["ok"] else 1)

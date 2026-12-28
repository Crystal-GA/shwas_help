"""WhatsApp / SMS alerts when a ward crosses a level the person chose.

Prototype sign-up skips OTP by default (SHWAS_ALERTS_PROTOTYPE=0 restores OTP).
One message per crossing (re-arms after air clears by 10 points),
6 h cooldown, quiet hours 22:00-06:00 IST. Phone numbers never returned by the API.
Without Twilio credentials it runs in PREVIEW mode: saves subscriptions, sends nothing.

Environment (all optional):
  SHWAS_ALERTS_PROVIDER=twilio
  TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN
  TWILIO_SMS_FROM, TWILIO_WHATSAPP_FROM, TWILIO_WHATSAPP_TEMPLATE_SID
  SHWAS_ALERTS_DEV_CODES=1   (local only: shows the OTP on screen)
"""
import base64, hashlib, hmac, json, logging, math, os, re, secrets, sqlite3, threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import httpx
from contextlib import contextmanager
from dotenv import dotenv_values
from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from app.security import client_hash as _client_hash

BACKEND = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("SHWAS_COMMUNITY_DIR", BACKEND / "data"))
DB_PATH = DATA_DIR / "alerts.db"
IST = timezone(timedelta(hours=5, minutes=30))
log = logging.getLogger("shwas.alerts")

CHANNELS = ("whatsapp", "sms")
LANGUAGES = ("en", "hi", "mr")
LEVELS = (
    {"value": 101, "key": "moderate", "label": "Moderate", "plain": "Sensitive people may start to feel it"},
    {"value": 201, "key": "poor", "label": "Poor", "plain": "Most people should ease off outdoors"},
    {"value": 301, "key": "very_poor", "label": "Very poor", "plain": "Everyone should limit time outside"},
)
MIN_LEVEL, MAX_LEVEL = 51, 500
REARM_MARGIN = 10
COOLDOWN_HOURS = 6
MAX_DATA_AGE_HOURS = 6
OTP_MINUTES, OTP_ATTEMPTS = 10, 5
OTP_PER_PHONE_PER_HOUR, SIGNUPS_PER_CLIENT_PER_HOUR = 3, 5
DEFAULT_QUIET = (22, 6)

_lock = threading.RLock()


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if value else None


@contextmanager
def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    try:
        db.row_factory = sqlite3.Row
        _initialize_db(db)
        with db:
            yield db
    finally:
        db.close()


def _initialize_db(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS subscriptions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL, phone TEXT NOT NULL,
          channel TEXT NOT NULL, ward TEXT NOT NULL, ward_name TEXT, threshold INTEGER NOT NULL,
          language TEXT NOT NULL DEFAULT 'en', quiet_start INTEGER NOT NULL DEFAULT 22, quiet_end INTEGER NOT NULL DEFAULT 6,
          verified INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, armed INTEGER NOT NULL DEFAULT 1,
          otp_hash TEXT, otp_expires TEXT, otp_attempts INTEGER NOT NULL DEFAULT 0,
          created_utc TEXT NOT NULL, last_sent_utc TEXT, last_test_utc TEXT, client_hash TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS subs_phone ON subscriptions(phone);
        CREATE TABLE IF NOT EXISTS alert_log(
          id INTEGER PRIMARY KEY AUTOINCREMENT, subscription_id INTEGER, at_utc TEXT NOT NULL,
          kind TEXT NOT NULL, ward TEXT, aqi INTEGER, channel TEXT, status TEXT NOT NULL, detail TEXT);
        CREATE TABLE IF NOT EXISTS otp_sends(phone TEXT NOT NULL, at_utc TEXT NOT NULL);
        """
    )


def normalize_phone(raw: str) -> str:
    text = re.sub(r"[\s().-]", "", (raw or "").strip())
    if text.startswith("00"):
        text = "+" + text[2:]
    if re.fullmatch(r"[6-9]\d{9}", text):
        text = "+91" + text
    elif re.fullmatch(r"0[6-9]\d{9}", text):
        text = "+91" + text[1:]
    elif re.fullmatch(r"91[6-9]\d{9}", text):
        text = "+" + text
    if not re.fullmatch(r"\+[1-9]\d{7,14}", text):
        raise ValueError("Enter a mobile number with its country code, like +91 98xxxxxxxx.")
    if text.startswith("+91") and not re.fullmatch(r"\+91[6-9]\d{9}", text):
        raise ValueError("That does not look like an Indian mobile number.")
    return text


def mask_phone(phone: str) -> str:
    return f"{phone[:3]} •••• ••{phone[-2:]}" if len(phone) > 6 else "••••"


def in_quiet_hours(now: datetime, start: int, end: int) -> bool:
    hour = now.astimezone(IST).hour
    if start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def _hash_code(code: str, sub_id: int) -> str:
    return hashlib.sha256(f"{sub_id}:{code}".encode()).hexdigest()


CATEGORY_NAMES = {
    "en": {"Good": "Good", "Satisfactory": "Satisfactory", "Moderate": "Moderate", "Poor": "Poor", "Very Poor": "Very poor", "Severe": "Severe"},
    "hi": {"Good": "अच्छी", "Satisfactory": "संतोषजनक", "Moderate": "मध्यम", "Poor": "खराब", "Very Poor": "बहुत खराब", "Severe": "गंभीर"},
    "mr": {"Good": "चांगली", "Satisfactory": "समाधानकारक", "Moderate": "मध्यम", "Poor": "वाईट", "Very Poor": "अत्यंत वाईट", "Severe": "तीव्र"},
}
ADVICE = {
    "en": {"mid": "Sensitive people, children and older adults should take it easy outdoors.",
           "high": "Try to keep outdoor activity short, and keep windows closed near busy roads."},
    "hi": {"mid": "संवेदनशील लोग, बच्चे और बुज़ुर्ग बाहर ज़्यादा मेहनत न करें।",
           "high": "बाहर का समय कम रखें और व्यस्त सड़क के पास खिड़कियां बंद रखें।"},
    "mr": {"mid": "संवेदनशील लोक, मुले आणि वृद्धांनी बाहेर जास्त श्रम टाळावेत.",
           "high": "बाहेरचा वेळ कमी ठेवा आणि गजबजलेल्या रस्त्याजवळ खिडक्या बंद ठेवा."},
}
TEMPLATES = {
    "en": "Shwas: air in {ward} is now AQI {aqi} ({category}), above your alert level of {level}. {basis}{advice} Reply STOP to stop these alerts.",
    "hi": "श्वास: {ward} में हवा अब AQI {aqi} ({category}) है, आपके चुने स्तर {level} से ऊपर। {basis}{advice} बंद करने के लिए STOP लिखें।",
    "mr": "श्वास: {ward} मध्ये हवा आता AQI {aqi} ({category}) आहे, तुमच्या निवडलेल्या पातळी {level} पेक्षा जास्त. {basis}{advice} बंद करण्यासाठी STOP लिहा.",
}
BASIS = {
    "en": {"measured": "Based on stations in the ward. ", "estimated": "Estimated from nearby stations. "},
    "hi": {"measured": "वार्ड के स्टेशनों पर आधारित। ", "estimated": "आसपास के स्टेशनों से अनुमानित। "},
    "mr": {"measured": "वॉर्डमधील स्टेशनांवर आधारित. ", "estimated": "जवळच्या स्टेशनांवरून अंदाजित. "},
}
TEST_TEMPLATES = {
    "en": "Shwas: this is a test. You will get a message here when air in {ward} goes above AQI {level}. Reply STOP to stop.",
    "hi": "श्वास: यह एक परीक्षण संदेश है। {ward} में हवा AQI {level} से ऊपर जाने पर आपको यहीं संदेश मिलेगा। बंद करने के लिए STOP लिखें।",
    "mr": "श्वास: हा चाचणी संदेश आहे. {ward} मध्ये हवा AQI {level} च्या वर गेल्यास तुम्हाला इथेच संदेश मिळेल. बंद करण्यासाठी STOP लिहा.",
}
OTP_TEMPLATES = {
    "en": "Shwas: your code is {code}. It works for {minutes} minutes. Do not share it.",
    "hi": "श्वास: आपका कोड {code} है। यह {minutes} मिनट तक मान्य है। इसे किसी को न बताएं।",
    "mr": "श्वास: तुमचा कोड {code} आहे. तो {minutes} मिनिटे चालेल. तो कोणालाही सांगू नका.",
}


def category_for(aqi: int) -> str:
    for upper, name in ((50, "Good"), (100, "Satisfactory"), (200, "Moderate"), (300, "Poor"), (400, "Very Poor")):
        if aqi <= upper:
            return name
    return "Severe"


def alert_text(language, ward_name, aqi, level, basis):
    language = language if language in LANGUAGES else "en"
    category = category_for(aqi)
    return TEMPLATES[language].format(
        ward=ward_name, aqi=aqi, category=CATEGORY_NAMES[language][category], level=level,
        basis=BASIS[language]["estimated" if basis == "estimated" else "measured"],
        advice=ADVICE[language]["high" if aqi > 200 else "mid"])


class PreviewProvider:
    name, live = "preview", False

    def send(self, channel, to, body, template=None):
        log.info("Alert preview (not sent) via %s to %s: %s", channel, mask_phone(to), body)
        return True, "preview", None


class TwilioProvider:
    name, live = "twilio", True

    def __init__(self, env=os.environ, client=None):
        self.sid, self.token = env.get("TWILIO_ACCOUNT_SID"), env.get("TWILIO_AUTH_TOKEN")
        self.sms_from, self.wa_from = env.get("TWILIO_SMS_FROM"), env.get("TWILIO_WHATSAPP_FROM")
        self.wa_template = env.get("TWILIO_WHATSAPP_TEMPLATE_SID")
        self.client = client or httpx

    def configured(self):
        return bool(self.sid and self.token and (self.sms_from or self.wa_from))

    def send(self, channel, to, body, template=None):
        sender = self.wa_from if channel == "whatsapp" else self.sms_from
        if not sender:
            return False, None, f"No {channel} sender is configured."
        if channel == 'whatsapp' and not sender.startswith('whatsapp:'):
            sender = 'whatsapp:' + sender
        data = {"To": f"whatsapp:{to}" if channel == "whatsapp" else to, "From": sender}
        if channel == "whatsapp" and self.wa_template and template is not None:
            data["ContentSid"] = self.wa_template
            data["ContentVariables"] = json.dumps(template)
        else:
            data["Body"] = body
        try:
            response = self.client.post(f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json",
                                        data=data, auth=(self.sid, self.token), timeout=15)
        except httpx.HTTPError as exc:
            return False, None, f"Network error: {exc.__class__.__name__}"
        if response.status_code >= 300:
            try:
                message = response.json().get("message", "")
            except ValueError:
                message = ""
            return False, None, f"Provider refused ({response.status_code}) {message}"[:200]
        return True, response.json().get("sid"), None


def make_provider(env=None):
    if env is None:
        env = {**dotenv_values(BACKEND / '.env'), **os.environ}
    if env.get("SHWAS_ALERTS_PROVIDER") == "twilio":
        provider = TwilioProvider(env)
        if provider.configured():
            return provider
        log.warning("SHWAS_ALERTS_PROVIDER=twilio but credentials are incomplete; running in preview mode.")
    return PreviewProvider()


provider = make_provider()


def prototype_mode():
    return os.environ.get('SHWAS_ALERTS_PROTOTYPE', dotenv_values(BACKEND / '.env').get('SHWAS_ALERTS_PROTOTYPE', '1')) == '1'


def delivery_ready() -> bool:
    return bool(provider.live)


def ward_readings(feature_collection, now=None):
    now = now or _now()
    out = {}
    for feature in (feature_collection or {}).get("features", []):
        p = feature.get("properties", {})
        code, aqi = p.get("ward_code") or p.get("name"), p.get("aqi")
        if code is None or not isinstance(aqi, (int, float)) or isinstance(aqi, bool) or not math.isfinite(aqi) or aqi < 0:
            continue
        stamp = p.get("recorded_at_utc")
        try:
            recorded = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) if stamp else None
        except ValueError:
            recorded = None
        if recorded is not None:
            recorded = recorded if recorded.tzinfo else recorded.replace(tzinfo=timezone.utc)
            if now - recorded > timedelta(hours=MAX_DATA_AGE_HOURS):
                continue
            if recorded > now + timedelta(minutes=5):
                continue
        else:
            continue
        if p.get('basis') not in ('reporting_station_average', 'representative_point_estimate'):
            continue
        out[code] = {"aqi": round(aqi), "name": p.get("name") or code, "recorded_at_utc": _iso(recorded),
                     "basis": "measured" if p.get("basis") == "reporting_station_average" else "estimated"}
    return out


def decide(sub, reading, now):
    if not sub["verified"] or not sub["active"] or reading is None:
        return None
    aqi, level = reading["aqi"], sub["threshold"]
    if not sub["armed"]:
        return "rearm" if aqi <= level - REARM_MARGIN else None
    if aqi < level:
        return None
    if in_quiet_hours(now, sub["quiet_start"], sub["quiet_end"]):
        return None
    last = _parse(sub["last_sent_utc"])
    if last and now - last < timedelta(hours=COOLDOWN_HOURS):
        return None
    return "fire"


def run_once(readings, now=None, send=None):
    now = now or _now()
    send = send or (lambda channel, to, body, template: provider.send(channel, to, body, template))
    report = {"checked": 0, "sent": 0, "failed": 0, "rearmed": 0, "preview": 0}
    with _lock, _db() as db:
        subs = db.execute("SELECT * FROM subscriptions WHERE verified=1 AND active=1").fetchall()
        for sub in subs:
            report["checked"] += 1
            reading = readings.get(sub["ward"])
            action = decide(sub, reading, now)
            if action == "rearm":
                db.execute("UPDATE subscriptions SET armed=1 WHERE id=?", (sub["id"],))
                report["rearmed"] += 1
            elif action == "fire":
                name = sub["ward_name"] or reading["name"]
                body = alert_text(sub["language"], name, reading["aqi"], sub["threshold"], reading["basis"])
                variables = {"1": name, "2": str(reading["aqi"]), "3": CATEGORY_NAMES[sub["language"]][category_for(reading["aqi"])], "4": str(sub["threshold"])}
                ok, ref, error = send(sub["channel"], sub["phone"], body, variables)
                db.execute("INSERT INTO alert_log(subscription_id,at_utc,kind,ward,aqi,channel,status,detail) VALUES(?,?,?,?,?,?,?,?)",
                           (sub["id"], _iso(now), "alert", sub["ward"], reading["aqi"], sub["channel"], "preview" if ok and not provider.live else "sent" if ok else "failed", ref or error))
                if ok and provider.live:
                    db.execute("UPDATE subscriptions SET armed=0,last_sent_utc=? WHERE id=?", (_iso(now), sub["id"]))
                    report["sent"] += 1
                elif ok:
                    report['preview'] += 1
                else:
                    report["failed"] += 1
    return report


class AlertWorker:
    def __init__(self, ward_source, interval=None):
        self.ward_source = ward_source
        self.interval = interval or int(os.environ.get("SHWAS_ALERT_INTERVAL_SECONDS", "600"))
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="shwas-alerts")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        self._stop.wait(60)
        while not self._stop.is_set():
            try:
                report = run_once(ward_readings(self.ward_source()))
                if report["sent"] or report["failed"]:
                    log.info("Alert cycle: %s", report)
            except Exception:
                log.exception("Alert cycle failed; will retry")
            self._stop.wait(self.interval)


router = APIRouter(prefix="/api/v2/alerts", tags=["alerts"])
ward_lookup = lambda code: None
ward_source = lambda: {'features': []}


def configure(lookup, readings_source=None):
    global ward_lookup, ward_source
    ward_lookup = lookup
    if readings_source is not None:
        ward_source = readings_source


def area_update(sub):
    """Personalise a pilot update with qualified area readings, never the slider value."""
    name = sub['ward_name'] or sub['ward']
    language = sub['language']
    try:
        reading = ward_readings(ward_source()).get(sub['ward'])
    except Exception:
        log.exception('Area update could not read the current ward snapshot')
        reading = None
    if not reading:
        return {
            'en': 'Shwas pilot: personalised updates for {ward}. Alert level: AQI {level}. Current area readings are being refreshed. Manage preferences in Shwas.',
            'hi': 'श्वास पायलट: {ward} के लिए अपडेट। अलर्ट स्तर: AQI {level}। ताज़ा रीडिंग अपडेट हो रही है। श्वास में सेटिंग बदलें।',
            'mr': 'श्वास पायलट: {ward} साठी अपडेट. सूचना पातळी: AQI {level}. ताज्या नोंदी अपडेट होत आहेत. श्वासमध्ये सेटिंग बदला.',
        }[language].format(ward=name, level=sub['threshold'])
    stamp = _parse(reading['recorded_at_utc']).astimezone(IST).strftime('%d %b, %I:%M %p')
    category = CATEGORY_NAMES[language][category_for(reading['aqi'])]
    lead = {
        'en': 'Shwas pilot: {ward}. Latest AQI {aqi} ({category}), as of {stamp} IST. ',
        'hi': 'श्वास पायलट: {ward}। ताज़ा AQI {aqi} ({category}), {stamp} IST। ',
        'mr': 'श्वास पायलट: {ward}. ताजा AQI {aqi} ({category}), {stamp} IST. ',
    }[language].format(ward=name, aqi=reading['aqi'], category=category, stamp=stamp)
    advice = ADVICE[language]['high' if reading['aqi'] > 200 else 'mid'] if reading['aqi'] > 100 else ''
    return lead + BASIS[language][reading['basis']] + advice + ' ' + {
        'en': 'Your alert level is AQI {level}. Manage alerts in Shwas.',
        'hi': 'आपका अलर्ट स्तर AQI {level} है। श्वास में अलर्ट बदलें।',
        'mr': 'तुमची सूचना पातळी AQI {level} आहे. श्वासमध्ये सूचना बदला.',
    }[language].format(level=sub['threshold'])


class SubscribeBody(BaseModel):
    phone: str = Field(max_length=32)
    channel: str = "whatsapp"
    ward: str = Field(min_length=1, max_length=40)
    threshold: int = Field(ge=MIN_LEVEL, le=MAX_LEVEL)
    language: str = "en"
    quiet_start: int = Field(default=DEFAULT_QUIET[0], ge=0, le=23)
    quiet_end: int = Field(default=DEFAULT_QUIET[1], ge=0, le=23)


class VerifyBody(BaseModel):
    token: str = Field(max_length=64)
    code: str = Field(min_length=6, max_length=6)


class TokenBody(BaseModel):
    token: str = Field(max_length=64)


class UpdateBody(TokenBody):
    threshold: Optional[int] = Field(default=None, ge=MIN_LEVEL, le=MAX_LEVEL)
    ward: Optional[str] = Field(default=None, max_length=40)
    language: Optional[str] = None
    channel: Optional[str] = None
    quiet_start: Optional[int] = Field(default=None, ge=0, le=23)
    quiet_end: Optional[int] = Field(default=None, ge=0, le=23)


class PreviewBody(BaseModel):
    ward_name: str = Field(default="your ward", max_length=60)
    language: str = "en"
    threshold: int = Field(default=201, ge=MIN_LEVEL, le=MAX_LEVEL)
    aqi: Optional[int] = Field(default=None, ge=0, le=MAX_LEVEL)


def _public(row):
    return {"id": row["id"], "phone_masked": mask_phone(row["phone"]), "channel": row["channel"], "ward": row["ward"],
            "ward_name": row["ward_name"], "threshold": row["threshold"], "language": row["language"],
            "quiet_start": row["quiet_start"], "quiet_end": row["quiet_end"], "verified": bool(row["verified"]),
            "active": bool(row["active"]), "armed": bool(row["armed"]), "last_sent_utc": row["last_sent_utc"]}


def _owned(db, sub_id, token):
    row = db.execute("SELECT * FROM subscriptions WHERE id=?", (sub_id,)).fetchone()
    if not row or not secrets.compare_digest(row["token"].encode(), (token or "").encode()):
        raise HTTPException(404, "Subscription not found.")
    return row


def _check_choices(channel=None, language=None, ward=None):
    if channel is not None and channel not in CHANNELS:
        raise HTTPException(422, "Choose WhatsApp or SMS.")
    if language is not None and language not in LANGUAGES:
        raise HTTPException(422, "Choose English, Hindi or Marathi.")
    if ward is not None and ward_lookup(ward) is None:
        raise HTTPException(422, "Unknown ward.")


def _send_otp(db, sub):
    code = f"{secrets.randbelow(1_000_000):06d}"
    since = _iso(_now() - timedelta(hours=1))
    if db.execute("SELECT COUNT(*) FROM otp_sends WHERE phone=? AND at_utc>?", (sub["phone"], since)).fetchone()[0] >= OTP_PER_PHONE_PER_HOUR:
        raise HTTPException(429, "Too many codes requested for this number. Please try again in an hour.")
    ok, _, error = provider.send(sub["channel"], sub["phone"], OTP_TEMPLATES[sub["language"]].format(code=code, minutes=OTP_MINUTES), {"1": code})
    if not ok:
        log.warning("OTP send failed: %s", error)
        raise HTTPException(502, "We could not send the code just now. Please try again in a minute.")
    db.execute("INSERT INTO otp_sends VALUES(?,?)", (sub["phone"], _iso(_now())))
    db.execute("UPDATE subscriptions SET otp_hash=?,otp_expires=?,otp_attempts=0 WHERE id=?",
               (_hash_code(code, sub["id"]), _iso(_now() + timedelta(minutes=OTP_MINUTES)), sub["id"]))
    return code


@router.get("/options")
def options():
    return {"channels": list(CHANNELS), "languages": list(LANGUAGES), "levels": LEVELS, "min_level": MIN_LEVEL, "max_level": MAX_LEVEL,
            "default_quiet_hours_ist": list(DEFAULT_QUIET), "cooldown_hours": COOLDOWN_HOURS, "rearm_margin": REARM_MARGIN,
            "delivery_ready": delivery_ready(), "provider": provider.name,
            "prototype_mode": prototype_mode(), "verification_required": not prototype_mode(),
            "note": None if delivery_ready() else "Preview mode: alerts are saved, but messages are not being sent yet."}


@router.post("/preview")
def preview(body: PreviewBody):
    _check_choices(language=body.language)
    aqi = max(body.threshold, min(MAX_LEVEL, body.aqi if body.aqi is not None else body.threshold + 12))
    return {"text": alert_text(body.language, body.ward_name, aqi, body.threshold, "measured"), "example": True}


@router.post("/subscriptions", status_code=201)
def subscribe(body: SubscribeBody, request: Request):
    _check_choices(body.channel, body.language, body.ward)
    try:
        phone = normalize_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    client = _client_hash(request)
    ward_name = ward_lookup(body.ward)
    with _lock, _db() as db:
        since = _iso(_now() - timedelta(hours=1))
        if db.execute("SELECT COUNT(*) FROM subscriptions WHERE client_hash=? AND created_utc>?", (client, since)).fetchone()[0] >= SIGNUPS_PER_CLIENT_PER_HOUR:
            raise HTTPException(429, "Too many sign-ups from this device. Please try again later.")
        existing = db.execute("SELECT * FROM subscriptions WHERE phone=? AND ward=? AND channel=? AND active=1", (phone, body.ward, body.channel)).fetchone()
        token = secrets.token_hex(16)
        if existing and existing["verified"]:
            raise HTTPException(409, "This number already has alerts for this ward. Use the link in your settings to change them.")
        if existing:
            db.execute("DELETE FROM subscriptions WHERE id=?", (existing["id"],))
        cursor = db.execute(
            "INSERT INTO subscriptions(token,phone,channel,ward,ward_name,threshold,language,quiet_start,quiet_end,created_utc,client_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (token, phone, body.channel, body.ward, ward_name, body.threshold, body.language, body.quiet_start, body.quiet_end, _iso(_now()), client))
        sub = db.execute("SELECT * FROM subscriptions WHERE id=?", (cursor.lastrowid,)).fetchone()
        code = None
        if prototype_mode():
            db.execute("UPDATE subscriptions SET verified=1 WHERE id=?", (sub['id'],))
            sub = db.execute("SELECT * FROM subscriptions WHERE id=?", (sub['id'],)).fetchone()
        else:
            try:
                code = _send_otp(db, sub)
            except HTTPException:
                db.execute("DELETE FROM subscriptions WHERE id=?", (sub["id"],))
                db.commit()
                raise
    result = {**_public(sub), "token": token, "status": "active" if sub['verified'] else "pending_verification", "delivery_ready": delivery_ready()}
    if sub['verified']:
        try:
            result['welcome'] = send_test(sub['id'], TokenBody(token=token))
        except HTTPException as exc:
            result['welcome'] = {'status': 'failed', 'detail': exc.detail}
    if code and not delivery_ready() and os.environ.get("SHWAS_ALERTS_DEV_CODES") == "1":
        result["dev_code"] = code
    return result


@router.post("/subscriptions/{sub_id}/verify")
def verify(sub_id: int, body: VerifyBody):
    with _lock, _db() as db:
        sub = _owned(db, sub_id, body.token)
        if sub["verified"]:
            return _public(sub)
        if sub["otp_attempts"] >= OTP_ATTEMPTS:
            raise HTTPException(429, "Too many wrong codes. Please ask for a new code.")
        expired = not sub["otp_expires"] or _parse(sub["otp_expires"]) < _now()
        good = sub["otp_hash"] and hmac.compare_digest(sub["otp_hash"], _hash_code(body.code, sub_id))
        if expired or not good:
            db.execute("UPDATE subscriptions SET otp_attempts=otp_attempts+1 WHERE id=?", (sub_id,))
            db.commit()
            raise HTTPException(422, "That code has expired. Ask for a new one." if expired else "That code is not right. Please check and try again.")
        db.execute("UPDATE subscriptions SET verified=1,otp_hash=NULL,otp_expires=NULL WHERE id=?", (sub_id,))
        return _public(db.execute("SELECT * FROM subscriptions WHERE id=?", (sub_id,)).fetchone())


@router.post("/subscriptions/{sub_id}/resend")
def resend(sub_id: int, body: TokenBody):
    with _lock, _db() as db:
        sub = _owned(db, sub_id, body.token)
        if sub["verified"]:
            raise HTTPException(409, "This number is already verified.")
        code = _send_otp(db, sub)
    result = {"status": "sent", "delivery_ready": delivery_ready()}
    if not delivery_ready() and os.environ.get("SHWAS_ALERTS_DEV_CODES") == "1":
        result["dev_code"] = code
    return result


@router.get("/subscriptions/{sub_id}")
def read_subscription(sub_id: int, response: Response, token: str | None = None, x_subscription_token: str | None = Header(None)):
    # Keep query tokens compatible with earlier clients; new clients use a header
    # so management credentials do not enter URLs and server access logs.
    response.headers['Cache-Control'] = 'no-store'
    with _db() as db:
        return _public(_owned(db, sub_id, x_subscription_token or token))


@router.post("/subscriptions/{sub_id}/update")
def update_subscription(sub_id: int, body: UpdateBody):
    _check_choices(body.channel, body.language, body.ward)
    with _lock, _db() as db:
        sub = _owned(db, sub_id, body.token)
        if not sub["verified"]:
            raise HTTPException(409, "Verify your number first.")
        changes = {k: v for k, v in body.model_dump(exclude={"token"}).items() if v is not None}
        if "channel" in changes and changes["channel"] != sub["channel"]:
            raise HTTPException(422, "To switch between WhatsApp and SMS, set up a new alert.")
        if "ward" in changes:
            changes["ward_name"] = ward_lookup(changes["ward"])
        if changes:
            if "threshold" in changes or "ward" in changes:
                changes["armed"] = 1
            db.execute(f"UPDATE subscriptions SET {','.join(k + '=?' for k in changes)} WHERE id=?", (*changes.values(), sub_id))
        return _public(db.execute("SELECT * FROM subscriptions WHERE id=?", (sub_id,)).fetchone())


@router.post("/subscriptions/{sub_id}/test")
def send_test(sub_id: int, body: TokenBody):
    with _lock, _db() as db:
        sub = _owned(db, sub_id, body.token)
        if not sub["verified"]:
            raise HTTPException(409, "Verify your number first.")
        last = _parse(sub["last_test_utc"])
        if last and _now() - last < timedelta(hours=1):
            raise HTTPException(429, "A test message was sent a moment ago. Please wait before sending another.")
        name = sub["ward_name"] or sub["ward"]
        text = area_update(sub)
        if prototype_mode() and sub['channel'] == 'whatsapp' and not provider.live:
            # A local pilot can use the person's signed-in WhatsApp app. This
            # prepares a message; only WhatsApp can confirm a manual send.
            return {'status': 'manual', 'text': text,
                    'whatsapp_url': 'https://wa.me/' + sub['phone'].lstrip('+') + '?' + urlencode({'text': text})}
        ok, _, error = provider.send(sub["channel"], sub["phone"], text, {"1": name, "2": "—", "3": "test", "4": str(sub["threshold"])})
        if not ok:
            raise HTTPException(502, "The test message could not be sent just now.")
        if provider.live:
            db.execute("UPDATE subscriptions SET last_test_utc=? WHERE id=?", (_iso(_now()), sub_id))
        db.execute("INSERT INTO alert_log(subscription_id,at_utc,kind,ward,channel,status) VALUES(?,?,?,?,?,?)",
                   (sub_id, _iso(_now()), "test", sub["ward"], sub["channel"], "sent" if provider.live else "preview"))
    return {"status": "sent" if provider.live else "preview", "text": text if not provider.live else None}


@router.post("/subscriptions/{sub_id}/unsubscribe")
def unsubscribe(sub_id: int, body: TokenBody):
    with _lock, _db() as db:
        _owned(db, sub_id, body.token)
        db.execute("DELETE FROM subscriptions WHERE id=?", (sub_id,))
        db.execute("UPDATE alert_log SET detail=NULL WHERE subscription_id=?", (sub_id,))
    return {"status": "unsubscribed"}


def twilio_signature(auth_token: str, url: str, params: dict) -> str:
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    return base64.b64encode(hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


@router.post("/webhooks/twilio")
async def inbound(request: Request):
    settings = {**dotenv_values(BACKEND / '.env'), **os.environ}
    auth = settings.get("TWILIO_AUTH_TOKEN")
    if not auth:
        raise HTTPException(404, "Not found.")
    form = dict((await request.form()).items())
    url = settings.get("SHWAS_PUBLIC_URL", "").rstrip("/") + request.url.path
    if not hmac.compare_digest(twilio_signature(auth, url, form), request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403, "Not allowed.")
    body = str(form.get("Body", "")).strip().upper()
    sender = str(form.get("From", "")).replace("whatsapp:", "")
    if body in {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "रोको", "बंद"}:
        with _lock, _db() as db:
            db.execute("DELETE FROM subscriptions WHERE phone=?", (sender,))
    return {"ok": True}

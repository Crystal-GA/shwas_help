"""Officer-entered operating facts. No assumed fleet or water inventory."""

from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Location(Strict):
    latitude: float = Field(ge=18.85, le=19.35)
    longitude: float = Field(ge=72.75, le=73.05)


class Window(Strict):
    window_start: AwareDatetime
    window_end: AwareDatetime

    @model_validator(mode="after")
    def window(self):
        hours = (self.window_end - self.window_start).total_seconds() / 3600
        if not 0 < hours <= 24:
            raise ValueError("Use an operating window of at most 24 hours.")
        return self


class Resource(Strict):
    name: str = Field(min_length=2, max_length=180)
    ward: str = Field(min_length=1, max_length=12)
    evidence_reference: str = Field(min_length=5, max_length=1000)
    verified_at: AwareDatetime
    active: bool = True

    @model_validator(mode="after")
    def no_future_verification(self):
        if self.verified_at > datetime.now(timezone.utc):
            raise ValueError("Verification cannot be dated in the future.")
        return self


class Job(Resource, Window):
    start: Location
    end: Location
    width_m: float = Field(gt=0, le=30)
    application_l_m2: float = Field(gt=0, le=5)
    passes: int = Field(default=1, ge=1, le=1)
    service_speed_kph: float = Field(gt=0, le=20)
    dust_confirmed: bool = False
    swept_at: AwareDatetime | None = None
    truck_access_confirmed: bool = False
    sensitive_receptor: bool = False
    # This is an explicit operational priority, not a predicted health benefit.
    priority: int = Field(default=3, ge=1, le=5)

    @model_validator(mode="after")
    def sweep_time(self):
        if self.swept_at and self.swept_at > datetime.now(timezone.utc):
            raise ValueError("Only completed sweeping may be recorded.")
        return self


class Vehicle(Resource, Window):
    depot: Location
    capacity_l: float = Field(gt=0, le=30000)
    delivery_l_min: float | None = Field(default=None, gt=0, le=5000)
    # Initial water is deliberately zero: every trip starts with a verified refill.
    available: bool = True


class WaterSource(Resource, Window):
    location: Location
    water_type: Literal["treated", "permitted_nonpotable"]
    suitable_for_road_washing: bool = False
    available_l: float = Field(gt=0, le=1000000)
    filling_l_min: float = Field(gt=0, le=5000)


class PlanRequest(Window):
    ward: str = Field(min_length=1, max_length=12)


class Approval(Strict):
    officer: str = Field(min_length=2, max_length=120)
    route_and_access_checked: bool
    weather_checked: bool
    water_and_fleet_confirmed: bool


class Cancellation(Strict):
    officer: str = Field(min_length=2, max_length=120)
    reason: str = Field(min_length=5, max_length=1000)


class ShiftUpdate(Strict):
    revision: int = Field(ge=0)
    job_id: str = Field(min_length=1, max_length=64)
    action: Literal["underway", "blocked", "cleared", "returned", "not_departed"]
    cause: Literal["road", "vehicle", "water"] = "road"
    officer: str = Field(min_length=2, max_length=120)
    reference: str = Field(min_length=5, max_length=1000)


class ShiftReplan(Strict):
    revision: int = Field(ge=0)
    officer: str = Field(min_length=2, max_length=120)
    reason: str = Field(min_length=5, max_length=1000)


class ShiftApproval(Approval):
    proposal_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=0)


class Completion(Strict):
    job_id: str
    actual_start: AwareDatetime
    actual_end: AwareDatetime
    actual_water_l: float = Field(ge=0, le=30000)
    distance_km: float = Field(ge=0, le=500)
    evidence_reference: str = Field(min_length=5, max_length=1000)
    officer: str = Field(min_length=2, max_length=120)

    @model_validator(mode="after")
    def times(self):
        if self.actual_end <= self.actual_start or self.actual_end > datetime.now(
            timezone.utc
        ):
            raise ValueError("Record a completed job with valid actual times.")
        return self


class TrialObservation(Strict):
    sample_id: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    job_id: str
    location: Location
    area: Literal["treated", "control"]
    phase: Literal["before", "after"]
    observed_at: AwareDatetime
    pm25: float | None = Field(default=None, ge=0, le=10000)
    pm10: float | None = Field(default=None, ge=0, le=10000)
    unit: Literal["ug/m3"] = "ug/m3"
    instrument_id: str = Field(min_length=2, max_length=120)
    calibration_reference: str = Field(min_length=5, max_length=1000)
    evidence_reference: str = Field(min_length=5, max_length=1000)
    conditions: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def measured(self):
        if self.pm25 is None and self.pm10 is None:
            raise ValueError("Record at least one measured particulate concentration.")
        if self.observed_at > datetime.now(timezone.utc):
            raise ValueError("A field observation cannot be in the future.")
        return self


MODELS = {"jobs": Job, "vehicles": Vehicle, "water": WaterSource}

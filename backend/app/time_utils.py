"""Normalize source timestamps without discarding their explicit UTC offsets."""

from datetime import datetime, timezone


def utc_datetime(value):
    if not isinstance(value, datetime):
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def utc_naive(value):
    """MySQL DATETIME columns in Shwas store naive UTC."""
    return utc_datetime(value).replace(tzinfo=None)

"""Validate legacy CSV rows before any write.

This module never touches the database. It checks each row in
isolation and across the file, and returns a report that names
every problem by row number, legacy id, field and message.
Row numbers count data rows starting at 1, so the first data
row after the header is row 1.
"""

import re

RECORD_TYPES = ("carrier", "truck", "driver", "load")

REQUIRED_FIELDS = {
    "truck": ("unit_number", "carrier_mc", "hub_code", "status"),
    "carrier": (
        "name",
        "mc_number",
        "lanes",
        "capacity_trucks",
        "rate_per_mile",
        "compliance_status",
    ),
    "load": (
        "reference",
        "origin",
        "destination",
        "lane",
        "weight_lbs",
        "rate_usd",
        "status",
    ),
    "driver": ("name", "phone", "carrier_mc", "truck_unit"),
}

STATUS_VALUES = {
    "truck": ("available", "on_load", "maintenance", "offline"),
    "load": (
        "posted",
        "assigned",
        "picked_up",
        "in_transit",
        "delivered",
        "invoiced",
    ),
    "driver": ("available", "on_load", "off_duty"),
}

LANE_RE = re.compile(r"^[A-Z]{3}-[A-Z]{3}$")
INT_RE = re.compile(r"^[+-]?\d+$")


def _clean(value):
    """Return a stripped string, or an empty string for a blank value."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return value


def _is_blank(value):
    """Return True when a value is missing or blank."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    return False


def _parse_int(value):
    """Parse an integer value, returning None when it is not an integer."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        return None
    text = str(value).strip()
    if not INT_RE.match(text):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _parse_number(value):
    """Parse a number value, returning None when it is not a number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def validate_rows(rows):
    """Validate a list of legacy CSV row dicts.

    Returns a report dict with total, valid, invalid and errors.
    Each error holds row, legacy_id, field and message. No row
    is written anywhere by this function.
    """
    errors = []
    invalid_rows = set()
    seen_legacy_ids = set()
    total = len(rows)

    for index, raw_row in enumerate(rows, start=1):
        row = {}
        for key, value in (raw_row or {}).items():
            clean_key = key.strip() if isinstance(key, str) else key
            row[clean_key] = _clean(value)

        legacy_id = row.get("legacy_id", "")

        def add_error(field, message):
            errors.append(
                {
                    "row": index,
                    "legacy_id": legacy_id,
                    "field": field,
                    "message": message,
                }
            )
            invalid_rows.add(index)

        if _is_blank(legacy_id):
            add_error("legacy_id", "Legacy id is required")
        elif legacy_id in seen_legacy_ids:
            add_error("legacy_id", "Duplicate legacy id in file")
        else:
            seen_legacy_ids.add(legacy_id)

        record_type = row.get("record_type", "")
        if _is_blank(record_type):
            add_error("record_type", "Record type is required")
            continue
        if record_type not in RECORD_TYPES:
            add_error("record_type", "Unknown record type")
            continue

        for field in REQUIRED_FIELDS[record_type]:
            if _is_blank(row.get(field)):
                add_error(field, "Field is required")

        status = row.get("status", "")
        if record_type in STATUS_VALUES and not _is_blank(status):
            if status not in STATUS_VALUES[record_type]:
                add_error("status", "Unknown status for this record type")

        if record_type == "load":
            lane = row.get("lane", "")
            if not _is_blank(lane) and not LANE_RE.match(lane):
                add_error(
                    "lane", "Lane must be two 3 letter codes joined by a dash"
                )
            weight = _parse_int(row.get("weight_lbs"))
            if not _is_blank(row.get("weight_lbs")):
                if weight is None or weight <= 0:
                    add_error("weight_lbs", "Weight must be a positive integer")
            rate = _parse_number(row.get("rate_usd"))
            if not _is_blank(row.get("rate_usd")):
                if rate is None or rate < 0:
                    add_error("rate_usd", "Rate must be a number zero or more")

        if record_type == "carrier":
            capacity = _parse_int(row.get("capacity_trucks"))
            if not _is_blank(row.get("capacity_trucks")):
                if capacity is None or capacity < 0:
                    add_error(
                        "capacity_trucks",
                        "Capacity must be a non negative integer",
                    )
            rate = _parse_number(row.get("rate_per_mile"))
            if not _is_blank(row.get("rate_per_mile")):
                if rate is None or rate < 0:
                    add_error(
                        "rate_per_mile", "Rate must be a number zero or more"
                    )
            if _is_blank(row.get("mc_number")):
                add_error("mc_number", "MC number is required")

    valid = total - len(invalid_rows)
    return {
        "total": total,
        "valid": valid,
        "invalid": len(invalid_rows),
        "errors": errors,
    }

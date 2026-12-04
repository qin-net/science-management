"""RFC 5545 calendar export for a project's meetings (specs/meeting-calendar-export.md)."""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

MAX_LINE_OCTETS = 75
MAX_EVENTS = 5000
DEFAULT_DURATION_MINUTES = 60
PRODID = "-//ResearchOS//Meetings//EN"


class CalendarEvent(NamedTuple):
    """One VEVENT: an effective occurrence or a one-off meeting, already in the future."""

    uid: uuid.UUID
    title: str
    location: str | None
    starts_at: datetime
    duration_minutes: int | None


def escape_text(value: str) -> str:
    """Escape a TEXT property value: backslash first, then the delimiters, then line breaks."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
    )


def _fold_units(value: str) -> list[str]:
    """Split into characters, keeping a backslash and the character it escapes together."""
    units: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "\\" and index + 1 < len(value):
            units.append(value[index : index + 2])
            index += 2
        else:
            units.append(value[index])
            index += 1
    return units


def fold_line(line: str) -> str:
    """Fold one content line at 75 octets, never splitting a UTF-8 character."""
    units = _fold_units(line)
    if not units:
        return ""
    segments: list[str] = []
    current: list[str] = []
    size = 0
    limit = MAX_LINE_OCTETS
    for unit in units:
        width = len(unit.encode("utf-8"))
        if current and size + width > limit:
            segments.append("".join(current))
            current = [unit]
            size = 1 + width  # the continuation line starts with one space
            limit = MAX_LINE_OCTETS - 1
        else:
            current.append(unit)
            size += width
    segments.append("".join(current))
    return "\r\n ".join(segments)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def format_utc(value: datetime) -> str:
    return _utc(value).strftime("%Y%m%dT%H%M%SZ")


def _event_lines(event: CalendarEvent, stamp: str) -> list[str]:
    minutes = (
        event.duration_minutes
        if event.duration_minutes is not None
        else DEFAULT_DURATION_MINUTES
    )
    end = _utc(event.starts_at) + timedelta(minutes=minutes)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event.uid}@researchos",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{format_utc(event.starts_at)}",
        f"DTEND:{format_utc(end)}",
        f"SUMMARY:{escape_text(event.title)}",
    ]
    if event.location:
        lines.append(f"LOCATION:{escape_text(event.location)}")
    lines.append("END:VEVENT")
    return lines


def render_calendar(events: Iterable[CalendarEvent], now: datetime | None = None) -> str:
    """A complete VCALENDAR, CRLF-terminated, with each content line folded."""
    stamp = format_utc(now if now is not None else datetime.now(UTC))
    ordered = sorted(events, key=lambda item: (_utc(item.starts_at), str(item.uid)))[:MAX_EVENTS]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for event in ordered:
        lines.extend(_event_lines(event, stamp))
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold_line(line) for line in lines) + "\r\n"

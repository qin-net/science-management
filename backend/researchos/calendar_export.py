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


class CalendarImportError(ValueError):
    """The imported text is not a supported one-off VCALENDAR."""


class ImportedCalendarEvent(NamedTuple):
    uid: str | None
    title: str
    location: str | None
    starts_at: datetime
    duration_minutes: int | None


MAX_IMPORT_EVENTS = 100
MAX_IMPORT_CHARS = 1_000_000
_UNSUPPORTED_RECURRENCE = ("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID")


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape(value: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            nxt = value[index + 1]
            out.append("\n" if nxt in "nN" else nxt)
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _property(line: str) -> tuple[str, dict[str, str], str]:
    head, separator, value = line.partition(":")
    if not separator:
        raise CalendarImportError("a calendar line has no value")
    parts = head.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, item = part.partition("=")
        params[key.upper()] = item.strip('"')
    return name, params, value


def _datetime(value: str, params: dict[str, str], field: str) -> datetime:
    if params.get("VALUE", "").upper() == "DATE" or len(value) == 8:
        raise CalendarImportError(f"{field} must be a date-time, not an all-day date")
    if params.get("TZID"):
        raise CalendarImportError(f"{field} with TZID is not supported; export in UTC")
    if not value.endswith(("Z", "z")):
        raise CalendarImportError(f"{field} must be UTC (ending in Z)")
    try:
        parsed = datetime.strptime(value[:-1], "%Y%m%dT%H%M%S")
    except ValueError as exc:
        raise CalendarImportError(f"{field} is not a valid UTC timestamp") from exc
    return parsed.replace(tzinfo=UTC)


def _duration(value: str) -> int:
    # Only the common minute/hour form and whole days are accepted.
    text = value.strip().upper()
    if text.startswith("P") and text.endswith("D") and text[1:-1].isdigit():
        return int(text[1:-1]) * 1440
    if not text.startswith("PT"):
        raise CalendarImportError("DURATION must use PT#H#M or P#D")
    body = text[2:]
    hours = minutes = 0
    if "H" in body:
        head, body = body.split("H", 1)
        if not head.isdigit():
            raise CalendarImportError("DURATION hours are invalid")
        hours = int(head)
    if body.endswith("M") and body[:-1].isdigit():
        minutes = int(body[:-1])
    elif body:
        raise CalendarImportError("DURATION minutes are invalid")
    return hours * 60 + minutes or DEFAULT_DURATION_MINUTES


def parse_calendar(text: str) -> list[ImportedCalendarEvent]:
    """Parse one-off UTC VEVENTs. Recurrence and local time zones are rejected explicitly."""
    if len(text) > MAX_IMPORT_CHARS:
        raise CalendarImportError("the calendar file is too large")
    lines = _unfold(text)
    if not any(line.strip().upper() == "BEGIN:VCALENDAR" for line in lines):
        raise CalendarImportError("the text is not a VCALENDAR")
    found: list[ImportedCalendarEvent] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        name, params, value = _property(stripped)
        if name == "BEGIN" and value.upper() == "VEVENT":
            current = {}
            continue
        if name == "END" and value.upper() == "VEVENT":
            if current is None:
                raise CalendarImportError("a VEVENT ended without starting")
            for unsupported in _UNSUPPORTED_RECURRENCE:
                if unsupported in current:
                    raise CalendarImportError(
                        "recurring events are not supported; import one-off meetings only"
                    )
            if "DTSTART" not in current or "SUMMARY" not in current:
                raise CalendarImportError("each VEVENT needs DTSTART and SUMMARY")
            start_params, start_value = current["DTSTART"]
            starts_at = _datetime(start_value, start_params, "DTSTART")
            if "DTEND" in current:
                end_params, end_value = current["DTEND"]
                end = _datetime(end_value, end_params, "DTEND")
                minutes = int((end - starts_at).total_seconds() // 60)
                if minutes <= 0:
                    raise CalendarImportError("DTEND must be after DTSTART")
            elif "DURATION" in current:
                minutes = _duration(current["DURATION"][1])
            else:
                minutes = DEFAULT_DURATION_MINUTES
            title = _unescape(current["SUMMARY"][1]).strip()
            if not title or len(title) > 200:
                raise CalendarImportError("SUMMARY must be 1 to 200 characters")
            location = (
                _unescape(current["LOCATION"][1]).strip() if "LOCATION" in current else None
            )
            if location and len(location) > 200:
                raise CalendarImportError("LOCATION must be at most 200 characters")
            uid = _unescape(current["UID"][1]).strip() if "UID" in current else None
            found.append(
                ImportedCalendarEvent(
                    uid=uid or None,
                    title=title,
                    location=location,
                    starts_at=starts_at,
                    duration_minutes=minutes,
                )
            )
            if len(found) > MAX_IMPORT_EVENTS:
                raise CalendarImportError(f"at most {MAX_IMPORT_EVENTS} events can be imported")
            current = None
            continue
        if current is not None:
            if name in current:
                raise CalendarImportError(f"{name} appears twice in one VEVENT")
            current[name] = (params, value)
    if current is not None:
        raise CalendarImportError("a VEVENT is missing its END")
    if not found:
        raise CalendarImportError("the calendar has no events")
    return found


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

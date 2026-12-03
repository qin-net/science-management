function zonedParts(iso: string, timeZone: string | undefined, includeOffset: boolean) {
  return Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    ...(includeOffset ? { timeZoneName: "shortOffset" } : {}),
  }).formatToParts(new Date(iso)).map(({ type, value }) => [type, value]));
}

export function toMeetingLocalInput(iso: string, timeZone?: string | null) {
  const { year, month, day, hour, minute } = zonedParts(iso, timeZone ?? undefined, false);
  return `${year}-${month}-${day}T${hour}:${minute}`;
}

export function meetingZoneLabel(iso: string, timeZone: string) {
  const { year, month, day, hour, minute, timeZoneName } = zonedParts(iso, timeZone, true);
  return `${year}-${month}-${day} ${hour}:${minute} ${timeZoneName} · ${timeZone}`;
}

/** Offset of `timeZone` from UTC, in milliseconds, at one instant. */
function zoneOffsetMs(instant: number, timeZone: string): number {
  const { year, month, day, hour, minute } = zonedParts(new Date(instant).toISOString(), timeZone, false);
  const asUtc = Date.UTC(
    Number(year), Number(month) - 1, Number(day), Number(hour), Number(minute), 0,
  );
  return asUtc - instant;
}

/**
 * Convert a "YYYY-MM-DDTHH:mm" wall time in `timeZone` to an absolute ISO instant.
 * The browser's own zone is not used. DST gaps resolve to the offset in effect after the jump.
 */
export function zonedInputToIso(local: string, timeZone: string): string {
  const wall = `${local}${local.length === 16 ? ":00" : ""}Z`;
  const guess = Date.parse(wall);
  if (Number.isNaN(guess)) return new Date(local).toISOString();
  const first = guess - zoneOffsetMs(guess, timeZone);
  const corrected = guess - zoneOffsetMs(first, timeZone);
  return new Date(corrected).toISOString();
}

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

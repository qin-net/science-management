/** DOM Range measures UTF-16 units, while the notes API uses Python code-point offsets. */
export function codePointRange(text: string, a: number, b: number): [number, number] | null {
  const start = Math.min(a, b);
  const end = Math.max(a, b);
  if (start < 0 || end > text.length || start === end) return null;
  let units = 0;
  let points = 0;
  let first = -1;
  for (const char of text) {
    if (units === start) first = points;
    units += char.length;
    points++;
    if (units >= end) return units === end && first >= 0 ? [first, points] : null;
  }
  return null;
}

export function markedText(text: string, ranges: { start: number; end: number }[]) {
  if (ranges.length === 0) return [{ text, marked: false }];
  const chars = Array.from(text);
  const sorted = [...ranges].sort((a, b) => a.start - b.start);
  const parts: { text: string; marked: boolean }[] = [];
  let at = 0;
  for (const { start, end } of sorted) {
    if (start < 0 || end <= start || end > chars.length) {
      continue;
    }
    if (start < at) {
      if (end > at) {
        parts[parts.length - 1].text += chars.slice(at, end).join("");
        at = end;
      }
      continue;
    }
    if (start > at) {
      parts.push({ text: chars.slice(at, start).join(""), marked: false });
    }
    parts.push({ text: chars.slice(start, end).join(""), marked: true });
    at = end;
  }
  if (at < chars.length) {
    parts.push({ text: chars.slice(at).join(""), marked: false });
  }
  return parts;
}

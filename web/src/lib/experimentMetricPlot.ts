export type MetricValues = { baseline: number | null; candidate: number | null; delta: number | null };

export function metricPlot({ baseline, candidate, delta }: MetricValues) {
  if (delta === null || baseline === null || candidate === null ||
      !Number.isFinite(delta) || !Number.isFinite(baseline) || !Number.isFinite(candidate)) return null;
  // Normalize first to avoid overflow for large ranges, even outside the API's bounds.
  const magnitude = Math.max(Math.abs(baseline), Math.abs(candidate));
  if (magnitude === 0) return { zero: 50, baseline: 50, candidate: 50 };
  const left = baseline / magnitude;
  const right = candidate / magnitude;
  const min = Math.min(0, left, right);
  const max = Math.max(0, left, right);
  const position = (value: number) => (100 * (value - min)) / (max - min);
  return { zero: position(0), baseline: position(left), candidate: position(right) };
}

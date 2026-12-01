import { metricPlot, type MetricValues } from "@/lib/experimentMetricPlot";

type Metric = MetricValues & { name: string; unit: string };

export function ExperimentMetricCharts({ metrics }: { metrics: Metric[] }) {
  const plots = metrics.flatMap((metric) => {
    const plot = metricPlot(metric);
    return plot ? [{ metric, plot }] : [];
  });
  if (!plots.length) return null;

  return <section aria-label="指标对比图" className="stack">
    <h4>指标对比图</h4>
    <p className="muted small">每项单独缩放，两条横条共用零线。不同指标的条长不能互相比较；精确数值见上表。</p>
    <ul className="list">{plots.map(({ metric, plot }) => (
      <li key={JSON.stringify([metric.name, metric.unit])} className="list-item">
        <figure style={{ margin: 0 }}>
          <figcaption>{metric.name}{metric.unit && `（${metric.unit}）`}</figcaption>
          <div className="muted small">基线 {metric.baseline} · 对比 {metric.candidate}</div>
          <svg aria-hidden="true" focusable="false" width="100%" height="42" viewBox="-2 0 104 42" preserveAspectRatio="none">
            <line x1={plot.zero} x2={plot.zero} y1="2" y2="40" stroke="currentColor" vectorEffect="non-scaling-stroke" />
            {([
              [plot.baseline, 5, "#2563eb", metric.baseline],
              [plot.candidate, 25, "#0f766e", metric.candidate],
            ] as const).map(([value, top, fill, recorded]) => recorded === 0 ? (
              <line key={top} x1={value} x2={value} y1={top + 4} y2={top + 8} strokeWidth="4"
                strokeLinecap="round" stroke={fill} vectorEffect="non-scaling-stroke" />
            ) : <rect key={top} x={Math.min(value, plot.zero)} y={top} width={Math.abs(value - plot.zero)} height="12" rx="1" fill={fill} />)}
          </svg>
        </figure>
      </li>
    ))}</ul>
  </section>;
}

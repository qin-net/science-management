import assert from "node:assert/strict";
import test from "node:test";
import { metricPlot } from "../src/lib/experimentMetricPlot.ts";

test("both values use the same scale with zero as the baseline", () => {
  assert.deepEqual(metricPlot({ baseline: 2, candidate: 4, delta: 2 }), { zero: 0, baseline: 50, candidate: 100 });
  assert.deepEqual(metricPlot({ baseline: -4, candidate: -2, delta: 2 }), { zero: 100, baseline: 0, candidate: 50 });
  assert.deepEqual(metricPlot({ baseline: -2, candidate: 2, delta: 4 }), { zero: 50, baseline: 0, candidate: 100 });
});

test("zero, tiny and extreme values retain finite coordinates", () => {
  assert.deepEqual(metricPlot({ baseline: 0, candidate: 0, delta: 0 }), { zero: 50, baseline: 50, candidate: 50 });
  assert.deepEqual(metricPlot({ baseline: 0, candidate: Number.MIN_VALUE, delta: Number.MIN_VALUE }), { zero: 0, baseline: 0, candidate: 100 });
  assert.deepEqual(metricPlot({ baseline: -Number.MAX_VALUE, candidate: Number.MAX_VALUE, delta: 1 }), { zero: 50, baseline: 0, candidate: 100 });
});

test("a failed, absent, or invalid comparison is not converted into a zero bar", () => {
  assert.equal(metricPlot({ baseline: 3, candidate: null, delta: null }), null);
  assert.equal(metricPlot({ baseline: 3, candidate: 4, delta: null }), null);
  assert.equal(metricPlot({ baseline: Infinity, candidate: 4, delta: 0 }), null);
});

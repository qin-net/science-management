"""Compile the meeting Gantt snapshot module and check calendar and snapshot behavior."""

from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]

CHECK = """
const assert = require("node:assert/strict");
const { buildMeetingGanttSnapshot } = require(process.argv[2]);
const task = (id, start_date, due_date) =>
  ({ id, version: 2, title: id, status: "todo", start_date, due_date });
const input = {
  reportId: "report",
  reportVersion: 4,
  generatedAt: "2026-12-03T12:00:00Z",
  window: { start: "2026-12-01", due: "2026-12-08" },
  tasks: [
    task("outside", "2026-12-09", null),
    task("undated", null, null),
    task("starts", "2026-12-08", null),
    task("ends", null, "2026-12-01"),
    task("clipped", "2026-11-30", "2026-12-09"),
  ],
  totalTaskCount: 7,
};
const snapshot = buildMeetingGanttSnapshot(input);
assert.deepEqual(snapshot.scheduled.map((item) => item.id), ["clipped", "ends", "starts"]);
assert.deepEqual(snapshot.scheduled.map((item) => item.visible), [
  { start: "2026-12-01", due: "2026-12-08" },
  { start: "2026-12-01", due: "2026-12-01" },
  { start: "2026-12-08", due: "2026-12-08" },
]);
assert.equal(snapshot.scheduled[0].clippedStart, true);
assert.equal(snapshot.scheduled[0].clippedDue, true);
assert.deepEqual(snapshot.undated.map((item) => item.id), ["undated"]);
assert.equal(snapshot.outsideWindow, 1);
assert.equal(snapshot.omittedTaskCount, 2);
assert.equal(snapshot.reportVersion, 4);
const reversed = buildMeetingGanttSnapshot({ ...input, tasks: [...input.tasks].reverse() });
assert.deepEqual(reversed, snapshot);
input.tasks[4].version = 3;
input.window.due = "2026-12-07";
assert.equal(snapshot.scheduled[0].version, 2);
assert.equal(snapshot.window.due, "2026-12-08");
assert.throws(() => buildMeetingGanttSnapshot({
  ...input,
  window: { start: "2026-12-09", due: "2026-12-01" },
}), RangeError);
console.log("meeting Gantt snapshot checks passed");
"""


if __name__ == "__main__":
    web = ROOT / "web"
    with TemporaryDirectory(prefix="researchos-gantt-") as output:
        run(
            [
                "node",
                str(web / "node_modules/typescript/bin/tsc"),
                "--strict",
                "--skipLibCheck",
                "--target",
                "ES2022",
                "--module",
                "commonjs",
                "--outDir",
                output,
                str(web / "src/lib/meetingGanttSnapshot.ts"),
            ],
            check=True,
        )
        run(
            ["node", "-", str(Path(output) / "meetingGanttSnapshot.js")],
            check=True,
            input=CHECK,
            text=True,
        )

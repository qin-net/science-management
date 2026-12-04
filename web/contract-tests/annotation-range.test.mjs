import assert from "node:assert/strict";
import test from "node:test";
import { codePointRange, markedText } from "../src/lib/annotationRange.ts";

const source = "A\u{1d465}\u53f6B";
for (const [name, text, start, end, expected] of [
  ["mathematical symbol and CJK", source, 1, 4, [1, 3]],
  ["last character", source, 4, 5, [3, 4]],
  ["ASCII", "Marker", 1, 4, [1, 4]],
  ["combining mark", "e\u0301", 1, 2, [1, 2]],
]) {
  test(name, () => {
    const range = codePointRange(text, start, end);
    assert.deepEqual(range, expected);
    const parts = markedText(text, [{ start: range[0], end: range[1] }]);
    assert.equal(parts.filter(p => p.marked).map(p => p.text).join(""), text.slice(start, end));
    assert.equal(parts.map(p => p.text).join(""), text);
  });
}
test("split surrogate endpoints cannot be submitted", () => {
  assert.equal(codePointRange(source, 2, 4), null);
  assert.equal(codePointRange(source, 1, 2), null);
});

test("overlapping annotations keep the entire selected union without changing the source", () => {
  const parts = markedText("abcd efg", [{ start: 1, end: 4 }, { start: 3, end: 7 }]);
  assert.deepEqual(parts, [
    { text: "a", marked: false },
    { text: "bcd ef", marked: true },
    { text: "g", marked: false },
  ]);
});

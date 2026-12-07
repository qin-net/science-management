import assert from "node:assert/strict";
import test from "node:test";

import { citationExportPath } from "../src/lib/citationExport.ts";

const all = ["p1", "p2", "p3"];

test("a subset becomes repeated paper_id parameters in list order", () => {
  assert.equal(
    citationExportPath("proj", "bibtex", ["p3", "p1"], all),
    "/projects/proj/papers/export?format=bibtex&paper_id=p1&paper_id=p3",
  );
  assert.equal(
    citationExportPath("proj", "gbt7714-2025", ["p2"], all),
    "/projects/proj/papers/export?format=gbt7714-2025&paper_id=p2",
  );
});

test("selecting every paper omits paper_id, keeping the whole-project export", () => {
  assert.equal(
    citationExportPath("proj", "ris", ["p1", "p2", "p3"], all),
    "/projects/proj/papers/export?format=ris",
  );
  assert.equal(
    citationExportPath("proj", "apa", ["p3", "p1", "p2"], all),
    "/projects/proj/papers/export?format=apa",
  );
});

test("unknown or duplicate ids never make a full selection look partial", () => {
  assert.equal(
    citationExportPath("proj", "bibtex", ["p1", "p1", "p2", "p3", "ghost"], all),
    "/projects/proj/papers/export?format=bibtex",
  );
  assert.equal(
    citationExportPath("proj", "bibtex", ["p2"], ["p2"]),
    "/projects/proj/papers/export?format=bibtex",
  );
});

test("a one-paper project omits paper_id for its only paper", () => {
  assert.equal(
    citationExportPath("proj", "ris", ["only"], ["only"]),
    "/projects/proj/papers/export?format=ris",
  );
});

import assert from "node:assert/strict";
import test from "node:test";
import history from "../src/udirna/history.js";

const {projectHistory, historySegments, historyStats} = history;

function point(boot_id, monotonic_s, value_c, quality = "valid", utc = "2026-11-28T12:00:00Z") {
  return {boot_id, monotonic_s, session_elapsed_s: monotonic_s, value_c, quality, utc, role: "chamber"};
}

test("graf zachová monotónní pořadí při opravě času a oddělí další boot", () => {
  const {rows} = projectHistory([
    point("A", 0, 78), point("A", 5, 81, "valid", "2026-11-28T08:00:00Z"),
    {...point("B", 2, 80), session_elapsed_s: 6}, {...point("B", 7, 80), session_elapsed_s: 11},
  ]);
  assert.deepEqual(rows.map(row => row.x), [0, 5, 6, 11]);
  assert.deepEqual(historySegments(rows, "chamber").map(part => part.length), [2, 2]);
});

test("neplatné vzorky a dlouhé mezery přeruší graf a minima používají jen platná data", () => {
  const {rows} = projectHistory([
    point("A", 0, 80), point("A", 5, 99, "error"), point("A", 10, 82), point("A", 45, 84),
  ]);
  assert.deepEqual(historySegments(rows, "chamber").map(part => part.length), [1, 1, 1]);
  assert.deepEqual(historyStats(rows, "chamber"), [80, 82, 84]);
  assert.equal(historyStats(rows, "ambient"), null);
});

test("a missing session timestamp splits only the affected probe", () => {
  const {rows, missingTime} = projectHistory([
    point("A", 0, 80), {...point("A", 0, 15), role: "ambient"},
    {...point("A", 5, 90), session_elapsed_s: null},
    point("A", 10, 82), {...point("A", 10, 14), role: "ambient"},
  ]);
  assert.equal(missingTime, true);
  assert.deepEqual(historySegments(rows, "chamber").map(part => part.length), [1, 1]);
  assert.deepEqual(historySegments(rows, "ambient").map(part => part.length), [2]);
  assert.deepEqual(historyStats(rows, "chamber"), [80, 81, 82]);
});

test("whole batch includes events before the first and after the last sample", () => {
  assert.deepEqual(history.historyBounds(4, 9, [{x: 0}, {x: 6}, {x: 12}, {x: null}]), [0, 12]);
  assert.deepEqual(history.historyBounds(4, 9, [{x: 6}, {x: null}]), [4, 9]);
});

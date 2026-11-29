"use strict";

// The home page demo's clocks (#35): the review-focus cases of its Plan.
const assert = require("node:assert/strict");
const { clocks, caption, sameClock, OFFSETS } = require("../site/scripts/demo.js");

const CLOCK_COUNT = 3;

// 2026-08-08 21:30 UTC: 22:30 in Lisbon, 06:30 next day in Tokyo.
const NOW = new Date(Date.UTC(2026, 7, 8, 21, 30));

// The visitor's own zone is never shown twice, whatever it is.
for (const zone of ["Europe/Lisbon", "Asia/Tokyo", "America/New_York", "America/Sao_Paulo"]) {
  const shown = clocks(NOW, 0, zone, "en-GB");
  assert.equal(shown.length, CLOCK_COUNT, `${zone}: three clocks`);
  assert.equal(shown[0].label, "Here");
  const labels = shown.map((clock) => clock.label);
  assert.equal(new Set(labels).size, CLOCK_COUNT, `${zone}: no clock twice`);
}
// An alias of Lisbon's zone reads the same wall time all year: it is the same clock.
assert.equal(sameClock("Europe/Lisbon", "Atlantic/Madeira"), true);
assert.equal(clocks(NOW, 0, "Atlantic/Madeira", "en-GB").some((clock) => clock.label === "Lisbon"), false);
assert.equal(sameClock("Europe/Lisbon", "Europe/Madrid"), false);

// A clock whose date is not the visitor's today shows its weekday.
const fromLisbon = clocks(NOW, 0, "Europe/Lisbon", "en-GB");
assert.equal(fromLisbon[0].day, "");
assert.equal(fromLisbon.find((clock) => clock.label === "Tokyo").day, "Sun");

// Time travel across midnight: two hours on, Lisbon is past midnight too.
const later = clocks(NOW, 2, "Europe/Lisbon", "en-GB");
assert.equal(later[0].time, "0:30");
assert.equal(later[0].day, "Sun");

assert.equal(caption(0), "Now");
const THREE_HOURS = 3;
assert.equal(caption(THREE_HOURS), "Time travel: +3 h");
assert.equal(OFFSETS[0], 0, "the demo starts on now");

console.log("demo: ok");

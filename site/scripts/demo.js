// The live demo in the home page hero (#35): a menu bar with three Meantime
// clocks, the visitor's own time first, showing now, and below it the panel's
// clock list playing Time Travel on its own. The offset steps forward an hour
// at a time, names itself at the panel's top right, then returns to now. The
// Pause/Play button above the scene stops and resumes it; Reduce Motion starts
// it paused and pauses it when switched on mid-visit, and it stops off screen.
// Without JavaScript the scene stays hidden and the panel screenshot below it
// shows the real app.
//
// The formatting is a pure function, exported for scripts/test-demo.js.
(function exposeDemo(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.MeantimeDemo = api;
}(typeof globalThis === "object" ? globalThis : this, function makeDemo() {
  "use strict";

  const CANDIDATES = [
    { zone: "Europe/Lisbon", label: "Lisbon" },
    { zone: "Asia/Tokyo", label: "Tokyo" },
    { zone: "America/New_York", label: "New York" },
  ];
  const HOUR_MS = 60 * 60 * 1000;
  const MINUTE_MS = 60 * 1000;
  // Two days half a year apart: two zones that read the same wall time on both
  // follow the same offset and the same daylight-saving rule.
  const WINTER_PROBE = new Date(Date.UTC(2026, 0, 15, 12));
  const SUMMER_PROBE = new Date(Date.UTC(2026, 6, 15, 12));
  // Forward one hour per step to +6 h, then back to now.
  const OFFSETS = [0, 1, 2, 3, 4, 5, 6];

  function dayKey(date, zone) {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
    }).format(date);
  }

  // A zone the visitor already sees as their own time is not shown twice: two
  // zones are the same clock when they read the same wall time all year.
  function sameClock(a, b) {
    if (a === b) return true;
    const wall = (date, zone) => new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, hour: "2-digit", minute: "2-digit", day: "2-digit", hourCycle: "h23",
    }).format(date);
    return wall(WINTER_PROBE, a) === wall(WINTER_PROBE, b) && wall(SUMMER_PROBE, a) === wall(SUMMER_PROBE, b);
  }

  /** The three clocks for `now` moved by `offsetHours`: label, time, and the
   *  short weekday when that clock's date is not the visitor's today. */
  function clocks(now, offsetHours, localZone, locale) {
    const shown = new Date(now.getTime() + offsetHours * HOUR_MS);
    const today = dayKey(now, localZone);
    const others = CANDIDATES.filter((candidate) => !sameClock(candidate.zone, localZone)).slice(0, 2);
    return [{ zone: localZone, label: "Here" }, ...others].map(({ zone, label }) => ({
      label,
      time: new Intl.DateTimeFormat(locale, { timeZone: zone, hour: "numeric", minute: "2-digit" }).format(shown),
      day: dayKey(shown, zone) === today
        ? ""
        : new Intl.DateTimeFormat(locale, { timeZone: zone, weekday: "short" }).format(shown),
    }));
  }

  function caption(offsetHours) {
    return offsetHours === 0 ? "Now" : `Time travel: +${offsetHours} h`;
  }

  function mount(element) {
    const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const locale = navigator.language;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const STEP_MS = 1600;

    // The menu bar always shows now, as the app's does; Time Travel happens in
    // the panel below it, as in the app.
    element.innerHTML = `
      <div class="demo-controls">
        <button class="button secondary small demo-toggle" type="button"></button>
        <p class="visually-hidden demo-status" aria-live="polite"></p>
      </div>
      <div class="demo-scene">
        <ul class="demo-menubar" aria-label="Menu bar clocks"></ul>
        <div class="demo-panel">
          <p class="demo-mode"></p>
          <ul class="demo-list" aria-label="Panel clocks"></ul>
        </div>
      </div>`;
    const bar = element.querySelector(".demo-menubar");
    const list = element.querySelector(".demo-list");
    const button = element.querySelector(".demo-toggle");
    const mode = element.querySelector(".demo-mode");
    const status = element.querySelector(".demo-status");

    let step = 0;
    let playing = !reduceMotion.matches;
    let visible = true;
    let timer = 0;

    const item = (clock, className) => `
        <li class="${className}"><span class="demo-clock-label">${clock.label}</span>${
          clock.day ? `<span class="demo-clock-day">${clock.day}</span>` : ""}<time>${clock.time}</time></li>`;

    function draw() {
      const now = new Date();
      const offset = OFFSETS[step];
      bar.innerHTML = clocks(now, 0, localZone, locale).map((clock) => item(clock, "demo-clock")).join("");
      list.innerHTML = clocks(now, offset, localZone, locale).map((clock) => item(clock, "demo-row")).join("");
      mode.textContent = caption(offset);
      button.textContent = playing ? "Pause" : "Play";
      button.setAttribute("aria-label", playing ? "Pause the demo" : "Play the demo");
    }

    // One timer at a time: a step while playing, the next minute while paused,
    // none while the demo is off screen.
    function schedule() {
      clearTimeout(timer);
      if (!visible) return;
      const wait = playing ? STEP_MS : MINUTE_MS - (Date.now() % MINUTE_MS);
      timer = setTimeout(() => {
        if (playing) step = (step + 1) % OFFSETS.length;
        draw();
        schedule();
      }, wait);
    }

    function setPlaying(next) {
      playing = next;
      // The always-polite status speaks only on a change of state, never per step.
      status.textContent = playing ? "Demo playing" : "Demo paused";
      draw();
      schedule();
    }

    button.addEventListener("click", () => setPlaying(!playing));
    reduceMotion.addEventListener("change", () => { if (reduceMotion.matches) setPlaying(false); });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver((entries) => {
        visible = entries.some((entry) => entry.isIntersecting);
        schedule();
      }).observe(element);
    }
    draw();
    schedule();
  }

  if (typeof document === "object") {
    const element = document.getElementById("demo");
    if (element) mount(element);
  }

  return { clocks, caption, sameClock, OFFSETS };
}));

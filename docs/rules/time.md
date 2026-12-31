# Time

How the clocks stay right while the app costs almost nothing.

## Contents

- [TIME-1: The system clock is the only time source](#time-1-the-system-clock-is-the-only-time-source)
- [TIME-2: Updates wait for the next visible change](#time-2-updates-wait-for-the-next-visible-change)
- [TIME-3: No visible time means no timer](#time-3-no-visible-time-means-no-timer)
- [TIME-4: A change of the system time refreshes at once](#time-4-a-change-of-the-system-time-refreshes-at-once)
- [TIME-5: Formatters are reused](#time-5-formatters-are-reused)

## TIME-1: The system clock is the only time source

Every time shown must come from the system clock, never from a private counter, which could drift.

- status: target
- guard: review
- paths: `Sources/Meantime/MenuBar/TimeSource.swift`, `Sources/MeantimeKit/Timing/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## TIME-2: Updates wait for the next visible change

The app must arm one timer for the next instant at which a visible clock changes, never a fixed interval or a timer for each item, so an update is on time and wakes the Mac as rarely as possible.

- status: target
- guard: test
- paths: `Sources/MeantimeKit/Timing/ClockUpdatePlanner.swift`, `Sources/Meantime/MenuBar/ClockTicker.swift`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## TIME-3: No visible time means no timer

When nothing on screen shows changing time, no timer must run.

- status: target
- guard: test
- paths: `Sources/MeantimeKit/Timing/ClockUpdatePlanner.swift`, `Sources/Meantime/MenuBar/ClockTicker.swift`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## TIME-4: A change of the system time refreshes at once

A change of the system clock or of its time zone, and a wake from sleep, must refresh every clock at once: a correct time matters more than battery.

- status: target
- guard: review
- paths: `Sources/Meantime/MenuBar/ClockTicker.swift`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## TIME-5: Formatters are reused

Text for a time zone, pattern and locale must come from the shared formatter, which keeps one formatter for each combination and creates none on a repeated update.

- status: target
- guard: review
- paths: `Sources/MeantimeKit/Formatting/ClockFormatter.swift`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

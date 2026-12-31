# Architecture

Which part of the code owns what.

## Contents

- [ARC-1: The kit holds every business rule](#arc-1-the-kit-holds-every-business-rule)
- [ARC-2: The kit imports no interface code](#arc-2-the-kit-imports-no-interface-code)
- [ARC-3: A rule has one owner in the code](#arc-3-a-rule-has-one-owner-in-the-code)
- [ARC-4: Only the platform and Sparkle are used](#arc-4-only-the-platform-and-sparkle-are-used)
- [ARC-5: A pattern changes only after the owner agrees](#arc-5-a-pattern-changes-only-after-the-owner-agrees)

## ARC-1: The kit holds every business rule

A business rule must live in the domain kit with a unit test, and the app surface only shows its result.

- status: target
- guard: review
- paths: `Sources/MeantimeKit/**`, `Sources/Meantime/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## ARC-2: The kit imports no interface code

The domain kit must import Foundation only, so it builds and is tested on Linux.

- status: target
- guard: lint
- paths: `Sources/MeantimeKit/**`, `scripts/swift_layers.json`
- decision: [#53](https://github.com/martonpaulo/meantime/issues/53)

## ARC-3: A rule has one owner in the code

Formatting, flag and label derivation, sorting, filtering, update cadence, persistence and visible text must each have one implementation that every surface calls.

- status: target
- guard: review
- paths: `Sources/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## ARC-4: Only the platform and Sparkle are used

The app must use public, stable Apple interfaces, and a new dependency enters only after the owner agrees.

- status: target
- guard: review
- paths: `Package.swift`, `Sources/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## ARC-5: A pattern changes only after the owner agrees

A change that breaks a recorded pattern or starts a second one must stop first, name the pattern, the options and the cost, and record the agreed result in the same change.

- status: target
- guard: review
- paths: `docs/patterns.md`, `Sources/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

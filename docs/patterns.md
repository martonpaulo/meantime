# Meantime patterns

How this app's code, site and tests are written; the rules themselves, each with an ID, are in
[`rules/`](rules/) and are checked by `scripts/rules_check.py`. Moved out of `AGENTS.md` when it took the
route map of the Workbench baseline ([#29](https://github.com/martonpaulo/meantime/issues/29)). `AGENTS.md` routes here before an
edit under `Sources/`, `Tests/` or `site/`. A change that breaks one of these patterns or
establishes a new one follows the pattern-break protocol below.

## Contents

- [Architecture (by responsibility)](#architecture-by-responsibility)
- [Design system](#design-system)
- [Time & Energy contract (the core differentiator)](#time--energy-contract-the-core-differentiator)
- [Feature defaults and configurability](#feature-defaults-and-configurability)
- [Conventions](#conventions)
- [Pattern-break protocol](#pattern-break-protocol)

## Architecture (by responsibility)

Two layers, kept apart:

1. **Domain kit**: pure logic with no AppKit/SwiftUI. Models, time formatting,
   flag and city derivation, tick-granularity math, and the preferences
   contract. All business rules live here **with unit tests**. Imports
   Foundation only.
2. **App surface**: the menu-bar controller, SwiftUI panel and settings,
   lifecycle, login item, and Sparkle. Consumes the domain kit; owns no
   business rules of its own.

Tests target the domain kit. Keep the SwiftPM structure standard (package
manifest at root, one library target for the kit, one executable for the app,
one test target). Do not add extra targets or top-level folders for symmetry.

The domain kit and its tests build and run on Linux too ([#53](https://github.com/martonpaulo/meantime/issues/53)): the manifest
declares the app target and Sparkle under `#if os(macOS)`, CI's `kit-linux` job
builds and tests the kit on Ubuntu, and `scripts/swift_layers.py` (Workbench's
copy, unchanged; rules in `scripts/swift_layers.json`) fails when the kit imports
an Apple-only module. A Foundation API whose type differs on Linux takes a form
both accept; never change a test's expectation to fit one platform. A Linux
build deletes `Package.resolved`, which holds only the macOS-only Sparkle:
restore it with `git checkout Package.resolved`.

The website's own pages (home, Format Builder) load `styles/site.css` and
`scripts/site.js`. The template pages, `/privacy/`, `/help/`, the 404 and the 410,
come from Workbench's site kit ([#50](https://github.com/martonpaulo/meantime/issues/50), [#52](https://github.com/martonpaulo/meantime/issues/52)): `make site-pages` writes them, with
the kit's `styles/main.css`, `styles/accent.css` and `scripts/main.js`, from
`product.json` (`paths`, `privacy`, `report_bug`), `site-source/help.json` (the help
text) and `site-source/site.json` (colors, header links, footer, and the shipped
`version` the kit requires beside `downloadUrl`, which `make validate` holds to
`CFBundleShortVersionString`). Change those sources and rebuild, never the output.
The deploy's release-notes pages take their chrome from the kit's 404.
Every footer stays the kit's, so a footer link changes in `site-source/site.json`
and in each own page together.

## Design system

The rules are UI-1 to UI-3 in [`rules/interface.md`](rules/interface.md). In this code:

- The tokens are in `Sources/Meantime/UI/DesignTokens.swift`, with names that say the use, not the value.
- A clock row, a format-preset chip and a labeled control each have one definition.
- Before a change to a screen, look at the current one, then plan its layout, controls, states and
  accessibility, and how each is checked.

## Time & Energy contract (the core differentiator)

The rules are TIME-1 to TIME-5 in [`rules/time.md`](rules/time.md), and
[`architecture.md`](architecture.md#time-and-energy) describes the planner that keeps them. When a
clock's format gains a field, its change instant joins the planner, never a timer of its own.

## Feature defaults and configurability

The rules are PRD-3 and PRD-4 in [`rules/product.md`](rules/product.md) and UI-4 in
[`rules/interface.md`](rules/interface.md). Prefer a setting when both states are reasonable
preferences. Add none for a bug fix, required accessibility behavior or a detail with one right
outcome. Fallback values are never copied into views, controllers, tests or migrations.

## Conventions

- Conventional Commits. **English everywhere**: code, comments, docs, copy,
  errors, examples, file names.
- Comments state constraints the code cannot show (platform quirks, why a
  boundary exists), not narration of what the code already says.
- Human-readable code over cleverness. Small, well-named units.
- Search first; read the smallest useful chunk; reuse existing code, patterns,
  components, formatters, helpers, and Makefile targets before adding new ones.
- No new dependencies unless clearly required, justified, and consistent with a
  native, low-cost menu-bar app.
- Add or update focused tests only for changed behavior, regressions,
  persistence contracts, accessibility-critical flows, or validation-sensitive
  code. Avoid tests that mirror implementation details or duplicate coverage.

## Pattern-break protocol

Rule ARC-5 in [`rules/architecture.md`](rules/architecture.md) applies. Examples of a break: a second
way to format, a fixed dimension in a view, a second persistence path, a new dependency, a timer for
one item, business logic in a view, a new layer. A silent difference is a defect.

# Product

What Meantime promises and what it leaves out.

## Contents

- [PRD-1: Two uses of the network](#prd-1-two-uses-of-the-network)
- [PRD-2: No account, sync or measurement](#prd-2-no-account-sync-or-measurement)
- [PRD-3: Every behavior states its default](#prd-3-every-behavior-states-its-default)
- [PRD-4: Restore Defaults covers every preference](#prd-4-restore-defaults-covers-every-preference)

## PRD-1: Two uses of the network

Meantime must use the network only for update checks in the downloaded build and for the city search while a person types in it.

- status: target
- guard: review
- paths: `Sources/Meantime/**`
- decision: [#48](https://github.com/martonpaulo/meantime/issues/48)

## PRD-2: No account, sync or measurement

Meantime must have no account, no sync, no analytics and no telemetry, so the clocks a person chooses stay on the Mac.

- status: target
- guard: review
- paths: `Sources/Meantime/**`, `Support/PrivacyInfo.xcprivacy`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## PRD-3: Every behavior states its default

A new behavior that a person can see must state its default in the preference defaults and in the table of defaults, with the reason it can or cannot be changed.

- status: target
- guard: review
- paths: `Sources/MeantimeKit/Preferences/PreferenceDefaults.swift`, `docs/feature-defaults.md`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## PRD-4: Restore Defaults covers every preference

Restore Defaults must reset every preference the app owns and nothing that belongs to the system or to Sparkle.

- status: target
- guard: review
- paths: `Sources/MeantimeKit/Preferences/Preferences.swift`, `docs/feature-defaults.md`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

# Interface

What a screen of Meantime owes to the person who uses it.

## Contents

- [UI-1: Visual values come from design tokens](#ui-1-visual-values-come-from-design-tokens)
- [UI-2: A repeated part is one view](#ui-2-a-repeated-part-is-one-view)
- [UI-3: Native controls come first](#ui-3-native-controls-come-first)
- [UI-4: A failure keeps the saved clocks](#ui-4-a-failure-keeps-the-saved-clocks)

## UI-1: Visual values come from design tokens

Spacing, sizes, corner radii, fonts, colors and animation times must come from the design tokens, never from a number in a view.

- status: target
- guard: review
- paths: `Sources/Meantime/UI/DesignTokens.swift`, `Sources/Meantime/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## UI-2: A repeated part is one view

A part that looks the same in two places must be one view that both use.

- status: target
- guard: review
- paths: `Sources/Meantime/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## UI-3: Native controls come first

A screen must use the platform's own controls, and a custom one only when it gives the person something clear and keeps keyboard use, focus, contrast and reduced motion.

- status: target
- guard: review
- paths: `Sources/Meantime/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

## UI-4: A failure keeps the saved clocks

A choice the person has saved must survive an update, and a stored value changes form only when the old form is invalid.

- status: target
- guard: review
- paths: `Sources/MeantimeKit/Preferences/**`
- decision: [#29](https://github.com/martonpaulo/meantime/issues/29)

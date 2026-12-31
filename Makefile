SWIFT ?= swift

# Build configuration for `build` (debug or release); CI's Swift job passes CONFIGURATION=release.
CONFIGURATION ?= debug

# SwiftPM's build folder, which Spotlight does not index (workbench#1517). Exported, so package-app.sh
# and sign-update.sh read the same products.
SWIFT_SCRATCH ?= .build.noindex
export SWIFT_SCRATCH
SCRATCH := --scratch-path "$(SWIFT_SCRATCH)"

# FORCE=1 lets `app` replace an existing bundle or archive.
FORCE ?=
FORCE_FLAG := $(if $(filter 1,$(FORCE)),--force,)

SWIFT_SOURCES ?= Sources Tests

# An untracked .env (.env.example) holds optional settings; export hands them to the scripts.
-include .env
export

BOLD  := \033[1m
CYAN  := \033[36m
GREEN := \033[32m
RESET := \033[0m

.DEFAULT_GOAL := help

# -- Development --------------------------------------------------------------

.PHONY: build lint format test run check check-mac validate

# Package.swift turns warnings into errors, but some Swift 6 diagnostics stay warnings, so
# scripts/fail-on-warnings.sh also fails on any `warning:` line for a file of this repository (#27).
build: ## Build (CONFIGURATION=debug|release); fails on any warning
	@scripts/fail-on-warnings.sh -- $(SWIFT) build $(SCRATCH) -c $(CONFIGURATION)

# Both tools read the repository-root .swiftlint.yml and .swift-format, unchanged copies of the shared
# Workbench files; --strict turns every warning into a failure.
lint: ## SwiftLint, then swift-format lint; read-only, fails on any finding
	@swiftlint lint --strict --quiet
	@$(SWIFT) format lint --strict --recursive $(SWIFT_SOURCES)

format: ## Rewrite the sources with swift-format
	@$(SWIFT) format format --in-place --recursive $(SWIFT_SOURCES)

test: ## Run the domain-kit unit tests; fails on any warning
	@scripts/fail-on-warnings.sh -- $(SWIFT) test $(SCRATCH)

run: ## Run the debug app from the terminal (unbundled)
	@$(SWIFT) run $(SCRATCH) Meantime

validate: ## Check repository invariants
	@bash scripts/validate.sh
	@python3 scripts/swift_layers.py
	@python3 scripts/text_check.py .
	@python3 scripts/croqui_check.py site
	@python3 scripts/issue_links.py . --repo martonpaulo/meantime
	@python3 scripts/dry_check.py
	@python3 scripts/sleep_guard.py .
	@python3 scripts/rules_check.py check
	@python3 scripts/header_check.py

check: ## Build + lint + test + validate
	@printf '\n$(BOLD)[1/4] Building$(RESET)\n'
	@$(MAKE) --no-print-directory build
	@printf '\n$(BOLD)[2/4] Linting$(RESET)\n'
	@$(MAKE) --no-print-directory lint
	@printf '\n$(BOLD)[3/4] Testing$(RESET)\n'
	@$(MAKE) --no-print-directory test
	@printf '\n$(BOLD)[4/4] Validating$(RESET)\n'
	@$(MAKE) --no-print-directory validate
	@printf '\n$(GREEN)[ok] All checks passed$(RESET)\n\n'

check-mac: build test validate ## The check without the lint, which CI runs in its pinned Swift image

# -- Assets -------------------------------------------------------------------

.PHONY: icon installer-assets regions web-assets screenshots site-pages

# Workbench's checkout, whose site kit writes the template pages (#50); set SKILL_DECK in .env.
SKILL_DECK ?= ../workbench

ICTOOL ?= $(shell xcode-select -p)/../Applications/Icon Composer.app/Contents/Executables/ictool

# Support/AppIcon.icon is the icon's one source (#38): package-app.sh compiles it with actool, and the
# installer icon and website sizes are drawn from the AppIcon-1024.png export below.
icon: ## Render Support/AppIcon.icon's appearances and its 1024 export to artifacts/icon
	@mkdir -p artifacts/icon
	@for r in Default Dark ClearLight; do \
		"$(ICTOOL)" "$(CURDIR)/Support/AppIcon.icon" --export-image --output-file "$(CURDIR)/artifacts/icon/$$r.png" \
			--platform macOS --rendition $$r --width 512 --height 512 --scale 1 >/dev/null; done
	@"$(ICTOOL)" "$(CURDIR)/Support/AppIcon.icon" --export-image --output-file "$(CURDIR)/artifacts/icon/TintedDark.png" \
		--platform macOS --rendition TintedDark --tint-color 0.25 --tint-strength 0.75 \
		--width 512 --height 512 --scale 1 >/dev/null
	@"$(ICTOOL)" "$(CURDIR)/Support/AppIcon.icon" --export-image --output-file "$(CURDIR)/artifacts/icon/Default-32.png" \
		--platform macOS --rendition Default --width 32 --height 32 --scale 1 >/dev/null
	@"$(ICTOOL)" "$(CURDIR)/Support/AppIcon.icon" --export-image --output-file "$(CURDIR)/artifacts/icon/AppIcon-1024.png" \
		--platform macOS --rendition Default --width 1024 --height 1024 --scale 1 >/dev/null
	@echo "Wrote artifacts/icon/{Default,Dark,ClearLight,TintedDark,Default-32,AppIcon-1024}.png"

installer-assets: icon ## Regenerate the DMG volume icon and background art
	@$(SWIFT) scripts/render-installer-icon.swift
	@$(SWIFT) scripts/render-dmg-background.swift

regions: ## Regenerate the time-zone → region table from the system tz database
	@bash scripts/make-regions.sh

web-assets: icon ## Regenerate the website's app-icon sizes
	@$(SWIFT) scripts/render-web-assets.swift

social-card: ## Render site/social-card.jpg from design/social-card/social-card.html
	@bash scripts/social-card.sh

site-pages: ## Rewrite the kit's template pages (/privacy/, /help/, 404) from product.json and site-source/
	@node "$(SKILL_DECK)/skills/bench-setup/scripts/site.mjs" build --output pages
	@node "$(SKILL_DECK)/skills/bench-setup/scripts/site.mjs" build --output pages --check

screenshots: ## Refresh README/website screenshots from the real app
	@bash scripts/capture-screenshots.sh

# -- Release ------------------------------------------------------------------

.PHONY: app dmg dmg-pack notarize sign-update appcast keys

app: ## Build the Release .app signed with the Keychain's Developer ID certificate (FORCE=1 replaces)
	@bash scripts/package-app.sh $(FORCE_FLAG)

dmg: app installer-assets ## Build the installer DMG
	@$(MAKE) --no-print-directory dmg-pack

# Packs the app as it is: release.yml calls it after the app is notarized and stapled.
# The Finder layout matches the background artwork (scripts/render-dmg-background.swift).
dmg-pack: ## Pack build/Meantime.app into the installer DMG: args: VERSION
	@bash scripts/make-dmg.sh $(if $(VERSION),--version "$(VERSION)") --window-size 660x420 --icon-size 120 \
		--app-position 185,250 --applications-position 475,250

notarize: ## Rehearse notarization of a signed DMG: args: DMG, env NOTARY_PROFILE (default skd-notary)
	@bash scripts/notarize.sh --artifact "$(DMG)"

sign-update: ## Print the appcast signature for a release zip: args: ZIP
	@bash scripts/sign-update.sh --archive $(ZIP)

# SIG is single-quoted below: it carries the double-quoted attributes that
# sign_update prints, which the recipe's own shell would otherwise strip.
appcast: ## Update appcast.xml: args: VERSION BUILD ZIP "SIG"
	@host=$$(tr -d '[:space:]' < site/CNAME); \
	bash scripts/make-appcast.sh --version "$(VERSION)" --build-number "$(BUILD)" \
		--archive "$(ZIP)" --signature '$(SIG)' \
		--release-notes-url "https://$$host/release-notes/{version}/update/" \
		--full-release-notes-url "https://$$host/release-notes/"

keys: ## Generate the Sparkle signing key (Keychain) and set the public key
	@bash scripts/make-keys.sh

# -- Maintenance --------------------------------------------------------------

.PHONY: clean

# artifacts/ stays: AGENTS.md keeps every task artifact for review.
clean: ## Remove build products
	@rm -rf "$(SWIFT_SCRATCH)" .build build

# -- Help ---------------------------------------------------------------------

.PHONY: help

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "; printf "\n$(BOLD)Meantime$(RESET): world clocks in your menu bar\n"} \
		/^# -- / {n = $$0; gsub(/(^# -- | -+$$)/, "", n); printf "\n$(BOLD)%s$(RESET)\n", n} \
		/^[a-zA-Z_-]+:.*## / {printf "  $(CYAN)make %-16s$(RESET) %s\n", $$1, $$2} \
		END {printf "\n"}' $(MAKEFILE_LIST)

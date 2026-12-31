#!/bin/bash
# Repository invariants that must always hold. Fast, grep-based; the build and
# tests run separately.
set -euo pipefail
cd "$(dirname "$0")/.."

fail=0
note() { echo "FAIL: $1"; fail=1; }

# CLAUDE.md is a symlink to AGENTS.md (one agent-guidance source of truth).
if [ ! -L CLAUDE.md ] || [ "$(readlink CLAUDE.md)" != "AGENTS.md" ]; then
    note "CLAUDE.md must be a symlink to AGENTS.md"
fi

# The bundle identifier is fixed.
BUNDLE_ID=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" Support/Info.plist)
[ "$BUNDLE_ID" = "com.martonpaulo.meantime" ] || note "bundle id must be com.martonpaulo.meantime (got $BUNDLE_ID)"

# UI text has one source, the String Catalog, which package-app.sh compiles (#27).
[ -f Support/Localizable.xcstrings ] \
    || note "Support/Localizable.xcstrings must hold the UI strings"
if compiled=$(ls Support/*.lproj/Localizable.strings 2>/dev/null); then
    note "a compiled Localizable table must not be committed: $compiled"
fi
grep -q 'xcstringstool compile' scripts/package-app.sh \
    || note "package script must compile the String Catalog"

# The bundle passes check_apple_app_metadata.py's encryption and privacy rules (#27):
# Sparkle's signature check is exempt encryption, and package-app.sh copies the manifest.
[ "$(/usr/libexec/PlistBuddy -c "Print :ITSAppUsesNonExemptEncryption" Support/Info.plist 2>/dev/null)" = "false" ] \
    || note "Support/Info.plist must set ITSAppUsesNonExemptEncryption to false"
[ "$(/usr/libexec/PlistBuddy -c "Print :NSPrivacyTracking" Support/PrivacyInfo.xcprivacy 2>/dev/null)" = "false" ] \
    || note "Support/PrivacyInfo.xcprivacy must declare NSPrivacyTracking false"

# The manifest keeps the Swift standard's settings (#27): every target fails on a warning, and only
# the app target is main-actor isolated by default.
grep -q '.treatAllWarnings(as: .error)' Package.swift \
    || note "Package.swift must treat all warnings as errors"
[ "$(grep -c 'swiftSettings: warningsAsErrors' Package.swift)" -ge 3 ] \
    || note "every target in Package.swift must use the warningsAsErrors settings"
[ "$(grep -c 'defaultIsolation(MainActor.self)' Package.swift)" -eq 1 ] \
    || note "only the Meantime app target sets defaultIsolation(MainActor.self)"

# No print in Sources (#27): diagnostics go to os.Logger (Log), and the command-line modes write
# their product lines through CommandLineOutput.
if grep -rnE '(^|[^A-Za-z_.])print\(' Sources; then
    note "Sources must not call print; use Log or CommandLineOutput"
fi

# The app icon has one source, the Icon Composer file, which package-app.sh compiles (#38).
[ -d Support/AppIcon.icon ] || note "Support/AppIcon.icon must hold the app icon"
for stale in Support/AppIcon.icns scripts/make-icon.swift; do
    [ ! -e "$stale" ] || note "$stale is retired; Support/AppIcon.icon is the icon's source"
done

# The domain kit stays pure (no UI, Sparkle or other Apple-only import): scripts/swift_layers.py, with
# its rules in scripts/swift_layers.json, checks it in make validate and the Linux CI job (#53).

# No signing material is ever committed.
if git ls-files 2>/dev/null | grep -qiE '\.(p12|pem)$|_priv$'; then
    note "signing material must not be committed"
fi

# A release signs with the certificate whose public leaf is committed, selected by fingerprint and never
# by name, and checks the signed app against the committed identity (#36).
for fixture in ReleaseCertificate.cer ExpectedDesignatedRequirement.txt; do
    [ -s "Support/$fixture" ] || note "Support/$fixture must record the release identity"
done
if ! grep -q 'want=$(openssl x509 -inform DER -in Support/ReleaseCertificate.cer' .github/workflows/release.yml \
    || [ "$(grep -c 'scripts/verify-release-identity.sh --app' .github/workflows/release.yml)" -ne 2 ]; then
    note "release.yml must select the identity by fingerprint and check the app and the disk image's app"
fi

# Dependabot must cover both runtime packages and pinned GitHub Actions.
if [ ! -f .github/dependabot.yml ]; then
    note "Dependabot configuration is required"
else
    grep -q 'package-ecosystem: "swift"' .github/dependabot.yml \
        || note "Dependabot must monitor Swift packages"
    grep -q 'package-ecosystem: "github-actions"' .github/dependabot.yml \
        || note "Dependabot must monitor GitHub Actions"
    ecosystems=$(grep -c 'package-ecosystem:' .github/dependabot.yml || true)
    [ "$ecosystems" -eq 2 ] \
        || note "Dependabot must define exactly the two supported ecosystems"
fi

# The panel is a status-item surface using AppKit's semantic popover material.
if ! grep -q 'view.material = \.popover' Sources/Meantime/MenuBar/PanelController.swift; then
    note "the menu-bar panel must use AppKit's popover material"
fi

# The website is served from its own subdomain. Every absolute URL must use the
# canonical origin; the old project path and the github.io host must never
# reappear anywhere in the published set.
[ -f site/CNAME ] && [ "$(cat site/CNAME)" = "meantime.martonpaulo.com" ] \
    || note "site/CNAME must contain exactly meantime.martonpaulo.com"
if stale=$(grep -rElI 'martonpaulo\.com/meantime|martonpaulo\.github\.io' docs); then
    note "docs/ must not reference the old site location: $(echo "$stale" | paste -sd ' ' -)"
fi

# The changelog keeps the Keep a Changelog shape, newest version matching Info.plist.
bash scripts/release-notes.sh --check >/dev/null || note "CHANGELOG.md must pass scripts/release-notes.sh --check"

# Every page: canonical URL, og:url, sitemap, header and footer parity, external-link targets,
# breadcrumbs and screenshot twins, owned by the canonical site validator.
bash scripts/validate-site.sh --generated release-notes/ >/dev/null \
    || note "site/ must pass scripts/validate-site.sh"

# The privacy and help pages and the 404 are the kit's (#50, #52, url-standard.md section 8), written by
# Workbench's site.mjs `build --output pages` from product.json, site-source/site.json and site-source/help.json:
# the privacy page shows product.json's summary and contact, the help page help.json's summary, the sitemap lists
# both, the home page's privacy line links it, and the footer names it (validate-site.sh holds every footer to
# index.html's).
python3 - <<'PY' || note "site/privacy/, site/help/ and site/404.html must be the kit's pages for product.json (rebuild: make site-pages)"
import json, re, sys
product = json.load(open("product.json"))
privacy = product["privacy"]
page = open("site/privacy/index.html", encoding="utf-8").read()
help_page = open("site/help/index.html", encoding="utf-8").read()
not_found = open("site/404.html", encoding="utf-8").read()
home = open("site/index.html", encoding="utf-8").read()
locs = re.findall(r"<loc>([^<]+)</loc>", open("site/sitemap.xml").read())
host = open("site/CNAME").read().strip()
checks = {
    "every template path in product.json": all(p in product["paths"] for p in ("/privacy/", "/help/", "/404.html")),
    "the help summary": json.load(open("site-source/help.json"))["summary"] in help_page,
    "the help sitemap entry": any(loc.endswith("//" + host + "/help/") for loc in locs),
    "the kit's 404": '<h1 id="result-title">Page not found</h1>' in not_found,
    "the summary": privacy["summary"] in page,
    "the contact": f'href="mailto:{privacy["contact"]}"' in page,
    "the bug form": product["report_bug"].replace("&", "&amp;") in page,
    "the sitemap entry": any(loc.endswith("//" + host + "/privacy/") for loc in locs),
    "the home page link": '<a href="/privacy/">Read the privacy policy</a>' in home,
    "the footer link": '<a href="/privacy/">Privacy</a>' in home,
}
missing = [name for name, ok in checks.items() if not ok]
if missing:
    print("template pages lack: " + ", ".join(missing), file=sys.stderr)
    sys.exit(1)
PY

# The release-notes pages exist only in the deploy's staged copy (#33): render them into a
# throwaway copy, and the newest version must have the update page Sparkle's window shows.
notes_stage=$(mktemp -d)
cp -R site "$notes_stage/site"
if bash scripts/render-release-notes.sh --site "$notes_stage/site" 2>/dev/null; then
    newest=$(sed -n -E 's/^## \[([0-9]+\.[0-9]+\.[0-9]+)\].*/\1/p' CHANGELOG.md | head -1)
    [ -f "$notes_stage/site/release-notes/$newest/update/index.html" ] \
        || note "scripts/render-release-notes.sh wrote no release-notes/$newest/update/index.html"
    bash scripts/validate-site.sh --site "$notes_stage/site" >/dev/null 2>&1 \
        || note "the staged site with its release notes must pass scripts/validate-site.sh"
else
    note "scripts/render-release-notes.sh failed on CHANGELOG.md"
fi
# The deploy stops when site-source/site.json does not say where the installers are (#50). A count that GitHub does
# not give is no error here.
bash scripts/render-download-count.sh --site "$notes_stage/site" --installers '^Meantime-[0-9.]+\.dmg$' >/dev/null 2>&1 \
    || note "scripts/render-download-count.sh must accept site-source/site.json"
rm -r "$notes_stage"
# Sparkle's update window shows the site's own notes page, never GitHub's release page (#33).
grep -q 'releaseNotesLink>https://github.com/' appcast.xml \
    && note "appcast.xml: a sparkle:releaseNotesLink still points at GitHub; use the site's /release-notes/X.Y.Z/update/"

# Every local asset address can be versioned at deploy time: root-relative, no committed ?v=.
bash scripts/version-site-assets.sh --check \
    || note "site/ asset addresses must pass scripts/version-site-assets.sh --check"
grep -Eq '^[^#]*scripts/version-site-assets[.]sh --site' .github/workflows/deploy.yml \
    || note "deploy.yml must version the asset addresses of its staged copy"

# The website names the shipped version on its download buttons, so a release
# that forgets the site fails here instead of shipping a page that advertises
# the previous version.
PLIST_VERSION=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" Support/Info.plist)
grep -Fq "Download Meantime $PLIST_VERSION" site/index.html \
    || note "site/index.html must name the shipped version on its download button (Download Meantime $PLIST_VERSION)"
# The kit reads the same version from site-source/site.json, which names it beside downloadUrl (#52).
SITE_VERSION=$(python3 -c 'import json; print(json.load(open("site-source/site.json"))["product"].get("version", ""))')
[ "$SITE_VERSION" = "$PLIST_VERSION" ] \
    || note "site-source/site.json product.version must be the shipped version $PLIST_VERSION (got ${SITE_VERSION:-none})"

# The update feed is served at the site, https://<host>/appcast.xml (url-standard.md E2): the app reads it
# there and the deploy copies the committed feed into the staged site.
PLIST_FEED=$(/usr/libexec/PlistBuddy -c "Print :SUFeedURL" Support/Info.plist)
SITE_FEED="https://$(cat site/CNAME)/appcast.xml"
[ "$PLIST_FEED" = "$SITE_FEED" ] \
    || note "Support/Info.plist: SUFeedURL must be $SITE_FEED, not $PLIST_FEED"
grep -Eq '^[^#]*scripts/render-release-notes[.]sh --site [^ ]+ --appcast appcast[.]xml' .github/workflows/deploy.yml \
    || note "deploy.yml must serve appcast.xml with render-release-notes.sh --appcast"

# security.txt (RFC 9116): a contact, a policy, and an expiry still ahead.
sectxt=site/.well-known/security.txt
if [ -f "$sectxt" ]; then
    for field in Contact Expires Policy Canonical; do
        grep -q "^$field: " "$sectxt" || note "$sectxt needs a $field: line"
    done
    expires=$(sed -n 's/^Expires: //p' "$sectxt")
    [ "$expires" \> "$(date -u +%Y-%m-%dT%H:%M:%SZ)" ] || note "$sectxt: Expires $expires has passed; set a date within a year"
else
    note "$sectxt is missing"
fi
grep -q 'include-hidden-files: true' .github/workflows/deploy.yml \
    || note "deploy.yml must upload hidden files, or the site loses /.well-known/security.txt"
grep -Fq "releases/tag/v$PLIST_VERSION" site/index.html \
    || note "site/index.html release notes link must point at releases/tag/v$PLIST_VERSION"
grep -Fq "\"softwareVersion\": \"$PLIST_VERSION\"" site/index.html \
    || note "site/index.html SoftwareApplication softwareVersion must be $PLIST_VERSION"

# 1.5.0, the release the page offers, runs on Apple silicon only, so these texts change with the next
# release and not before it (#57).
if [ "$PLIST_VERSION" != 1.5.0 ] && git grep -nE 'or later, (on )?Apple silicon[.<]|still needs Apple silicon' -- README.md site; then
    note "these still ask for Apple silicon; $PLIST_VERSION runs on macOS 26 or later, on Apple silicon or Intel"
fi

# Every link that leaves the site carries the external-link arrow and rel="noopener".
while IFS= read -r line; do
    case "$line" in
        *'rel="noopener"'*) ;;
        *) note "external link without rel=\"noopener\": $(printf '%s' "$line" | cut -c1-80)" ;;
    esac
    case "$line" in
        *'<svg'*) note "external link with an inline arrow; the stylesheet draws it (#35): $(printf '%s' "$line" | cut -c1-80)" ;;
    esac
done < <(grep -hoE '<a [^>]*href="https?://[^"]+"[^>]*>[^<]*(<svg[^>]*>.*</svg>)?</a>' \
    site/index.html site/format/index.html site/404.html 2>/dev/null || true)
# The one external-link arrow, drawn in CSS for every outward link (#35).
grep -qF 'a[href^="http"]::after' site/styles/site.css \
    || note "site/styles/site.css lacks the external-link arrow rule a[href^=\"http\"]::after"
# Forced colours repaint the arrow's currentColor background as Canvas, and `none` paints it in
# the author's colour; only preserve-parent-color keeps the link's forced colour (#35).
python3 - site/styles/site.css <<'PY' \
    || note "site/styles/site.css: the external-link arrow lacks forced-color-adjust: preserve-parent-color"
import re, sys
text = re.sub(r"/\*.*?\*/", "", open(sys.argv[1]).read(), flags=re.S)
block = re.search(r'a\[href\^="http"\]::after\s*\{([^}]*)\}', text)
sys.exit(0 if block and re.search(r"forced-color-adjust\s*:\s*preserve-parent-color", block.group(1)) else 1)
PY

# Website navigation stays identical across the landing page and builder.
# The header nav carries this site's own destinations and no outward link; the
# footer carries the author and the outward links, then the privacy page (#50).
expected_navigation="Features|Format Builder|Releases|Download"
expected_footer="Marton Paulo|Source|Report a bug|Releases|Help|Privacy"
for page in site/index.html site/format/index.html; do
    navigation=$(sed -n '/<nav aria-label="Page sections">/,/<\/nav>/p' "$page" \
        | sed -E 's/<svg[^>]*>.*<\/svg>//g' \
        | sed -E -n 's/.*>([^<]+)<\/a>.*/\1/p' | paste -sd '|' -)
    [ "$navigation" = "$expected_navigation" ] \
        || note "$page navigation order must be $expected_navigation"
    footer=$(sed -n '/<footer class="site-footer">/,/<\/footer>/p' "$page" \
        | sed -E 's/<svg[^>]*>.*<\/svg>//g' \
        | sed -E 's/<span class="visually-hidden">[^<]*<\/span>//g' \
        | sed -E -n 's/.*>([^<]+)<\/a>.*/\1/p' | paste -sd '|' -)
    [ "$footer" = "$expected_footer" ] \
        || note "$page footer must be $expected_footer (got $footer)"
    grep -q 'aria-current="page"' "$page" \
        || note "$page must identify the current page"
done

# The guided builder exposes every product-supported field and separator. The
# raw input remains available for the rest of UTS-35.
for token in yy yyyy M MM MMM MMMM d dd EEE EEEE a h hh H HH m mm s ss z zzzz XXX VV; do
    if ! grep -q "data-token=\"$token\"" site/format/index.html; then
        note "format builder is missing $token"
    fi
done
if ! grep -q 'tr35-dates.html#Date_Format_Patterns' site/format/index.html; then
    note "format builder must link to the official Unicode pattern documentation"
fi
for separator in '/' '-' '.' ' ' ':' ',' '·'; do
    if ! grep -Fq "data-token=\"$separator\"" site/format/index.html; then
        note "format builder is missing separator '$separator'"
    fi
done
if ! grep -q 'id="add-literal"' site/format/index.html; then
    note "format builder must support literal text"
fi
if grep -Eqi 'free[[:space:]-]+tool' site/*.html; then
    note "website must not advertise itself as a free tool"
fi
if ! grep -q 'hasUpperHour' site/format/index.html; then
    if ! grep -q 'hasUpperHour' site/scripts/format-pattern.js; then
        note "format builder must reject uppercase hours when a day period is present"
    fi
fi
# /format.html stays as a redirect page for released apps that still open it (#43).
format_canonical=$(grep -o 'rel="canonical" href="[^"]*"' site/format/index.html)
if [ -z "$format_canonical" ] || ! grep -qF "$format_canonical" site/format.html \
    || ! grep -q 'http-equiv="refresh" content="0; url=/format/"' site/format.html \
    || ! grep -q 'name="robots" content="noindex"' site/format.html; then
    note "site/format.html must redirect to /format/, name it as canonical and be noindex"
fi
node scripts/test-format-builder.js || note "format builder behavior tests failed"
node scripts/test-demo.js || note "home page demo tests failed"

# The stylesheet's token scale (#35): stacking order from --z-* tokens only, and
# width queries only at the four breakpoints.
if grep -nE 'z-index:[[:space:]]*-?[0-9]' site/styles/site.css; then
    note "site/styles/site.css: a z-index takes a --z-* token, never a number"
fi
if stray=$(grep -oE 'max-width:[[:space:]]*[0-9]+px\)' site/styles/site.css \
    | grep -vE 'max-width:[[:space:]]*(1024|820|640|520)px\)'); then
    note "site/styles/site.css: width queries use only 1024, 820, 640 or 520px: $stray"
fi
grep -q 'demo-toggle" type="button"' site/scripts/demo.js && grep -q 'src="/scripts/demo.js" defer' site/index.html \
    || note "the home page hero must load the live demo with its Pause/Play button"
if grep -q 'const now = new Date' site/format/index.html \
    || grep -q 'scheduleRefresh' site/format/index.html; then
    note "format builder preview must use a fixed illustrative date without a refresh timer"
fi
if ! grep -q ':focus-visible' site/styles/site.css; then
    note "website must expose a deliberate keyboard focus treatment"
fi
if ! grep -q 'screenshots/settings-clocks.webp' site/index.html; then
    note "homepage must show the current Settings UI"
fi
if ! grep -q 'screenshots/panel.webp' site/index.html; then
    note "homepage must show the current panel"
fi
# Screenshots are published as lossless WebP: identical pixels, the window
# shadow's alpha preserved, and far fewer bytes than PNG.
if ls site/screenshots/*.png >/dev/null 2>&1; then
    note "screenshots must be published as lossless WebP, not PNG"
fi
for image_and_width in \
    "site/screenshots/panel.webp:840" \
    "site/screenshots/settings-clocks.webp:1120" \
    "site/screenshots/settings-format.webp:1120" \
    "site/screenshots/settings-general.webp:1120"; do
    image="${image_and_width%:*}"
    minimum_width="${image_and_width##*:}"
    [ -f "$image" ] || { note "missing current screenshot $image"; continue; }
    width=$(sips -g pixelWidth "$image" 2>/dev/null | awk '/pixelWidth/ {print $2}')
    [ "${width:-0}" -ge "$minimum_width" ] \
        || note "$image must be Retina quality (at least $minimum_width px wide)"
done
# An image already carrying the window's own corner and shadow must not get a
# second one from CSS: that clips at the wrong radius and stacks two shadows.
if grep -A3 -E '^\.(hero|settings)-shot' site/styles/site.css \
    | grep -Eq 'border-radius|box-shadow'; then
    note "screenshots must not be given a second corner radius or shadow in CSS"
fi

# Durable product contracts for a single-window editor and restrained native UI.
if grep -q '\.sheet' Sources/Meantime/Settings/ClocksPane.swift; then
    note "clock add and edit flows must stay inside the Settings window"
fi
if grep -q 'LabeledContent("Preview")' Sources/Meantime/Settings/FormatPane.swift; then
    note "Format must rely on the real menu bar preview"
fi
if ! grep -q 'scrollIndicators(\.hidden)' Sources/Meantime/Settings/ClockEditorSheet.swift; then
    note "the clock editor must hide the native scroll indicator without replacing scrolling"
fi
if grep -q 'weekendBackground' Sources/Meantime/Panel/MonthCalendarView.swift; then
    note "weekends must use restrained text color without background blocks"
fi
# Window screenshots are captured from the real windows on screen: an offscreen
# bitmap loses the shadow, corner radius, material and elevation, and a larger
# render does not bring them back. These rules keep that capture honest.
# The protocol is the shared scripts/lib/capture.sh; capture-screenshots.sh only drives it.
CAPTURE_SCRIPTS=(scripts/capture-screenshots.sh scripts/lib/capture.sh)
if ! grep -q '^\. scripts/lib/capture.sh' scripts/capture-screenshots.sh \
    || ! grep -q '^  if ! screencapture -x -l"$window_id"' scripts/lib/capture.sh; then
    note "window screenshots must be captured with screencapture -l<windowid>"
fi
if grep -hv '^[[:space:]]*#' "${CAPTURE_SCRIPTS[@]}" | grep -Eq 'screencapture[^|]*[[:space:]]-[a-zA-Z]*o'; then
    note "screencapture must never be given -o: that is the flag that removes the shadow"
fi
if ! grep -q 'WINDOW_ID' scripts/lib/capture.sh \
    || ! grep -q 'WINDOW_ID' Sources/Meantime/App/WindowCapture.swift; then
    note "the app must print its own window id; the script must not guess from the window list"
fi
if ! grep -q 'needs a 2x display' scripts/lib/capture.sh; then
    note "the capture script must refuse a non-Retina display"
fi
if ! grep -q 'cwebp -quiet -lossless' scripts/lib/capture.sh; then
    note "screenshots must be encoded as lossless WebP"
fi
if grep -rq --exclude=validate.sh '—' CHANGELOG.md CONTEXT.md CONTRIBUTING.md \
    Makefile README.md Sources Support docs site scripts; then
    note "project copy and documentation must not contain em dashes"
fi

# The About credit has one source, NSHumanReadableCopyright, in the owner's
# form (#37): line 1 `© <year> <holder>. Licensed under <licence>.`, line 2
# only for a derived project. About reads it from the bundle, never a copy.
CREDIT=$(/usr/libexec/PlistBuddy -c "Print :NSHumanReadableCopyright" Support/Info.plist)
CREDIT_LINE1=$(printf '%s\n' "$CREDIT" | head -n 1)
CREDIT_LINES=$(printf '%s\n' "$CREDIT" | wc -l | tr -d ' ')
printf '%s\n' "$CREDIT_LINE1" | grep -qE '^© [0-9]{4}([–-][0-9]{4})? .+\. Licensed under .+\.$' \
    || note "NSHumanReadableCopyright line 1 must be '© <year> <holder>. Licensed under <licence>.'"
if [ "$CREDIT_LINES" -gt 2 ] || { [ "$CREDIT_LINES" -eq 2 ] \
    && ! printf '%s\n' "$CREDIT" | tail -n 1 | grep -qE '^Originally based on .+\.$'; }; then
    note "NSHumanReadableCopyright line 2 is only 'Originally based on <project> by <authors>.'"
fi
grep -q 'NSHumanReadableCopyright' Sources/Meantime/Settings/AboutPane.swift \
    || note "About must read its credit from NSHumanReadableCopyright"
if grep -q '©' Sources/Meantime/Settings/AboutPane.swift; then
    note "About must not hardcode the copyright; it reads NSHumanReadableCopyright"
fi

# Never publish a known-dead updater enclosure.
if grep -q '<sparkle:shortVersionString>1.0.0</sparkle:shortVersionString>' appcast.xml; then
    note "appcast must not include the permanently unavailable 1.0.0 asset"
fi

if [ "$fail" -eq 0 ]; then
    echo "validate: ok"
else
    echo "validate: FAILED"
    exit 1
fi

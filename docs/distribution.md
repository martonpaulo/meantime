# Meantime distribution and signing

Moved out of `AGENTS.md` with the route map ([#29](https://github.com/martonpaulo/meantime/issues/29)). `AGENTS.md` routes here before
an edit under `scripts/`, `.github/workflows/` or `appcast.xml`.


- Distribution is **direct download only**: a notarized, stapled DMG signed
  with the stable Developer ID Application identity, plus Sparkle auto-update
  driven by an appcast kept in the repository and served by the site at
  `https://meantime.martonpaulo.com/appcast.xml`, where the app reads it ([#52](https://github.com/martonpaulo/meantime/issues/52)).
  Copies from before that release keep reading the repository's raw file, so
  `appcast.xml` stays at the repository root.
- Sparkle is embedded only in the packaged app; the domain kit never imports
  it, and update checks only start from a real installed bundle.
- **Official releases come only from the tag workflow.** Pushing a `vX.Y.Z` tag
  that points at the current `origin/main` commit runs the Release workflow: it
  tests and validates, checks the tag against `CFBundleShortVersionString` and
  the derived `CFBundleVersion`, signs with the Developer ID certificate in a
  temporary keychain, notarizes and staples through `scripts/notarize.sh` with
  the team App Store Connect API key, signs the Sparkle update, publishes the
  DMG and the update zip with notes from `CHANGELOG.md` through
  `scripts/publish-release.sh`, the only script that publishes, then adds the
  appcast entry on `main`. The Notary credentials check workflow verifies the
  API key without building anything.
- **A version moves only with `scripts/bump-version.sh X.Y.Z`** ([#27](https://github.com/martonpaulo/meantime/issues/27)): it sets
  both plist values and moves the `## [Unreleased]` notes, never by a text
  substitution of the old version.
- The workflow requires six repository secrets: `DEVELOPER_ID_CERT_P12`,
  `DEVELOPER_ID_CERT_PASSWORD`, `NOTARY_API_KEY`, `NOTARY_API_KEY_ID`,
  `NOTARY_API_ISSUER_ID`, and `SPARKLE_PRIVATE_KEY`.
- **Every build runs on macOS 26, on Apple silicon and Intel** ([#57](https://github.com/martonpaulo/meantime/issues/57)).
  `scripts/verify-minimum-macos.sh`, which `package-app.sh` runs on every build, refuses an app with a
  binary that needs a newer macOS or lacks a processor. CI opens the packaged app on both processors.
- **The release identity is recorded, never guessed** ([#36](https://github.com/martonpaulo/meantime/issues/36)). `Support/ReleaseCertificate.cer`
  is the public leaf of the renewed Developer ID certificate (SHA-1
  `1777CD2919E7C9F26D389D24A7F7C8FEFD5E16C7`, Developer ID G2 Sub-CA, expires 2028-01-02), which signs
  releases since 1.6.0; the workflow selects the certificate by that fingerprint. With
  `Support/ExpectedDesignatedRequirement.txt` it is what `scripts/verify-release-identity.sh` holds the
  packaged app and the disk image's app to. Releases up to 1.5.0 carry the older leaf and the same
  designated requirement, so an update keeps the app's identity. A renewal changes both files as that
  script's header says.
- **Local notarization is a rehearsal.** `scripts/notarize.sh` is the owner's
  canonical copy shared by every macOS app; keep it byte-for-byte unchanged and
  put project-specific steps in its callers. Locally it uses the `notarytool`
  Keychain profile `NOTARY_PROFILE`, default `skd-notary`. Never publish a
  locally built artifact as a release.
- **Signing material is never committed.** Only the Sparkle public key ships in
  the bundle; the private key lives in the Keychain locally and in the
  `SPARKLE_PRIVATE_KEY` secret for CI. Credentials never enter the repository
  or logs.

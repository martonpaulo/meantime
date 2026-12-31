<!-- header:start: written by readme_header.py from product.json; never edit by hand -->

<div align="center">

<a href="https://meantime.martonpaulo.com/"><img src="site/social-card.jpg" width="100%" alt="Meantime: world clocks in your macOS menu bar"></a>

# Meantime

World clocks in your macOS menu bar: scheduled clocks, a quick calendar and time travel. Native, fast and private.

<a href="https://github.com/martonpaulo/meantime/releases/latest"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/header/download-for-mac-dark.svg"><img src="docs/readme/header/download-for-mac-light.svg" height="66" align="middle" alt="Download for Mac"></picture></a> &nbsp; <a href="https://meantime.martonpaulo.com/"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/header/website-dark.svg"><img src="docs/readme/header/website-light.svg" height="56" align="middle" alt="Visit the Website"></picture></a>

<a href="https://github.com/martonpaulo/meantime/releases"><picture><source media="(prefers-color-scheme: dark)" srcset="https://meantime.martonpaulo.com/readme/downloads-dark.svg"><img src="https://meantime.martonpaulo.com/readme/downloads-light.svg" height="36" align="middle" alt="The number of downloads on GitHub"></picture></a> &nbsp; <a href="https://github.com/martonpaulo/meantime"><picture><source media="(prefers-color-scheme: dark)" srcset="https://meantime.martonpaulo.com/readme/stars-dark.svg"><img src="https://meantime.martonpaulo.com/readme/stars-light.svg" height="36" align="middle" alt="The number of stars on GitHub"></picture></a>

<a href="https://github.com/martonpaulo/meantime/releases"><img src="https://img.shields.io/github/v/release/martonpaulo/meantime?label=version&amp;style=flat&amp;labelColor=30363d&amp;color=2f63e7" height="20" alt="version"></a>
<a href="https://github.com/martonpaulo/meantime/releases"><img src="https://img.shields.io/github/release-date/martonpaulo/meantime?label=released&amp;style=flat&amp;labelColor=30363d&amp;color=2f63e7" height="20" alt="released"></a>
<a href="https://github.com/martonpaulo/meantime/releases"><img src="https://img.shields.io/badge/macOS-26%2B-2f63e7?style=flat&amp;labelColor=30363d" height="20" alt="macOS 26+"></a>

<a href="https://github.com/martonpaulo/meantime/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/martonpaulo/meantime/validate.yml?branch=main&amp;style=flat&amp;labelColor=30363d&amp;label=validate" height="20" alt="validate"></a>
<a href="https://github.com/martonpaulo/meantime/actions/workflows/deploy.yml"><img src="https://img.shields.io/github/actions/workflow/status/martonpaulo/meantime/deploy.yml?branch=main&amp;style=flat&amp;labelColor=30363d&amp;label=deploy" height="20" alt="deploy"></a>

</div>

<!-- header:end -->

Your team is in New York. Your mom is in Recife. Your client is in Tokyo. **Meantime keeps their
clocks one glance away**, right in the menu bar: one item per clock or every clock combined, each in
the format you chose, each hidden outside the hours you actually care about it.

It is a **native macOS menu bar app with no account, no sync and no telemetry**. The time comes
straight from the system clock, the app wakes only as often as what you show changes, and it uses
the network for two things alone: checking for updates through [Sparkle](https://sparkle-project.org),
and finding the city you type when you add a clock, through Apple's place search.

---

<br />

## 🌱 Quick Start
Requires **macOS 26 or later**, on Apple silicon or Intel, and the **Swift 6.2** toolchain.

```bash
git clone https://github.com/martonpaulo/meantime.git
cd meantime
make run
```

`make run` launches the debug app unbundled, which is enough for everything except update checks.

<br />

## 🛠 Commands
| Command | What it does |
| --- | --- |
| `make check` | Run the full gate before a commit: `build`, `lint`, `test`, `validate` |
| `make lint` | Check the Swift style with SwiftLint and swift-format |
| `make format` | Rewrite the sources with swift-format |
| `make build` | Build (`CONFIGURATION=debug` or `release`); any warning fails it |
| `make test` | Run the `MeantimeKit` unit tests; any warning fails it |
| `make run` | Run the debug app from the terminal, unbundled |
| `make validate` | Check the repository invariants (`scripts/validate.sh`) |
| `make app` | Build the Release `.app`, signed with the Keychain's Developer ID certificate (`FORCE=1` replaces) |
| `make dmg` | Build the installer DMG |
| `make notarize` | Rehearse notarization of a signed DMG (`DMG=…`, optional `NOTARY_PROFILE`) |
| `make sign-update` | Print the Sparkle appcast signature for a release zip (`ZIP=…`) |
| `make appcast` | Update `appcast.xml` (`VERSION`, `BUILD`, `ZIP`, `SIG`) |
| `make keys` | Generate the Sparkle signing key into the Keychain |
| `make icon` | Regenerate the app icon artwork |
| `make installer-assets` | Regenerate the installer art |
| `make web-assets` | Regenerate the website art |
| `make regions` | Rebuild the time-zone to region table from the system tz database |
| `make social-card` | Render `site/social-card.jpg` from `design/social-card/` |
| `make screenshots` | Refresh the screenshots in `site/screenshots/`, needing a Retina display and `cwebp` |
| `make clean` | Remove the build products; `artifacts/` stays |

`make` with no target lists every target.

<br />

## 🔐 Secrets and variables
Official releases are built by the **Release** workflow, which needs six repository secrets. Locally, the Developer ID identity and the Sparkle private key stay in the **Keychain** and the notary credentials in a `notarytool` profile.

| Name | Where | What for |
| --- | --- | --- |
| `DEVELOPER_ID_CERT_P12` | Actions secret, Release | Base64 of the Developer ID Application certificate and key (`.p12`) |
| `DEVELOPER_ID_CERT_PASSWORD` | Actions secret, Release | Password of that `.p12` |
| `NOTARY_API_KEY` | Actions secret, Release and Notary credentials check | Contents of the team App Store Connect API key (`.p8`) |
| `NOTARY_API_KEY_ID` | Actions secret, Release and Notary credentials check | ID of that API key |
| `NOTARY_API_ISSUER_ID` | Actions secret, Release and Notary credentials check | Issuer ID of that API key |
| `SPARKLE_PRIVATE_KEY` | Actions secret, Release | The Sparkle EdDSA private key that signs the update zip |
| `DEVELOPER_ID_IDENTITY` | Shell, `make app` and `make dmg` | Optional. A Developer ID Application certificate, by name or SHA-1, to choose between several; unset, the script finds the only one in the Keychain |
| `NOTARY_PROFILE` | Shell, `make notarize` | Optional. The `notarytool` Keychain profile for a local rehearsal; default `skd-notary` |
| `SWIFT` | Shell, development targets | Optional. Path to a different `swift` executable |

---

<br />

## What it does

|                                  |                                                                                                                        |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| 🕐 **Clocks in the menu bar**    | One item per clock, or every clock combined into a single item                                                         |
| 🎨 **Three styles per clock**    | `09:47` · `🇺🇸 09:47` · a tiny analog face                                                                              |
| 📅 **Quick calendar**            | Click the menu bar → see the month. "The 15th is a… Tuesday."                                                          |
| 🔮 **Time travel**               | Pick a day, type a time: every clock previews that moment                                                              |
| ⏰ **Scheduled clocks**          | Show the NY clock only 8–12 and 13–17 Mon–Fri _NY time_; it hides itself outside those hours and days                  |
| ✏️ **Your format, your pattern** | Start with a common preset, write any Unicode pattern, or assemble one visually in the format builder                  |
| 🏷️ **Labels & leading items**    | "Mom", "Tokyo Office": any name, with a country flag, custom emoji, custom text, or nothing before it                  |
| 🌐 **Every system time zone**    | Place zones, UTC/GMT, and stable fixed-offset IANA identifiers                                                         |
| 🚀 **Open at login**             | Set it once, forget it. Settings shows the real system state, including a registration still waiting for your approval |

<br />

## Fast and honest about energy

- The time comes **straight from the system clock**: never a private counter, never a delayed
  repaint. Updates land exactly on the minute (or hour) boundary.
- Meantime wakes **only as often as what you show changes**. Hour-only in the menu bar? It wakes
  ~once an hour. Nothing visible ticking? No timer at all.
- Sleep/wake, time-zone changes, clock changes → instant resync.

<br />

## Settings

Native toolbar panes keep clock management, format presets, appearance, startup, updates, and app
information separate. New clocks remain drafts until Add Clock; later edits stay inside Settings,
preview live, and remain unsaved until Save. Leaving a dirty editor always offers commit, discard,
and cancel: switching panes, closing the window, and quitting the app all ask.

<br />

## How CI is split

CI is split by what each job can actually observe. The **Validate** workflow has two kinds of job:

- every change: `make validate`, the repository invariants and the website's behavior tests;
- a change to Swift sources, tests, the package manifest, the packaged app resources, the scripts or
  the Makefile: `make lint` in a pinned Swift image, and `make check-mac CONFIGURATION=release` on a macOS runner.

Website acceptance covers Chromium and WebKit/Safari. `make check` covers domain and JavaScript
behavior; browser layout, clipboard permissions, and assistive technology still need the relevant
real-browser or human checks.

<br />

## Releasing (maintainers)

Official releases come only from the **Release** workflow. In this order:

1. Run `scripts/bump-version.sh x.y.z`. It sets the version and the build number in the plist and
   moves the unreleased changelog notes under the new version.
2. Update the website version.
3. Push to `main`, then tag that exact commit:

```bash
git tag vx.y.z && git push origin vx.y.z
```

The workflow tests, signs, notarizes and staples, signs the Sparkle update, publishes the DMG and
the update zip with the changelog notes, and commits the appcast entry to `main`. Run the
**Notary credentials check** workflow after creating or rotating the API key.

A local build is a rehearsal only and is never uploaded. It uses the Keychain Sparkle key, which
`make keys` makes, and the notary profile `skd-notary`:

```bash
make dmg
make notarize DMG=artifacts/Meantime-x.y.z.dmg
```

`make screenshots` captures the real windows on screen with `screencapture -l<windowid>`, because
the window shadow, corner radius and material are drawn by the window server and an offscreen render
of the same view has none of them. It needs a Retina display and `cwebp`, and refuses to run without
them. The method, and the reason for each rule, is documented at the top of
[`scripts/capture-screenshots.sh`](scripts/capture-screenshots.sh); the capture itself is
[`scripts/lib/capture.sh`](scripts/lib/capture.sh).

Further reading: [architecture](docs/architecture.md) · [design system](docs/design-system.md) ·
[feature defaults](docs/feature-defaults.md) · [agent policy](AGENTS.md) ·
[contributing](CONTRIBUTING.md) · [security](SECURITY.md).

---

<br />

## Limitations

- **macOS 26 or later only.** There is no iOS, iPadOS or watchOS companion, and no older-macOS build.
- **No accounts, no sync, no widgets, no telemetry.** Clocks live on the Mac you created them on.
- **Time zones only.** Meantime does not schedule meetings, read calendars, or convert durations.
- Scheduled clocks follow the clock's **own** zone, so a schedule written for one zone does not
  translate itself when you change that zone.
- `make screenshots` is a maintainer tool: it needs a Retina display and `cwebp`, and refuses to run
  without them.

<br />

## License and attribution

[MIT](LICENSE) © 2026 Marton Paulo.

Sparkle attribution in [NOTICE.md](NOTICE.md).

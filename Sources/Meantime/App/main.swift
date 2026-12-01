import AppKit
import MeantimeKit

// Before AppDelegate exists: its Preferences read the defaults when created (#30).
LegacyPreferenceMigration.run(
    legacy: UserDefaults.standard.persistentDomain(forName: LegacyPreferenceMigration.legacyDomain),
    into: UserDefaults.standard)

// Accessory (menu-bar only) app: no Dock icon, no main window.
let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.setActivationPolicy(.accessory)
application.run()

import Foundation

/// Carries preferences over from the bundle identifier Meantime shipped under until 1.4.1
/// (#30). macOS keys the defaults domain to the identifier, so without this copy an update
/// would start with the default clocks. It runs once, before `Preferences` first reads.
public enum LegacyPreferenceMigration {
    /// The old identifier's defaults domain. The old domain itself is left in place.
    public static let legacyDomain = "com.perso.meantime"

    /// Set after the first run, so a later launch never copies again.
    static let doneKey = "LegacyPreferenceMigration.done"

    /// Copies each `legacy` key that `store` does not already hold, then marks the copy done.
    /// A missing legacy domain (a fresh install) only marks it done.
    public static func run(legacy: [String: Any]?, into store: PreferenceStore) {
        guard store.object(forKey: doneKey) == nil else { return }
        for (key, value) in legacy ?? [:] where store.object(forKey: key) == nil {
            store.set(value, forKey: key)
        }
        store.set(true, forKey: doneKey)
    }
}

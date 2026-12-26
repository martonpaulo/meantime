#if DEBUG
    import Foundation
    import MeantimeKit

    /// In-memory preferences for debug harnesses, so a diagnostic never writes
    /// through to the owner's real defaults.
    final class EphemeralPreferenceStore: PreferenceStore {
        private var storage: [String: Any] = [:]

        func data(forKey defaultName: String) -> Data? { storage[defaultName] as? Data }
        func double(forKey defaultName: String) -> Double { storage[defaultName] as? Double ?? 0 }
        func object(forKey defaultName: String) -> Any? { storage[defaultName] }
        func set(_ value: Any?, forKey defaultName: String) { storage[defaultName] = value }
        func removeObject(forKey defaultName: String) { storage.removeValue(forKey: defaultName) }
    }
#endif

import Foundation
import Observation
import Sparkle

/// Wraps Sparkle for the direct-download build. Updates only start from a real,
/// updatable bundle (one that ships a feed URL and public key), so development
/// runs stay inert. Observable so the Updates section can render live state.
@MainActor
@Observable
// Sparkle calls its user-driver delegate on the main thread (Sparkle 2 documentation).
final class UpdateManager: NSObject, @preconcurrency SPUStandardUserDriverDelegate {
    @ObservationIgnored private var controller: SPUStandardUpdaterController?
    @ObservationIgnored private let alertSizer = UpdateAlertSizer()

    override init() {
        super.init()
        let feed = Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") as? String
        let key = Bundle.main.object(forInfoDictionaryKey: "SUPublicEDKey") as? String
        if let feed, !feed.isEmpty, let key, !key.isEmpty {
            controller = SPUStandardUpdaterController(
                startingUpdater: true, updaterDelegate: nil, userDriverDelegate: self)
        }
    }

    var isAvailable: Bool { controller != nil }

    var currentVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }

    /// Sparkle persists this itself; mirror it for the settings toggle.
    var automaticallyChecksForUpdates: Bool {
        get { controller?.updater.automaticallyChecksForUpdates ?? false }
        set { controller?.updater.automaticallyChecksForUpdates = newValue }
    }

    func checkForUpdates() {
        controller?.checkForUpdates(nil)
    }

    // MARK: - SPUStandardUserDriverDelegate

    /// The update window then fits the site's release notes (UpdateAlertSizer, #33).
    func standardUserDriverWillHandleShowingUpdate(
        _ handleShowingUpdate: Bool, forUpdate update: SUAppcastItem, state: SPUUserUpdateState
    ) {
        guard handleShowingUpdate else { return }
        alertSizer.fitWhenShown()
    }
}

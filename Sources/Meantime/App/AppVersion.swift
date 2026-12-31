import Foundation
import MeantimeKit

/// The one reader of the app's version, for About and for a bug report. A `swift run` build has no
/// bundle plist and reads "dev".
enum AppVersion {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }

    static var build: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0"
    }

    /// The bug form with this copy's version and the macOS version filled in.
    static var reportBugURL: URL {
        ReportBugLink.url(
            version: "\(version) (\(build))",
            system: ReportBugLink.systemName(ProcessInfo.processInfo.operatingSystemVersion))
    }
}

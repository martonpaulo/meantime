import Foundation

/// The bug form of the repository, prefilled as far as the app knows. `base` is the same address as
/// `report_bug` in `product.json` and as the site's footers (#50); the app adds its version and the macOS
/// version, and nothing else, through the field ids of `bug_report.yml` (#47).
public enum ReportBugLink {
    public static let base = URL(
        string: "https://github.com/martonpaulo/meantime/issues/new?template=bug_report.yml&title=Meantime%3A%20")!

    public static func url(version: String, system: String) -> URL {
        base.appending(queryItems: [
            URLQueryItem(name: "version", value: version),
            URLQueryItem(name: "system", value: system),
        ])
    }

    /// The macOS version as a person writes it: "macOS 26.5", or "macOS 26.5.1" with a patch number.
    public static func systemName(_ version: OperatingSystemVersion) -> String {
        let patch = version.patchVersion == 0 ? "" : ".\(version.patchVersion)"
        return "macOS \(version.majorVersion).\(version.minorVersion)\(patch)"
    }
}

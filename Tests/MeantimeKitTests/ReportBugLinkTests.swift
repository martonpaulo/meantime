import Foundation
import Testing

@testable import MeantimeKit

@Suite struct ReportBugLinkTests {
    private var root: URL {
        URL(filePath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    /// The app opens the same prefilled form as the site, whose address `product.json` holds (#50).
    @Test func isTheAddressOfTheProductRecord() throws {
        let record = try JSONSerialization.jsonObject(with: Data(contentsOf: root.appending(path: "product.json")))
        #expect((record as? [String: Any])?["report_bug"] as? String == ReportBugLink.base.absoluteString)
    }

    /// Each value reaches a field that the form really has, and nothing else is sent (#47).
    @Test func fillsTheVersionAndTheSystemOfTheForm() throws {
        let url = ReportBugLink.url(version: "1.6.0 (10600)", system: "macOS 26.5")
        let parts = try #require(URLComponents(url: url, resolvingAgainstBaseURL: false))
        #expect(parts.host == "github.com")
        #expect(parts.path == "/martonpaulo/meantime/issues/new")
        let items = Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value) })
        #expect(
            items == [
                "template": "bug_report.yml", "title": "Meantime: ", "version": "1.6.0 (10600)",
                "system": "macOS 26.5",
            ])
        let form = try String(
            contentsOf: root.appending(path: ".github/ISSUE_TEMPLATE/bug_report.yml"), encoding: .utf8)
        #expect(form.contains("id: version\n"))
        #expect(form.contains("id: system\n"))
    }

    @Test func namesTheSystemWithoutAnEmptyPatchNumber() {
        let plain = OperatingSystemVersion(majorVersion: 26, minorVersion: 5, patchVersion: 0)
        let patched = OperatingSystemVersion(majorVersion: 26, minorVersion: 5, patchVersion: 1)
        #expect(ReportBugLink.systemName(plain) == "macOS 26.5")
        #expect(ReportBugLink.systemName(patched) == "macOS 26.5.1")
    }
}

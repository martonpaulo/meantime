import Foundation
import Testing

@testable import MeantimeKit

@Suite struct ReportBugLinkTests {
    /// The app opens the same prefilled form as the site, whose address `product.json` holds (#50).
    @Test func isTheAddressOfTheProductRecord() throws {
        let root = URL(filePath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
        let record = try JSONSerialization.jsonObject(with: Data(contentsOf: root.appending(path: "product.json")))
        #expect((record as? [String: Any])?["report_bug"] as? String == ReportBugLink.url.absoluteString)
    }
}

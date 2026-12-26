import Foundation

/// The prefilled bug form, the same address as `report_bug` in `product.json` and as the site's footers (#50).
public enum ReportBugLink {
    public static let url = URL(
        string: "https://github.com/martonpaulo/meantime/issues/new?template=bug_report.yml&title=Meantime%3A%20")!
}

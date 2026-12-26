import MeantimeKit
import SwiftUI

/// Identity, version, and project links.
struct AboutPane: View {
    /// The bundle's `NSHumanReadableCopyright`, one or two lines; Info.plist is
    /// its only source. A `swift run` build has no bundle plist and shows none.
    var credit: String? = Bundle.main.object(forInfoDictionaryKey: "NSHumanReadableCopyright") as? String

    private var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }

    private var build: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0"
    }

    var body: some View {
        Form {
            Section {
                HStack(spacing: Token.Space.lg) {
                    Image(nsImage: NSApp.applicationIconImage ?? NSImage())
                        .resizable()
                        .frame(width: Token.Size.aboutIcon, height: Token.Size.aboutIcon)
                        .accessibilityLabel("Meantime application icon")
                    VStack(alignment: .leading, spacing: Token.Space.xxs) {
                        Text("Meantime")
                            .font(.title2.weight(.semibold))
                        Text("World clocks in your menu bar.")
                            .foregroundStyle(.secondary)
                        Text("Developed by Marton Paulo")
                            .font(Token.Font.secondary)
                            .foregroundStyle(Token.Color.secondaryText)
                            .padding(.top, Token.Space.xxs)
                    }
                }
                .padding(.vertical, Token.Space.xs)
                LabeledContent("Version", value: "\(version) (build \(build))")
                LabeledContent(
                    "Bundle identifier",
                    value: Bundle.main.bundleIdentifier ?? "com.martonpaulo.meantime")
            }

            Section {
                Link(
                    "Meantime Website",
                    destination: URL(string: "https://meantime.martonpaulo.com/")!)
                Link(
                    "Meantime on GitHub",
                    destination: URL(string: "https://github.com/martonpaulo/meantime")!)
                Link(
                    "Report an Issue",
                    destination: ReportBugLink.url)
                Link(
                    "Latest Release",
                    destination: URL(string: "https://github.com/martonpaulo/meantime/releases/latest")!)
            }

            Section {
                LabeledContent("License", value: "MIT")
                Text("Release builds include Sparkle for automatic updates.")
                    .font(Token.Font.secondary)
                    .foregroundStyle(Token.Color.secondaryText)
            } footer: {
                if let credit {
                    Text(credit)
                        .font(Token.Font.secondary)
                        .foregroundStyle(Token.Color.secondaryText)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .formStyle(.grouped)
        .scrollIndicators(.hidden)
        .frame(width: Token.Size.paneWidth, height: Token.Size.paneHeight)
    }
}

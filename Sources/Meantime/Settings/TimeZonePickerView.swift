import MeantimeKit
import SwiftUI

/// The first stage of Add Clock, embedded in the Clocks settings pane. Search
/// covers every time zone at once and, after a pause in the typing, any city that
/// Apple's place search finds (#48). Selecting a row opens its draft.
struct TimeZonePickerView: View {
    let finder: any PlaceFinding
    let onSelect: (String) -> Void
    let onSelectPlace: (Place) -> Void
    let onCancel: () -> Void

    @State private var query = ""
    @State private var entries: [TimeZoneCatalog.Entry] = []
    @State private var placeState = PlaceSearch.State.idle

    private var filtered: [TimeZoneCatalog.Entry] {
        entries.filter { TimeZoneCatalog.matches($0, query: query) }
    }

    /// Regions in canonical order, only those with matches.
    private var sections: [(region: String, entries: [TimeZoneCatalog.Entry])] {
        let grouped = Dictionary(grouping: filtered, by: \.region)
        return TimeZoneCatalog.regionOrder.compactMap { region in
            guard let matches = grouped[region], !matches.isEmpty else { return nil }
            return (region, matches)
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if filtered.isEmpty, !hasPlaces {
                emptyState
            } else {
                resultList
            }
        }
        .onAppear {
            entries = TimeZoneCatalog.entries()
        }
        .task(id: query) { await searchPlaces() }
    }

    private var hasPlaces: Bool {
        if case .found = placeState { true } else { false }
    }

    /// One search for each pause in the typing. A newer text cancels this task, whose answer is then dropped.
    private func searchPlaces() async {
        guard let request = PlaceSearch.request(for: query) else {
            placeState = .idle
            return
        }
        placeState = .searching
        do { try await Task.sleep(for: PlaceSearch.typingPause) } catch { return }
        if let state = await PlaceSearch.result(for: request, from: finder) { placeState = state }
    }

    /// The back control sits inline with the title, as a leading chevron, rather
    /// than on its own row: it stays discoverable in the top-left (and keeps the
    /// Escape shortcut) without pushing the title, search field, and list down.
    private var header: some View {
        VStack(alignment: .leading, spacing: Token.Space.sm) {
            HStack(spacing: Token.Space.sm) {
                Button(action: onCancel) {
                    Image(systemName: "chevron.left")
                        .font(.headline)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.link)
                .keyboardShortcut(.cancelAction)
                .help("Back to Clocks")
                .accessibilityLabel("Back to Clocks")
                Text("Choose a Time Zone").font(.headline)
                Spacer()
            }
            SearchField(text: $query, prompt: "Any city, time zone, or abbreviation")
        }
        .padding(Token.Space.lg)
    }

    private var emptyState: some View {
        Group {
            switch placeState {
            case .searching:
                ProgressView("Searching for cities…")
            case .failed:
                ContentUnavailableView {
                    Label("City Search Is Not Available", systemImage: "wifi.slash")
                } description: {
                    Text(Self.failedMessage)
                }
            case .idle, .found, .nothingFound:
                ContentUnavailableView {
                    Label("No Matching Cities or Time Zones", systemImage: "globe")
                } description: {
                    Text("Try a city, IANA identifier, GMT offset, or abbreviation.")
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private static let failedMessage =
        "Check your internet connection, or type a time zone, such as Europe/Madrid."

    private var resultList: some View {
        List {
            citySection
            ForEach(sections, id: \.region) { section in
                Section(section.region) {
                    ForEach(section.entries) { entry in
                        PickerRow(
                            flag: RegionFlag.emoji(for: entry.id), title: entry.city,
                            offsetSeconds: entry.offsetSeconds,
                            accessibilityName: "\(entry.city), \(entry.region)"
                        ) { onSelect(entry.id) }
                    }
                }
            }
        }
        .listStyle(.inset)
        .scrollIndicators(.hidden)
    }

    /// The cities stand above the time zones, which stay usable while a search runs or fails.
    @ViewBuilder private var citySection: some View {
        switch placeState {
        case .idle, .nothingFound:
            EmptyView()
        case .searching:
            Section("Cities") { Note("Searching for cities…") }
        case .failed:
            Section("Cities") { Note("City search is not available. \(Self.failedMessage)") }
        case .found(let places):
            Section("Cities") {
                ForEach(places) { place in
                    PickerRow(
                        flag: RegionFlag.emoji(for: place.timeZoneID), title: place.name, detail: place.detail,
                        offsetSeconds: place.offsetSeconds,
                        accessibilityName: "\(place.name), \(place.detail)"
                    ) { onSelectPlace(place) }
                }
            }
        }
    }

}

/// Quiet text: a second line, or what the city search is doing.
private struct Note: View {
    let text: String

    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(Token.Font.secondary)
            .foregroundStyle(Token.Color.secondaryText)
    }
}

/// One selectable result: flag, name, an optional second line, and current GMT offset.
private struct PickerRow: View {
    let flag: String
    let title: String
    var detail = ""
    let offsetSeconds: Int
    let accessibilityName: String
    let select: () -> Void

    @State private var isHovering = false

    var body: some View {
        Button(action: select) {
            HStack(spacing: Token.Space.md) {
                Text(flag)
                VStack(alignment: .leading, spacing: Token.Space.xxxs) {
                    Text(title)
                        .foregroundStyle(Token.Color.primaryText)
                    if !detail.isEmpty {
                        Note(detail).lineLimit(1)
                    }
                }
                Spacer()
                Text(ZoneOffset.caption(offsetSeconds: offsetSeconds))
                    .font(Token.Font.secondary.monospacedDigit())
                    .foregroundStyle(Token.Color.secondaryText)
            }
            .padding(.vertical, Token.Space.xs)
            .padding(.horizontal, Token.Space.xs)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .listRowBackground(
            RoundedRectangle(cornerRadius: Token.Radius.sm)
                .fill(isHovering ? Token.Color.rowHighlight : .clear)
        )
        .onHover { isHovering = $0 }
        .accessibilityLabel(accessibilityName)
    }
}

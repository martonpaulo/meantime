import Foundation
import Testing

@testable import MeantimeKit

@MainActor
@Suite struct PlaceSearchTests {
    private struct Finder: PlaceFinding {
        var answer: Result<[PlaceCandidate], URLError>

        func candidates(for query: String) async throws -> [PlaceCandidate] {
            try answer.get()
        }
    }

    private let rio = PlaceCandidate(
        name: "Rio de Janeiro", detail: "Rio de Janeiro, Brazil", timeZone: TimeZone(identifier: "America/Sao_Paulo"))

    @Test func rioDeJaneiroBecomesAClockNamedAsTyped() async throws {
        let state = await PlaceSearch.result(for: "Rio de Janeiro", from: Finder(answer: .success([rio])))
        guard case .found(let places) = state else {
            Issue.record("expected a place, got \(String(describing: state))")
            return
        }
        let place = try #require(places.first)
        #expect(place.timeZoneID == "America/Sao_Paulo")

        var draft = ClockEditDraft(place: place)
        #expect(draft.clock.displayLabel == "Rio de Janeiro")
        #expect(draft.clock.timeZoneID == "America/Sao_Paulo")

        let preferences = Preferences(store: TestPreferenceStore())
        let isAdded = draft.commit(to: preferences)
        #expect(isAdded)
        #expect(preferences.clocks.last?.displayLabel == "Rio de Janeiro")
    }

    /// Finding a place never hides the time zones that the same text matches.
    @Test(arguments: [("Sao Paulo", "America/Sao_Paulo"), ("Etc/GMT+3", "Etc/GMT+3")])
    func anIdentifierSearchStillFindsItsZone(query: String, identifier: String) {
        let found = TimeZoneCatalog.entries().filter { TimeZoneCatalog.matches($0, query: query) }
        #expect(found.contains { $0.id == identifier })
    }

    @Test func anEmptyAnswerAndAFailedSearchAreTwoStates() async {
        let empty = await PlaceSearch.result(for: "Xyzzy", from: Finder(answer: .success([])))
        #expect(empty == .nothingFound)
        let offline = await PlaceSearch.result(
            for: "Osaka", from: Finder(answer: .failure(URLError(.notConnectedToInternet))))
        #expect(offline == .failed)
    }

    @Test func aResultWithoutNameOrTimeZoneIsLeftOutAndARepeatedOneShownOnce() {
        let places = PlaceSearch.places(from: [
            PlaceCandidate(name: "Nowhere", detail: nil, timeZone: nil),
            PlaceCandidate(name: "  ", detail: nil, timeZone: rio.timeZone),
            rio, rio,
        ])
        #expect(places.map(\.name) == ["Rio de Janeiro"])
    }

    @Test func onlyATextWorthARequestIsSent() {
        #expect(PlaceSearch.request(for: " ") == nil)
        #expect(PlaceSearch.request(for: "O") == nil)
        #expect(PlaceSearch.request(for: " Osaka ") == "Osaka")
    }

    /// A label has a limit, and a clock over it could not be saved.
    @Test func aVeryLongNameIsCutToTheLabelLimit() {
        let name = String(repeating: "a", count: UserInputPolicy.labelLimit + 5)
        let place = Place(name: name, detail: "", timeZoneID: "Europe/London", offsetSeconds: 0)
        #expect(ClockEditDraft(place: place).canCommit)
    }

    /// A name equal to the zone's own city stays the default, so the label is not stored twice.
    @Test func aNameEqualToTheZonesCityIsNotACustomLabel() {
        let place = Place(name: "Tokyo", detail: "Japan", timeZoneID: "Asia/Tokyo", offsetSeconds: 32400)
        #expect(ClockEditDraft(place: place).clock.customLabel == nil)
    }
}

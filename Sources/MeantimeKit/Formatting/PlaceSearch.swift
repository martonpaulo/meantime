import Foundation

/// A city that a place search found, ready to become a clock: its name labels the clock and its time
/// zone drives it.
public struct Place: Identifiable, Hashable, Sendable {
    public let name: String
    /// Region or country, so that two cities of one name can be told apart.
    public let detail: String
    /// IANA identifier, e.g. `America/Sao_Paulo`.
    public let timeZoneID: String
    public let offsetSeconds: Int

    public var id: String { "\(name)|\(detail)|\(timeZoneID)" }
}

/// What the search service answers for one result, before the rules below read it. Any field can be
/// missing.
public struct PlaceCandidate: Sendable {
    public let name: String?
    public let detail: String?
    public let timeZone: TimeZone?

    public init(name: String?, detail: String?, timeZone: TimeZone?) {
        self.name = name
        self.detail = detail
        self.timeZone = timeZone
    }
}

/// The one thing the picker needs from outside the Mac: cities for a typed text. An empty list means that
/// nothing was found; an error means that the search did not work, as with no internet connection.
@MainActor
public protocol PlaceFinding {
    func candidates(for query: String) async throws -> [PlaceCandidate]
}

/// The city part of the time zone picker (#48): what is searched, which answers become places, and which
/// state the picker shows.
@MainActor
public enum PlaceSearch {
    public enum State: Equatable, Sendable {
        case idle
        case searching
        case found([Place])
        case nothingFound
        case failed
    }

    /// One letter names no city, so it is not sent.
    public static let minimumQueryLength = 2
    /// The search waits for a pause in the typing, so a word is one request and not one for each letter.
    public static let typingPause = Duration.milliseconds(300)

    /// The text to send, or nil when there is nothing worth a request.
    public static func request(for query: String) -> String? {
        let trimmed = query.meantimeTrimmed
        return trimmed.count >= minimumQueryLength ? trimmed : nil
    }

    /// A result with no name or no time zone cannot become a clock and is left out. The service's order
    /// stays, as it puts the best match first.
    public static func places(from candidates: [PlaceCandidate], at date: Date = Date()) -> [Place] {
        var seen = Set<Place.ID>()
        return candidates.compactMap { candidate in
            guard let name = candidate.name?.meantimeTrimmed, !name.isEmpty,
                let zone = candidate.timeZone
            else { return nil }
            let place = Place(
                name: name, detail: candidate.detail?.meantimeTrimmed ?? "",
                timeZoneID: zone.identifier, offsetSeconds: zone.secondsFromGMT(for: date))
            return seen.insert(place.id).inserted ? place : nil
        }
    }

    /// The state after one search. Cancelled work returns nil: a newer text has its own search.
    public static func result(for request: String, from finder: some PlaceFinding) async -> State? {
        do {
            let candidates = try await finder.candidates(for: request)
            guard !Task.isCancelled else { return nil }
            let found = places(from: candidates)
            return found.isEmpty ? .nothingFound : .found(found)
        } catch {
            return Task.isCancelled ? nil : .failed
        }
    }
}

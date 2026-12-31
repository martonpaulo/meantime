import MapKit
import MeantimeKit

/// Finds cities with Apple's place search, as the Clock app does. It sends the typed text to Apple and
/// nothing else, and only while a person searches in the time zone picker (rule PRD-1, #48).
struct MapPlaceFinder: PlaceFinding {
    func candidates(for query: String) async throws -> [PlaceCandidate] {
        let request = MKLocalSearch.Request(naturalLanguageQuery: query)
        request.resultTypes = .address
        request.addressFilter = MKAddressFilter(including: .locality)
        let search = MKLocalSearch(request: request)
        // The completion form keeps MapKit's own types on the main actor: only plain values leave it.
        return try await withCheckedThrowingContinuation { continuation in
            search.start { response, error in
                if let response {
                    continuation.resume(returning: response.mapItems.map(Self.candidate))
                } else if (error as? MKError)?.code == .placemarkNotFound {
                    continuation.resume(returning: [])
                } else {
                    continuation.resume(throwing: error ?? MKError(.unknown))
                }
            }
        }
    }

    private static func candidate(_ item: MKMapItem) -> PlaceCandidate {
        let address = item.addressRepresentations
        return PlaceCandidate(
            name: address?.cityName ?? item.name,
            detail: address?.fullAddress(includingRegion: true, singleLine: true) ?? address?.regionName,
            timeZone: item.timeZone)
    }
}

import Foundation

/// The command-line modes' product output: the diagnostics' pass and FAIL lines. It is the
/// mode's result, not a diagnostic of the app, so it goes to standard output, unbuffered.
enum CommandLineOutput {
    static func line(_ text: String) {
        FileHandle.standardOutput.write(Data((text + "\n").utf8))
    }
}

#if DEBUG
    /// The fixed instants the Debug-only modes run at, so their output is the same on every machine.
    enum FixtureInstant {
        static func utc(_ text: String) -> Date {
            guard let date = ISO8601DateFormatter().date(from: text) else { fatalError("no instant \(text)") }
            return date
        }
    }
#endif

import Foundation
import os

/// Diagnostics through the unified log, one `Logger` per area (#27). Read them with
/// `log stream --level debug --predicate 'subsystem == "com.martonpaulo.meantime"'`; the unbundled
/// `swift build` binary logs under its process name instead.
///
/// Privacy: the unified log redacts dynamic values unless they are marked. User content, such
/// as a clock's label, stays `privacy: .private`.
enum Log {
    /// The bundle identifier, read at runtime, so no literal identifier lives in code.
    static let subsystem = Bundle.main.bundleIdentifier ?? ProcessInfo.processInfo.processName

    static let capture = Logger(subsystem: subsystem, category: "capture")
}

/// The command-line modes' product output: the diagnostics' pass and FAIL lines and the
/// capture protocol lines that `scripts/capture-screenshots.sh` reads. It is the mode's
/// result, not a diagnostic, so it goes to standard output, unbuffered, never to the log.
enum CommandLineOutput {
    static func line(_ text: String) {
        FileHandle.standardOutput.write(Data((text + "\n").utf8))
    }
}

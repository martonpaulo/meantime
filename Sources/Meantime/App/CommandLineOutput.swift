import Foundation

/// The command-line modes' product output: the diagnostics' pass and FAIL lines. It is the
/// mode's result, not a diagnostic of the app, so it goes to standard output, unbuffered.
enum CommandLineOutput {
    static func line(_ text: String) {
        FileHandle.standardOutput.write(Data((text + "\n").utf8))
    }
}

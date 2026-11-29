import AppKit
import WebKit
import MeantimeKit

/// Fits Sparkle's update window to its release notes (#33). Sparkle has no API
/// for the window's size and restores the last one it saved, so the notes opened
/// in a scroll view or with empty space below them.
///
/// Public API only: the window is found by the frame autosave name Sparkle gives
/// it, and the notes by their `WKWebView`. When either is missing (another Sparkle
/// version, no notes), nothing happens and Sparkle's own size stays. The load is
/// observed, never polled, and the observation ends when the window closes.
@MainActor
final class UpdateAlertSizer {
    /// `SUUpdateAlert`'s frame autosave name in Sparkle 2.
    static let windowAutosaveName = "SUUpdateAlert2"

    /// The bottom of the notes, in document coordinates. Not the root's
    /// `scrollHeight`, which is never less than the viewport: a window Sparkle
    /// restored taller than its notes would then never shrink (#33).
    private static let contentHeightScript =
        "Math.ceil(document.querySelector('main').getBoundingClientRect().bottom + window.scrollY)"

    private var loading: NSKeyValueObservation?
    private var closing: (any NSObjectProtocol)?

    /// Called when Sparkle is about to show an update; the window appears on
    /// the next turn of the run loop.
    func fitWhenShown() {
        DispatchQueue.main.async { [weak self] in self?.attach() }
    }

    private func attach() {
        detach()
        guard
            let window = NSApp.windows.first(where: {
                $0.frameAutosaveName == Self.windowAutosaveName
            }),
            let contentView = window.contentView,
            let webView = Self.webView(in: contentView)
        else {
            return
        }
        // Every finished load of a web page is measured: the window can appear
        // before its notes start loading, when `isLoading` is false for a blank page.
        loading = webView.observe(\.isLoading, options: [.initial, .new]) {
            [weak self] webView, _ in
            MainActor.assumeIsolated {
                guard !webView.isLoading, webView.url?.scheme?.hasPrefix("http") == true
                else { return }
                self?.measure(webView, in: window)
            }
        }
        closing = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification, object: window, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.detach() }
        }
    }

    private func detach() {
        loading = nil
        if let closing { NotificationCenter.default.removeObserver(closing) }
        closing = nil
    }

    private func measure(_ webView: WKWebView, in window: NSWindow) {
        webView.evaluateJavaScript(Self.contentHeightScript) { result, _ in
            MainActor.assumeIsolated {
                guard let height = (result as? NSNumber)?.doubleValue,
                    let screen = window.screen ?? NSScreen.main
                else { return }
                let frame = UpdateAlertSizing.fittedFrame(
                    window: Self.panelRect(window.frame),
                    notesViewHeight: webView.frame.height,
                    contentHeight: height,
                    minimumHeight: window.minSize.height,
                    visibleScreen: Self.panelRect(screen.visibleFrame))
                window.setFrame(
                    NSRect(x: frame.x, y: frame.y, width: frame.width, height: frame.height),
                    display: true, animate: false)
            }
        }
    }

    private static func panelRect(_ rect: NSRect) -> PanelRect {
        PanelRect(x: rect.minX, y: rect.minY, width: rect.width, height: rect.height)
    }

    private static func webView(in view: NSView) -> WKWebView? {
        if let webView = view as? WKWebView { return webView }
        for subview in view.subviews {
            if let found = webView(in: subview) { return found }
        }
        return nil
    }
}

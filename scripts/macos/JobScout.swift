import AppKit
import Darwin
import WebKit

private let dashboard = URL(string: "http://127.0.0.1:8765/")!

private func isDashboard(_ url: URL) -> Bool {
    url.scheme == dashboard.scheme && url.host == dashboard.host && url.port == dashboard.port
}

final class DesktopApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1100, height: 780),
        styleMask: [.titled, .closable, .miniaturizable, .resizable],
        backing: .buffered,
        defer: false
    )
    private let webView = WKWebView()
    private var connectionAttempts = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenus()
        window.title = "Job Scout"
        window.minSize = NSSize(width: 390, height: 500)
        window.isReleasedWhenClosed = false
        window.contentView = webView
        webView.navigationDelegate = self
        webView.uiDelegate = self
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        openDashboard()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        if let url = webView.url, isDashboard(url), !webView.isLoading {
            webView.evaluateJavaScript("if (typeof load === 'function') load();")
        }
    }

    @objc private func openDashboard() {
        connectionAttempts = 0
        webView.load(URLRequest(url: dashboard))
    }

    private func installMenus() {
        let menu = NSMenu()
        NSApp.mainMenu = menu

        let applicationItem = NSMenuItem()
        let applicationMenu = NSMenu()
        applicationItem.submenu = applicationMenu
        menu.addItem(applicationItem)
        applicationMenu.addItem(withTitle: "Quit Job Scout", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        editItem.submenu = edit
        menu.addItem(editItem)
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        viewItem.submenu = view
        menu.addItem(viewItem)
        let reload = view.addItem(withTitle: "Reload Dashboard", action: #selector(openDashboard), keyEquivalent: "r")
        reload.target = self
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let failure = error as NSError
        guard failure.code != NSURLErrorCancelled else { return }
        if connectionAttempts < 3 {
            connectionAttempts += 1
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                self?.webView.load(URLRequest(url: dashboard))
            }
        } else {
            webView.loadHTMLString("""
                <!doctype html><html lang="en"><meta name="viewport" content="width=device-width">
                <title>Job Scout</title><body style="font:16px system-ui;color:#18392e;padding:36px">
                <h1>Job Scout is unavailable</h1><p>The background service could not be reached.</p>
                <a href="http://127.0.0.1:8765/">Retry dashboard</a></body></html>
                """, baseURL: nil)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if isDashboard(url) || url.absoluteString == "about:blank" {
            decisionHandler(.allow)
            return
        }
        if action.navigationType == .linkActivated && action.targetFrame != nil
            && ["https", "http"].contains(url.scheme ?? "") {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(action.targetFrame == nil ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, action.navigationType == .linkActivated,
           ["https", "http"].contains(url.scheme ?? "") {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(navigationResponse.response.url?.path == "/export.csv" ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.url : nil)
        }
    }
}

private func watchWake() -> Never {
    // The parent holds this pipe open for its lifetime, even if launchd stops it abruptly.
    DispatchQueue.global().async {
        _ = readLine()
        exit(0)
    }
    let workspace = NSWorkspace.shared
    let observer = workspace.notificationCenter.addObserver(
        forName: NSWorkspace.didWakeNotification, object: workspace, queue: .main
    ) { _ in
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
            print("wake")
            fflush(stdout)
        }
    }
    withExtendedLifetime(observer) { dispatchMain() }
}

private func writeIcon(to path: String) -> Never {
    let size = NSSize(width: 1024, height: 1024)
    let icon = NSImage(size: size, flipped: false) { _ in
        let tile = NSRect(x: 76, y: 76, width: 872, height: 872)
        let outline = NSBezierPath(roundedRect: tile, xRadius: 190, yRadius: 190)
        NSGradient(starting: NSColor(srgbRed: 0.23, green: 0.48, blue: 0.35, alpha: 1),
                   ending: NSColor(srgbRed: 0.10, green: 0.28, blue: 0.22, alpha: 1))?.draw(in: outline, angle: -55)
        NSColor.white.setStroke()
        let arrow = NSBezierPath()
        arrow.lineWidth = 65
        arrow.lineCapStyle = .round
        arrow.lineJoinStyle = .round
        arrow.move(to: NSPoint(x: 330, y: 350))
        arrow.line(to: NSPoint(x: 690, y: 710))
        arrow.move(to: NSPoint(x: 455, y: 710))
        arrow.line(to: NSPoint(x: 690, y: 710))
        arrow.line(to: NSPoint(x: 690, y: 475))
        arrow.stroke()
        return true
    }
    guard let tiff = icon.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
          let png = bitmap.representation(using: .png, properties: [:]) else { exit(1) }
    do {
        try png.write(to: URL(fileURLWithPath: path))
    } catch {
        fputs("Could not write Job Scout icon: \(error)\n", stderr)
        exit(1)
    }
    exit(0)
}

let arguments = Array(CommandLine.arguments.dropFirst())
if arguments.first == "--watch-wake" { watchWake() }
if arguments.count == 2, arguments.first == "--write-icon" { writeIcon(to: arguments[1]) }

let app = NSApplication.shared
let delegate = DesktopApp()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()

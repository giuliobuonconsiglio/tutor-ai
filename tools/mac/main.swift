// Tutor AI.app: una finestra propria per il tutor, che parte e si chiude insieme all'app.
// Il programma vero sta fuori dall'app, in una cartella: gli aggiornamenti non richiedono di rifare l'app.
import AppKit
import WebKit

let selfTest = CommandLine.arguments.contains("--prova")   // apre, controlla la pagina, scrive l'esito ed esce

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var web: WKWebView!
    let spinner = NSProgressIndicator()
    let label = NSTextField(labelWithString: "Avvio del tutor…")
    var server = Process()
    var keepAlive = Pipe()          // chiuso il nostro capo, serve.py si ferma
    var output = Pipe()
    var problem = ""                // riga «ERRORE …» di setup.sh
    var pending = Data()
    var home: URL?
    var quitting = false
    var saved: [ObjectIdentifier: URL] = [:]
    var focus: Focus?               // sessioni di concentrazione, vedi concentrazione.swift

    // MARK: avvio e chiusura
    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        buildWindow()
        start()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        focus?.finish()
        try? keepAlive.fileHandleForWriting.close()
        if server.isRunning { server.terminate() }
    }

    /// Due modi: con TutorFolder nell'Info.plist usa quella cartella (il Mac dove si sviluppa); senza, è una copia condivisa,
    /// che porta con sé il programma e la prima volta prepara tutto in Libreria/Application Support/Tutor AI.
    func start() {
        if let path = Bundle.main.object(forInfoDictionaryKey: "TutorFolder") as? String {
            let dir = URL(fileURLWithPath: path)
            guard FileManager.default.fileExists(atPath: dir.appendingPathComponent("tools/mac/serve.py").path) else {
                fail("Non trovo la cartella del tutor", "La cartella «tutor-ai» è stata spostata o rinominata. Rimettila dov'era e riapri l'app.")
                return
            }
            home = dir
            serve(python: dir.appendingPathComponent(".venv/bin/python"), program: dir)
            return
        }
        let user = FileManager.default.homeDirectoryForCurrentUser
        let dir = ProcessInfo.processInfo.environment["TUTOR_HOME"].map { URL(fileURLWithPath: $0) }
            ?? user.appendingPathComponent("Library/Application Support/Tutor AI")
        let resources = Bundle.main.resourceURL!
        home = dir
        problem = ""
        run(URL(fileURLWithPath: "/bin/sh"), [resources.appendingPathComponent("setup.sh").path, resources.path, dir.path], env: [:]) { status in
            if status == 0 {
                self.serve(python: dir.appendingPathComponent("ambiente/bin/python"), program: dir.appendingPathComponent("programma"), shared: dir)
            } else {
                self.fail("La preparazione non è finita", self.problem.isEmpty
                    ? "Controlla la connessione a Internet e riapri l'app: riprende da dove era.\n\n" + self.lastLog() : self.problem)
            }
        }
    }

    func serve(python: URL, program: URL, shared: URL? = nil) {
        var env = shared.map { ["TUTOR_HOME": $0.path] } ?? [:]
        let folder = (shared ?? program).appendingPathComponent("data/concentrazione")
        env["TUTOR_CONCENTRAZIONE"] = folder.path           // dice alla pagina che questa app sa usare la webcam
        if focus == nil {
            focus = Focus(folder: folder)
            focus?.recording = { [weak self] in self?.web.microphoneCaptureState == .active }
            focus?.openWindow = { [weak self] in
                self?.window.deminiaturize(nil)
                self?.window.makeKeyAndOrderFront(nil)
                NSApp.activate(ignoringOtherApps: true)
            }
        }
        run(python, [program.appendingPathComponent("tools/mac/serve.py").path], env: env) { status in
            if status == 75 {                       // aggiornamento installato: si riparte con il programma nuovo
                self.web.isHidden = true
                self.label.stringValue = "Riapro il tutor aggiornato…"
                self.label.isHidden = false
                self.spinner.startAnimation(nil)
                self.start()
            } else {
                self.fail("Il tutor si è fermato", self.lastLog())
            }
        }
    }

    func run(_ program: URL, _ arguments: [String], env extra: [String: String], ended: @escaping (Int32) -> Void) {
        server = Process()
        keepAlive = Pipe()
        output = Pipe()
        pending = Data()
        server.executableURL = program
        server.arguments = arguments
        // Un'app aperta dal Finder non eredita le impostazioni del Terminale: senza questo Whisper non trova ffmpeg.
        var env = ProcessInfo.processInfo.environment
        let local = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin").path   // qui c'è ffmpeg
        env["PATH"] = local + ":/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
        env["PYTHONUTF8"] = "1"
        server.environment = env.merging(extra) { $1 }
        server.standardInput = keepAlive
        server.standardOutput = output
        server.standardError = FileHandle.nullDevice
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { self?.read(data) }
        }
        server.terminationHandler = { [weak self] process in
            let status = process.terminationStatus
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {     // prima finiscono di arrivare le ultime righe
                guard let self = self, !self.quitting else { return }
                ended(status)
            }
        }
        do { try server.run() } catch { fail("Il tutor non parte", error.localizedDescription) }
    }

    func read(_ data: Data) {
        pending.append(data)
        while let end = pending.firstIndex(of: 10) {
            let line = String(decoding: pending.prefix(upTo: end), as: UTF8.self)
            pending.removeSubrange(pending.startIndex...end)
            if line.hasPrefix("READY "), let url = URL(string: String(line.dropFirst(6))) { web.load(URLRequest(url: url)) }
            if line.hasPrefix("FASE ") { label.stringValue = String(line.dropFirst(5)) }
            if line.hasPrefix("ERRORE ") { problem = String(line.dropFirst(7)) }
        }
    }

    func lastLog() -> String {
        let log = ProcessInfo.processInfo.environment["TUTOR_LOG"].map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Tutor AI.log")
        let text = (try? String(contentsOf: log, encoding: .utf8)) ?? ""
        return text.split(separator: "\n").suffix(6).joined(separator: "\n") + "\n\nChiudi e riapri l'app. I tuoi dati sono salvati."
    }

    func fail(_ title: String, _ text: String) {
        if selfTest { print("ERRORE \(title): \(text)"); fflush(stdout); quitting = true; NSApp.terminate(nil); return }
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: "Chiudi")
        alert.runModal()
        quitting = true
        NSApp.terminate(nil)
    }

    // MARK: finestra e menu
    func buildWindow() {
        let screen = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1280, height: 800)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: min(1320, screen.width * 0.92), height: min(900, screen.height * 0.92)),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.title = "Tutor AI"
        window.titleVisibility = .hidden            // la pagina arriva fino in alto, sotto i tre pulsanti
        window.titlebarAppearsTransparent = true
        window.minSize = NSSize(width: 760, height: 520)
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("TutorAI")
        let conf = WKWebViewConfiguration()
        conf.mediaTypesRequiringUserActionForPlayback = []
        conf.userContentController.addUserScript(WKUserScript(source: "document.documentElement.classList.add('mac')",   // per style.css
                                                              injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame: window.contentView!.bounds, configuration: conf)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsMagnification = true
        web.isHidden = true
        window.contentView!.addSubview(web)
        spinner.style = .spinning
        spinner.isDisplayedWhenStopped = false      // altrimenti resta fermo sopra la pagina
        spinner.startAnimation(nil)
        label.textColor = .secondaryLabelColor
        let stack = NSStackView(views: [spinner, label])
        stack.orientation = .vertical
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        window.contentView!.addSubview(stack)
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo: window.contentView!.centerXAnchor),
                                     stack.centerYAnchor.constraint(equalTo: window.contentView!.centerYAnchor)])
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func buildMenu() {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            let sub = NSMenu(title: title)
            item.submenu = sub
            bar.addItem(item)
            return sub
        }
        func add(_ sub: NSMenu, _ title: String, _ action: Selector, _ key: String, _ mods: NSEvent.ModifierFlags = .command) {
            sub.addItem(withTitle: title, action: action, keyEquivalent: key).keyEquivalentModifierMask = mods
        }
        let app = menu("Tutor AI")
        add(app, "Informazioni su Tutor AI", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), "", [])
        add(app, "Mostra la cartella del tutor", #selector(showFolder), "", [])
        app.addItem(.separator())
        add(app, "Nascondi Tutor AI", #selector(NSApplication.hide(_:)), "h")
        add(app, "Esci da Tutor AI", #selector(NSApplication.terminate(_:)), "q")
        let edit = menu("Modifica")
        add(edit, "Annulla", Selector(("undo:")), "z")
        add(edit, "Ripristina", Selector(("redo:")), "z", [.command, .shift])
        edit.addItem(.separator())
        add(edit, "Taglia", #selector(NSText.cut(_:)), "x")
        add(edit, "Copia", #selector(NSText.copy(_:)), "c")
        add(edit, "Incolla", #selector(NSText.paste(_:)), "v")
        add(edit, "Seleziona tutto", #selector(NSText.selectAll(_:)), "a")
        let view = menu("Vista")
        add(view, "Ricarica", #selector(reload), "r")
        add(view, "Ingrandisci", #selector(zoomIn), "+")
        add(view, "Riduci", #selector(zoomOut), "-")
        add(view, "Dimensioni reali", #selector(zoomReset), "0")
        add(view, "Schermo intero", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])
        let win = menu("Finestra")
        add(win, "Contrai", #selector(NSWindow.performMiniaturize(_:)), "m")
        add(win, "Chiudi", #selector(NSWindow.performClose(_:)), "w")
        NSApp.mainMenu = bar
        NSApp.windowsMenu = win
    }

    @objc func reload() { web.reload() }
    @objc func zoomIn() { web.pageZoom = min(web.pageZoom + 0.1, 2) }
    @objc func zoomOut() { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func zoomReset() { web.pageZoom = 1 }
    @objc func showFolder() { if let dir = home { NSWorkspace.shared.activateFileViewerSelecting([dir]) } }

    // MARK: pagina
    func isLocal(_ url: URL) -> Bool {
        ["localhost", "127.0.0.1"].contains(url.host ?? "") || ["about", "blob", "data"].contains(url.scheme ?? "")
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if action.shouldPerformDownload { decisionHandler(.download); return }
        if isLocal(url) { decisionHandler(.allow); return }
        if action.navigationType == .linkActivated { NSWorkspace.shared.open(url) }   // siti esterni: nel browser
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url {
            if action.shouldPerformDownload || isLocal(url) { webView.load(action.request) } else { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard web.isHidden else { return }          // pagina ricaricata: è già in vista
        web.alphaValue = 0                          // trasparente, non nascosta: da nascosta WebKit la rallenta
        web.isHidden = false
        waitForContent(until: Date() + 90)
    }

    /// Al primo avvio Python impiega anche mezzo minuto a disegnare la pagina: finché è vuota restano rotellina e scritta.
    func waitForContent(until limit: Date) {
        web.evaluateJavaScript("document.querySelector('.st-key-nav') !== null") { value, _ in
            guard value as? Bool == true || Date() > limit else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForContent(until: limit) }
                return
            }
            self.spinner.stopAnimation(nil)
            self.label.isHidden = true
            self.web.alphaValue = 1
            self.window.makeFirstResponder(self.web)
            if self.selfTest { DispatchQueue.main.asyncAfter(deadline: .now() + 5) { self.report() } }
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    func report() {
        let js = "JSON.stringify({sicura: isSecureContext, microfono: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia), "
            + "registratore: typeof MediaRecorder, titolo: document.title, testo: document.body.innerText.slice(0, 600), "
            + "eccezioni: document.querySelectorAll('[data-testid=stException]').length})"
        web.evaluateJavaScript(js) { value, error in
            print("PROVA \(value ?? error?.localizedDescription ?? "nessun esito")")
            fflush(stdout)
            guard let photo = ProcessInfo.processInfo.environment["TUTOR_FOTO"] else { NSApp.terminate(nil); return }
            self.web.takeSnapshot(with: nil) { image, _ in      // foto della sola pagina: non serve registrare lo schermo
                if let tiff = image?.tiffRepresentation, let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
                    try? png.write(to: URL(fileURLWithPath: photo))
                }
                NSApp.terminate(nil)
            }
        }
    }

    // MARK: microfono, scelta dei file, download
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(origin.host == "localhost" && type == .microphone ? .grant : .deny)   // poi chiede macOS, una volta
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.beginSheetModal(for: window) { answer in
            guard answer == .OK, let url = panel.url else { completionHandler(nil); return }
            try? FileManager.default.removeItem(at: url)     // WebKit non sovrascrive: la conferma l'ha già data il pannello
            self.saved[ObjectIdentifier(download)] = url
            completionHandler(url)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let url = saved.removeValue(forKey: ObjectIdentifier(download)) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        guard saved.removeValue(forKey: ObjectIdentifier(download)) != nil else { return }    // annullato da chi usa l'app
        let alert = NSAlert(error: error)
        alert.beginSheetModal(for: window)
    }
}

if let i = CommandLine.arguments.firstIndex(of: "--prova-concentrazione") { focusSelfTest(Array(CommandLine.arguments[(i + 1)...])) }
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()

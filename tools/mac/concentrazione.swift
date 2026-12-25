// Concentrazione: la webcam guarda dove guardi, misura il tempo e ti richiama con un meme, un video o una suoneria.
// Dove guardi lo calcola sguardo.swift. I fotogrammi vengono buttati subito: niente viene salvato o mandato in rete.
// La pagina «Concentrazione» parla con questa parte con tre file, vedi tutor/concentrazione.py:
//   comando.json (dalla pagina), stato.json (verso la pagina), sessioni/*.json (i risultati).
import AppKit
import AVFoundation
import AVKit

enum Reason: String { case assente, testa, giu, occhi, chiusi }

// MARK: concentrato o no (solo calcoli: si prova con --prova-concentrazione)

struct Judge {
    var gaze = Gaze()
    var areas = [NSRect(x: -1, y: -1, width: 2, height: 2)]     // gli schermi
    var paper = false               // studio su carta: guardare in basso va bene
    var scale = 1.0                 // sensibilità: più piccolo = più severo
    private var recent: [SIMD2<Double>] = []
    private(set) var point: SIMD2<Double>?

    /// nil = sta studiando
    mutating func reason(_ look: Look?) -> Reason? {
        guard let l = look else { recent = []; point = nil; return .assente }
        if l.open < gaze.open * 0.4 { return paper ? nil : .chiusi }        // con lo sguardo sul foglio le palpebre sembrano chiuse
        recent = Array((recent + [gaze.point(l)]).suffix(5))
        func median(_ v: [Double]) -> Double { v.sorted()[v.count / 2] }
        let p = SIMD2(median(recent.map(\.x)), median(recent.map(\.y)))      // l'occhio salta di continuo, la mediana no
        point = p
        // La misura sbaglia di qualche centimetro: fuori dallo schermo vuol dire fuori con un margine.
        if areas.contains(where: { p.x > $0.minX - 0.45 * scale && p.x < $0.maxX + 0.45 * scale && p.y > $0.minY - 0.8 * scale && p.y < $0.maxY + 0.6 * scale }) { return nil }
        let low = p.y > (areas.map(\.maxY).max() ?? 1)
        if paper, low, abs(p.x) < 2.6 { return nil }
        return low && abs(p.x) < 2.2 ? .giu : .occhi
    }
}

struct Meter {
    enum State: String { case focused = "c", away = "d", paused = "p" }
    static let back = 0.6, forgive = 0.4, blink = 0.5       // occhi chiusi o viso perso: mai prima di `blink`, sennò conterebbero i battiti di ciglia
    var leave = 2.0                                         // secondi: un'occhiata più breve non è una distrazione

    var state = State.focused
    var focused = 0.0, away = 0.0, paused = 0.0, longest = 0.0
    var count = 0
    var reasons: [String: Double] = [:]
    var segments: [(Double, State)] = [(0, .focused)]       // secondi dall'inizio, nuovo stato
    var awayFor = 0.0                                       // da quanto dura la distrazione in corso
    private var run = 0.0, doubt = 0.0, agree = 0.0
    private var why: [String: Double] = [:]

    mutating func tick(_ dt: Double, at t: Double, _ reason: Reason?) {
        let against = (reason == nil) != (state == .focused)
        if let r = reason { why[r.rawValue, default: 0] += dt }
        if against {
            doubt += dt
            agree = 0
            let need = state != .focused ? Meter.back : reason == .chiusi || reason == .assente ? max(leave, Meter.blink) : leave
            if doubt >= need - 0.02 { flip(at: t) }         // le misure non arrivano a intervalli esatti
        } else {
            agree += dt
            add(dt)
            if doubt > 0, agree >= Meter.forgive { add(doubt); doubt = 0 }
            if doubt == 0, state == .focused { why = [:] }
        }
    }

    private mutating func add(_ s: Double) {
        if state == .focused { focused += s; run += s; longest = max(longest, run) } else {
            away += s
            awayFor += s
            settleWhy()
        }
    }

    private mutating func settleWhy() {
        for (k, v) in why { reasons[k, default: 0] += v }
        why = [:]
    }

    private mutating func flip(at t: Double) {
        let s = doubt
        doubt = 0
        agree = 0
        if state == .focused {
            state = .away
            count += 1
            awayFor = 0
            run = 0
        } else {
            state = .focused
            why = [:]
            run = 0
        }
        segments.append((max(0, t - s), state))
        add(s)
    }

    mutating func pause(at t: Double) {
        add(doubt)
        doubt = 0
        agree = 0
        run = 0
        why = [:]
        state = .paused
        segments.append((t, .paused))
    }

    mutating func resume(at t: Double) {
        state = .focused
        awayFor = 0
        segments.append((t, .focused))
    }
}

// MARK: avviso

final class ClickView: NSView {
    var clicked: (() -> Void)?
    override func mouseDown(with event: NSEvent) { clicked?() }
    override func hitTest(_ point: NSPoint) -> NSView? { frame.contains(point) ? self : nil }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// Quello che parte insieme quando ti distrai: un'immagine, un video, e quanti suoni si vuole.
struct Alert {
    var meme: String?           // percorso; vuoto = il cartello «Torna sulla sbobina!»
    var video: String?
    var sounds: [String] = []

    /// Le opzioni della pagina: «avvisi» è un elenco di {tipo, file}; senza, valgono quelle di una pagina più vecchia, con un avviso solo.
    /// `last` è il video interrotto l'ultima volta: se si riprende da dove si era e c'è ancora, tocca a lui.
    init(_ options: [String: Any], last: String? = nil) {
        let list = options["avvisi"] as? [[String: Any]] ?? [["tipo": options["avviso"] as? String ?? "meme", "file": options["file"] as? [String] ?? []]]
        for a in list {
            let files = a["file"] as? [String] ?? []
            switch a["tipo"] as? String {
            case "meme": meme = files.randomElement() ?? ""
            case "video": video = last.flatMap { files.contains($0) ? $0 : nil } ?? files.randomElement()
            case "suoneria": sounds = files.isEmpty ? [""] : files
            default: break
            }
        }
        if list.contains(where: { $0["tipo"] as? String == "video" }), video == nil, meme == nil { meme = "" }     // nessun video ancora aggiunto
    }

    var isEmpty: Bool { meme == nil && video == nil && sounds.isEmpty }
}

final class Alarm {
    private var panels: [NSPanel] = []
    private var player: AVPlayer?
    private var sounds: [AVAudioPlayer] = []
    private var watch: NSObjectProtocol?
    private var since = 0.0
    private var limit: Timer?
    private var whole = false               // il video va visto per intero
    private(set) var on = false
    private(set) var problem = ""
    private var video = ""                  // il video che si sta vedendo

    /// Dove si è interrotto ogni file (percorso → secondi), e l'ultimo video. Resta su disco: vale anche dopo aver chiuso l'app.
    struct Stops: Codable {
        var at: [String: Double] = [:]
        var video: String?
    }
    private(set) var stops = Stops()
    private let file: URL

    init(_ folder: URL) {
        file = folder.appendingPathComponent("riprese.json")
        if let d = try? Data(contentsOf: file), let s = try? JSONDecoder().decode(Stops.self, from: d) { stops = s }
    }

    func show(_ a: Alert, volume: Float, whole: Bool, resume: Bool = false, limit seconds: Double = 90) {
        hide()
        guard !a.isEmpty else { return }
        problem = ""
        on = true
        since = ProcessInfo.processInfo.systemUptime
        self.whole = whole && a.video != nil
        let both = a.meme != nil && a.video != nil          // meme a sinistra, video a destra
        if let path = a.meme { showImage(path, side: both ? -1 : 0) }
        if let path = a.video { showVideo(path, volume: volume, resume: resume, side: both ? 1 : 0) }
        for path in a.sounds {
            if let s = try? AVAudioPlayer(contentsOf: URL(fileURLWithPath: path)) { sounds.append(s) } else { problem = "Uno dei suoni scelti non si può suonare." }
        }
        if sounds.isEmpty, !a.sounds.isEmpty {
            problem = "I suoni scelti non si possono suonare: ne uso uno del Mac."
            if let s = try? AVAudioPlayer(contentsOf: URL(fileURLWithPath: "/System/Library/Sounds/Glass.aiff")) { sounds = [s] }
        }
        // Partono nello stesso istante; più sono, più ognuno si abbassa, così la somma non gracchia.
        let start = (sounds.first?.deviceCurrentTime ?? 0) + 0.15
        for s in sounds {
            s.volume = volume / Float(sounds.count).squareRoot()
            s.numberOfLoops = -1
            s.prepareToPlay()
            if resume, let at = stops.at[s.url?.path ?? ""], at < s.duration { s.currentTime = at }
            s.play(atTime: start)
        }
        limit = Timer.scheduledTimer(withTimeInterval: self.whole ? 600 : seconds, repeats: false) { [weak self] _ in self?.hide() }
    }

    private func showVideo(_ path: String, volume: Float, resume: Bool, side: CGFloat) {
        let url = URL(fileURLWithPath: path), item = AVPlayerItem(url: url)
        let p = AVPlayer(playerItem: item)
        p.volume = volume
        let view = AVPlayerView()
        view.player = p
        view.controlsStyle = .none
        view.videoGravity = .resizeAspect
        open(view, ratio: ratio(url), side: side)
        watch = NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: item, queue: .main) { [weak self] _ in
            guard let self = self else { return }
            if self.whole {                             // visto tutto: la prossima volta si ricomincia
                self.whole = false
                self.hide()
                self.stops.at[path] = nil
                self.stops.video = nil
                self.keep()
            } else { p.seek(to: .zero); p.play() }
        }
        player = p
        video = path
        if resume, let at = stops.at[path] {
            p.seek(to: CMTime(seconds: at, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
                DispatchQueue.main.async { if self?.player === p { p.play() } }       // se intanto non è già stato chiuso
            }
        } else { p.play() }
    }

    private func showImage(_ path: String, side: CGFloat) {
        if !path.isEmpty, let image = NSImage(contentsOfFile: path), image.size.height > 0 {
            let view = NSImageView(image: image)
            view.imageScaling = .scaleProportionallyUpOrDown
            view.animates = true
            open(view, ratio: image.size.width / image.size.height, side: side)
        } else {                        // nessun file: un cartello
            let text = NSTextField(labelWithString: "👀\nTorna sulla sbobina!")
            text.font = .systemFont(ofSize: side == 0 ? 44 : 32, weight: .bold)
            text.alignment = .center
            text.maximumNumberOfLines = 2
            text.textColor = .white
            open(text, ratio: 1.9, center: true, side: side)
        }
    }

    /// Chi studia è tornato a guardare: i suoni via subito, meme e video restano almeno il tempo di vederli.
    func back() {
        guard on else { return }
        stopSounds()
        if !whole, panels.isEmpty || ProcessInfo.processInfo.systemUptime - since > 2.5 { hide() }
    }

    private func stopSounds() {
        for s in sounds {
            if let path = s.url?.path { stops.at[path] = s.currentTime }
            s.stop()
        }
        if !sounds.isEmpty { keep() }
        sounds = []
    }

    private func keep() { try? JSONEncoder().encode(stops).write(to: file, options: .atomic) }

    func hide() {
        limit?.invalidate()
        limit = nil
        if let w = watch { NotificationCenter.default.removeObserver(w) }
        watch = nil
        if let p = player {
            p.pause()
            let at = p.currentTime().seconds
            if at.isFinite {
                stops.at[video] = at
                stops.video = video
                keep()
            }
        }
        player = nil
        stopSounds()
        panels.forEach { $0.orderOut(nil) }
        panels = []
        whole = false
        on = false
    }

    private func ratio(_ url: URL) -> CGFloat {
        guard let track = AVURLAsset(url: url).tracks(withMediaType: .video).first else { return 16 / 9 }
        let s = track.naturalSize.applying(track.preferredTransform)
        return s.height == 0 ? 16 / 9 : abs(s.width / s.height)
    }

    private func open(_ view: NSView, ratio: CGFloat, center: Bool = false, side: CGFloat = 0) {
        let screen = (NSScreen.main ?? NSScreen.screens[0]).visibleFrame
        var w = screen.width * (side == 0 ? 0.6 : 0.45), h = w / max(ratio, 0.2)
        if h > screen.height * 0.75 { h = screen.height * 0.75; w = h * ratio }
        let rect = NSRect(x: screen.midX + side * screen.width * 0.24 - w / 2, y: screen.midY - h / 2, width: w, height: h)
        // Non prende la tastiera e sta sopra tutto, anche a un'app a schermo intero.
        let p = NSPanel(contentRect: rect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.level = .statusBar
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        let box = ClickView(frame: NSRect(origin: .zero, size: rect.size))
        box.wantsLayer = true
        box.layer?.cornerRadius = 22
        box.layer?.masksToBounds = true
        box.layer?.backgroundColor = NSColor(calibratedRed: 0.06, green: 0.4, blue: 0.47, alpha: 1).cgColor
        box.clicked = { [weak self] in self?.whole = false; self?.hide() }
        view.translatesAutoresizingMaskIntoConstraints = false
        box.addSubview(view)
        let hint = NSTextField(labelWithString: "  Clicca per chiudere  ")
        hint.font = .systemFont(ofSize: 12, weight: .medium)
        hint.textColor = .white
        hint.wantsLayer = true
        hint.layer?.backgroundColor = NSColor.black.withAlphaComponent(0.45).cgColor
        hint.layer?.cornerRadius = 8
        hint.translatesAutoresizingMaskIntoConstraints = false
        box.addSubview(hint)
        var rules = [hint.centerXAnchor.constraint(equalTo: box.centerXAnchor), hint.bottomAnchor.constraint(equalTo: box.bottomAnchor, constant: -12)]
        if center {
            rules += [view.centerXAnchor.constraint(equalTo: box.centerXAnchor), view.centerYAnchor.constraint(equalTo: box.centerYAnchor)]
        } else {
            view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            view.setContentCompressionResistancePriority(.defaultLow, for: .vertical)
            rules += [view.leadingAnchor.constraint(equalTo: box.leadingAnchor), view.trailingAnchor.constraint(equalTo: box.trailingAnchor),
                      view.topAnchor.constraint(equalTo: box.topAnchor), view.bottomAnchor.constraint(equalTo: box.bottomAnchor)]
        }
        p.contentView = box
        NSLayoutConstraint.activate(rules)
        p.setFrame(rect, display: true)
        p.orderFrontRegardless()
        panels.append(p)
    }
}

// MARK: la sessione

final class Focus: NSObject {
    enum Phase: String { case idle = "fermo", pointer = "mirino", permission = "permesso", calibrate = "calibra", active = "attivo", paused = "pausa", gone = "lontano", failed = "errore" }

    let folder: URL
    var recording: () -> Bool = { false }           // registri una ripetizione: guardare altrove mentre si pensa è normale
    var openWindow: () -> Void = {}
    private let eyes = Eyes()
    private lazy var alarm = Alarm(folder)
    private var phase = Phase.idle
    private var message = ""
    private var judge = Judge()
    private var meter = Meter()
    private var options: [String: Any] = [:]
    private var exam: Any = NSNull()
    private enum Goal { case session, calibrate, precise, pointer }
    private struct Step { var x: Double, y: Double, seconds: Double, text: String, small: String, rest = false }
    private var goal = Goal.session
    private let dots = Dots()
    private var screen = NSScreen.screens[0]
    private var steps: [Step] = [], step = 0, stepSince = 0.0
    private var quick = false                       // solo il puntino al centro
    private var samples: [Gaze.Sample] = []
    private var lastLook: Look?
    private var clicks: [Any] = []
    private var uid = ""
    private var began = Date()
    private var startUp = 0.0, last = 0.0, lastFace = 0.0, phaseSince = 0.0, savedAt = 0.0, faceFor = 0.0
    private var alarmed = false                     // per questa distrazione l'avviso è già partito
    private var lastReason: Reason?
    private var command = ""
    private var timer: Timer?
    private var status: NSStatusItem?
    private var activity: NSObjectProtocol?
    private var beat = 0

    static let absent = 300.0                       // dopo 5 minuti senza nessuno davanti la sessione va in pausa da sola

    init(folder: URL) {
        self.folder = folder
        super.init()
        try? FileManager.default.createDirectory(at: folder.appendingPathComponent("sessioni"), withIntermediateDirectories: true)
        command = readCommand()?["id"] as? String ?? ""        // un comando di ieri non fa partire niente
        eyes.seen = { [weak self] in self?.see($0) }
        writeState()
        timer = Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { [weak self] _ in self?.pulse() }
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(sleep), name: NSWorkspace.willSleepNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(sleep), name: NSWorkspace.screensDidSleepNotification, object: nil)
    }

    private var up: Double { ProcessInfo.processInfo.systemUptime }
    private var offset: Double { Date().timeIntervalSince(began) }
    private var running: Bool { [.calibrate, .pointer, .active, .paused, .gone].contains(phase) }

    // comandi della pagina
    private func readCommand() -> [String: Any]? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("comando.json")) else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    private func pulse() {
        if let c = readCommand(), let id = c["id"] as? String, id != command {
            command = id
            if let o = c["opzioni"] as? [String: Any] { options = o; tune() }
            switch c["azione"] as? String {
            case "avvia": exam = c["esame"] ?? NSNull(); begin(.session)
            case "calibra": begin(.calibrate)
            case "calibra_lunga": begin(.precise)
            case "mirino": begin(.pointer)
            case "pausa": pause()
            case "riprendi": resume()
            case "fine": finish()
            case "prova": if phase != .calibrate { ring(limit: 8) }
            case "ferma_prova": alarm.hide()
            default: break
            }
            writeState()
        }
        let now = up
        if phase == .calibrate || phase == .active || phase == .gone, now - max(last, phaseSince) > 6 {
            message = "Non arrivano immagini dalla webcam: forse la sta usando un'altra app. Il tempo è fermo."
            alarm.hide()
        }
        if phase == .pointer, now - phaseSince > 30 { finish() }
        if phase == .calibrate, stepSince == 0, now - phaseSince > 25 { fail("Non vedo il tuo viso. Controlla la luce e che la webcam ti inquadri, poi riprova.") }
        beat += 1
        if beat % 2 == 0, phase != .idle, phase != .failed { writeState(); updateStatus() }
        if phase == .active, beat % 10 == 0 { judge.areas = screenAreas(screen) }
        if running, uid != "", now - savedAt > 5 { save(done: false) }
    }

    private func tune() {
        judge.paper = options["carta"] as? Bool ?? false
        judge.scale = ["bassa": 1.35, "alta": 0.75][options["sensibilita"] as? String ?? ""] ?? 1
    }

    private func begin(_ what: Goal) {
        guard !running, phase != .permission else { return }
        goal = what
        alarm.hide()
        message = ""
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: calibrate()
        case .notDetermined:
            phase = .permission
            AVCaptureDevice.requestAccess(for: .video) { ok in
                DispatchQueue.main.async { if self.phase == .permission { ok ? self.calibrate() : self.denied() } }
            }
        default: denied()
        }
    }

    private func denied() {
        fail("Tutor AI non può usare la webcam. Apri Impostazioni di Sistema, Privacy e sicurezza, Fotocamera, attiva Tutor AI e riapri l'app.")
    }

    private func fail(_ text: String) {
        eyes.stop()
        dots.close()
        phase = .failed
        message = text
        stopExtras()
        writeState()
    }

    private func calibrate() {
        samples = []
        uid = ""
        last = 0
        eyes.pace = 0.06
        do { try eyes.start() } catch { fail(error.localizedDescription); return }
        phase = .calibrate
        phaseSince = up
        screen = NSScreen.main ?? NSScreen.screens[0]
        activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "Sessione di concentrazione")
        let size = screenSize(screen)
        quick = false
        if goal != .calibrate, goal != .precise, let old = savedGaze(), abs(old.screen[0] - size[0]) < 5, abs(old.screen[1] - size[1]) < 5 {
            judge.gaze = old
            quick = true
        }
        let follow = "Segui il puntino solo con gli occhi"
        let cancel = "Esc per annullare"
        steps = quick ? [Step(x: 0, y: 0, seconds: 2.4, text: "Guarda il puntino", small: cancel)] :
            [Step(x: 0, y: 0, seconds: 2.6, text: "Guarda il puntino e tieni ferma la testa", small: cancel)]
            + [(-0.9, -0.88), (0, -0.88), (0.9, -0.88), (0.9, 0.88), (0, 0.88), (-0.9, 0.88)].map { Step(x: $0.0, y: $0.1, seconds: 1.9, text: follow, small: cancel) }
            + [Step(x: 0, y: 0, seconds: 5, text: "Continua a guardare il puntino e gira piano la testa a destra e a sinistra", small: cancel),
               Step(x: 0, y: 0, seconds: 5, text: "Sempre con gli occhi sul puntino, muovi piano la testa su e giù", small: cancel),
               Step(x: 0, y: 0, seconds: 7, text: "Sempre con gli occhi sul puntino, allontanati piano dallo schermo e poi avvicinati", small: cancel)]
        if goal == .precise { steps = Focus.longSteps() }
        step = 0
        stepSince = 0
        dots.open(on: screen, clear: false) { [weak self] in self?.finish() }
        showStep()
        buildStatus()
        writeState()
    }

    /// Calibrazione lunga: gli stessi puntini da cinque posti diversi, con la testa ferma e in movimento. Circa 2 minuti.
    private static func longSteps() -> [Step] {
        let places = ["Siediti come quando studi", "Allontanati di una spanna dallo schermo", "Ora avvicinati, più del solito",
                      "Torna alla distanza normale e spostati un po' a sinistra", "Ora spostati un po' a destra"]
        let wide: [(Double, Double)] = [(0, 0), (-0.9, -0.88), (0, -0.88), (0.9, -0.88), (0.9, 0), (0.9, 0.88), (0, 0.88), (-0.9, 0.88), (-0.9, 0)]
        let few: [(Double, Double)] = [(0, 0), (-0.8, -0.8), (0.8, -0.8), (0.8, 0.8), (-0.8, 0.8)]
        var out: [Step] = []
        for (n, place) in places.enumerated() {
            let small = "Parte \(n + 1) di \(places.count) · Esc per annullare"
            out.append(Step(x: 0, y: 0, seconds: 5, text: place, small: small, rest: true))
            for (x, y) in n < 3 ? wide : few { out.append(Step(x: x, y: y, seconds: 1.8, text: "Segui il puntino solo con gli occhi", small: small)) }
            if n < 3 {
                out.append(Step(x: 0, y: 0, seconds: 6, text: "Occhi sul puntino: gira piano la testa a destra e a sinistra", small: small))
                out.append(Step(x: 0, y: 0, seconds: 6, text: "Occhi sul puntino: muovi piano la testa su e giù", small: small))
            }
        }
        out.append(Step(x: 0, y: 0, seconds: 8, text: "Occhi sul puntino: allontanati piano dallo schermo e poi avvicinati", small: "Ultimo passo · Esc per annullare"))
        return out
    }

    private func showStep() {
        let s = steps[step]
        dots.view.dot = NSPoint(x: s.x, y: s.y)
        dots.view.text = s.text
        dots.view.small = s.small
        dots.view.needsDisplay = true
    }

    /// Una misura durante i puntini. Il primo pezzo di ogni passo si butta: l'occhio sta ancora arrivando.
    private func collect(_ look: Look?, _ now: Double) {
        if stepSince == 0 {                         // si parte quando la webcam è accesa e ti vede
            if look == nil || now - phaseSince < 1 { return }
            stepSince = now
        }
        let s = steps[step]
        if let l = look, !s.rest, now - stepSince > (step == 0 && !quick ? 1.2 : 0.8) { samples.append(.init(look: l, target: SIMD2(s.x, s.y))) }
        guard now - stepSince >= s.seconds else { return }
        step += 1
        stepSince = now
        if step < steps.count { showStep(); return }
        dots.close()
        if quick {
            guard samples.count >= 6 else { fail("Non vedo bene i tuoi occhi. Controlla la luce e che la webcam ti inquadri, poi riprova."); return }
            judge.gaze.recenter(samples.map(\.look))
        } else {
            guard let g = Gaze.fit(samples, screen: screenSize(screen), builtIn: CGDisplayIsBuiltin(screenID(screen)) != 0), g.error < 0.5 else {
                fail("La calibrazione non è riuscita: serve più luce sul viso, oppure gli occhi si sono staccati dal puntino. Riprova.")
                return
            }
            judge.gaze = g
            if let data = try? JSONEncoder().encode(g) { try? data.write(to: folder.appendingPathComponent("calibrazione.json"), options: .atomic) }
        }
        judge.areas = screenAreas(screen)
        tune()
        watchClicks()
        switch goal {
        case .calibrate, .precise, .pointer:        // dopo la calibrazione si vede subito se funziona
            phase = .pointer
            phaseSince = now
            dots.open(on: screen, clear: true) { [weak self] in self?.finish() }
            dots.view.text = "Il puntino segue i tuoi occhi: si ferma da solo dopo 30 secondi"
            if !quick { dots.view.text = "Calibrazione fatta. " + dots.view.text }
        case .session: startSession(now)
        }
        writeState()
    }

    private func savedGaze() -> Gaze? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("calibrazione.json")) else { return nil }
        guard let g = try? JSONDecoder().decode(Gaze.self, from: data), g.x.count == 5, g.y.count == 5, g.screen.count == 2 else { return nil }
        return g
    }

    private func startSession(_ now: Double) {
        eyes.pace = 0.19
        meter = Meter()
        began = Date()
        startUp = now
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyyMMdd-HHmmss"
        uid = f.string(from: began)
        savedAt = now
        alarmed = false
        phase = .active
    }

    /// Un clic, qui o in un'altra app (dei clic si legge solo la posizione): corregge la mira.
    private func watchClicks() {
        guard clicks.isEmpty else { return }
        let act: () -> Void = { [weak self] in
            guard let self = self, self.phase == .active || self.phase == .pointer, let l = self.lastLook, let p = self.judge.point, !self.recording() else { return }
            let m = NSEvent.mouseLocation, f = self.screen.frame
            self.judge.gaze.clicked(SIMD2((m.x - f.midX) / (f.width / 2), (f.midY - m.y) / (f.height / 2)), seen: p, l)
        }
        if let a = NSEvent.addGlobalMonitorForEvents(matching: .leftMouseDown, handler: { _ in act() }) { clicks.append(a) }
        if let b = NSEvent.addLocalMonitorForEvents(matching: .leftMouseDown, handler: { act(); return $0 }) { clicks.append(b) }
    }

    private func see(_ look: Look?) {
        lastLook = look
        let now = up, dt = last == 0 || now - last > 2 ? 0 : now - last
        last = now
        if message.hasPrefix("Non arrivano") { message = "" }
        faceFor = look == nil ? 0 : faceFor + dt
        if look != nil { lastFace = now }
        switch phase {
        case .calibrate:
            collect(look, now)
        case .pointer:
            let why = judge.reason(look)
            if let p = judge.point, look != nil {
                dots.view.dot = NSPoint(x: min(max(p.x, -0.98), 0.98), y: min(max(p.y, -0.97), 0.97))
            } else { dots.view.dot = nil }
            dots.view.radius = 20
            dots.view.color = why == nil ? NSColor(calibratedRed: 0, green: 0.62, blue: 0.75, alpha: 1) : NSColor(calibratedRed: 0.9, green: 0.45, blue: 0.1, alpha: 1)
            dots.view.needsDisplay = true
        case .active:
            let mic = recording()
            let why = mic ? nil : judge.reason(look)
            lastReason = why
            let wait = max(0.1, options["attesa"] as? Double ?? 8)
            meter.leave = min(2, wait)                  // chi vuole l'avviso subito conta anche le occhiate più brevi
            eyes.pace = wait < 2 ? 0.09 : 0.19          // e servono misure più fitte: la mediana arriva con due o tre misure di ritardo
            meter.tick(dt, at: offset, why)
            if meter.state == .focused {
                alarmed = false
                if why == nil { alarm.back() }
            } else if why != nil, !alarmed, meter.awayFor >= wait - 0.02 {
                alarmed = true
                ring(limit: 90)
            }
            if look == nil, !mic, now - max(lastFace, startUp) > Focus.absent {
                alarm.hide()
                meter.pause(at: offset)
                phase = .gone
            }
        case .gone:
            if faceFor > 1 { meter.resume(at: offset); alarmed = false; phase = .active }
        default: break
        }
    }

    private func ring(limit: Double) {
        let resume = options["riprendi"] as? Bool ?? false
        alarm.show(Alert(options, last: resume ? alarm.stops.video : nil), volume: Float(options["volume"] as? Double ?? 0.7),
                   whole: options["intero"] as? Bool ?? false, resume: resume, limit: limit)
        if !alarm.problem.isEmpty { message = alarm.problem }
    }

    @objc private func sleep() { if phase == .active || phase == .gone { pause() } else if phase == .calibrate || phase == .pointer { finish() } }

    @objc func pause() {
        guard phase == .active || phase == .gone else { return }
        alarm.hide()
        eyes.stop()
        if phase == .active { meter.pause(at: offset) }
        phase = .paused
        save(done: false)
        writeState()
        updateStatus()
    }

    @objc func resume() {
        guard phase == .paused else { return }
        do { try eyes.start() } catch { message = error.localizedDescription; return }
        alarm.hide()
        meter.resume(at: offset)
        last = 0
        phaseSince = up
        startUp = up
        alarmed = false
        phase = .active
        writeState()
        updateStatus()
    }

    @objc func finish() {
        guard running || phase == .permission else { alarm.hide(); return }
        alarm.hide()
        dots.close()
        eyes.stop()
        if phase == .active { meter.pause(at: offset) }
        if uid != "" { save(done: true) }
        uid = ""
        phase = .idle
        message = ""
        stopExtras()
        writeState()
    }

    private func stopExtras() {
        clicks.forEach { NSEvent.removeMonitor($0) }
        clicks = []
        if let a = activity { ProcessInfo.processInfo.endActivity(a) }
        activity = nil
        if let s = status { NSStatusBar.system.removeStatusItem(s) }
        status = nil
    }

    // file per la pagina
    private func write(_ value: [String: Any], _ name: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: value) else { return }
        try? data.write(to: folder.appendingPathComponent(name), options: .atomic)
    }

    private func pausedTime() -> Double { uid == "" ? 0 : max(0, offset - meter.focused - meter.away) }

    private func writeState() {
        write(["fase": phase.rawValue, "concentrato": meter.state == .focused, "motivo": lastReason?.rawValue ?? "", "messaggio": message,
               "tempo_concentrato": meter.focused, "tempo_distratto": meter.away, "distrazioni": meter.count,
               "registra": recording(), "calibrato": savedGaze() != nil, "errore_mm": (savedGaze().map { $0.error * $0.screen[0] / 2 } ?? 0), "comando": command, "aggiornato": Date().timeIntervalSince1970], "stato.json")
    }

    private func save(done: Bool) {
        savedAt = up
        let f = ISO8601DateFormatter()
        f.timeZone = .current
        f.formatOptions = [.withFullDate, .withTime, .withColonSeparatorInTime]     // ora locale, come nel resto dell'archivio
        write(["id": uid, "esame": exam, "inizio": f.string(from: began), "fine": f.string(from: Date()), "concentrato": meter.focused,
               "distratto": meter.away, "pausa": pausedTime(), "distrazioni": meter.count, "piu_lungo": meter.longest, "motivi": meter.reasons,
               "tratti": meter.segments.map { [$0.0, $0.1.rawValue] as [Any] }, "durata": offset, "finita": done], "sessioni/\(uid).json")
    }

    // icona nella barra dei menu: si vede anche mentre studi in un'altra app
    private func buildStatus() {
        guard status == nil else { return }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.imagePosition = .imageLeading
        status = item
        updateStatus()
    }

    private func updateStatus() {
        guard let item = status else { return }
        let away = phase == .active && meter.state == .away
        let icon = phase == .paused || phase == .gone ? "pause.circle" : away ? "eye.slash" : "eye"
        item.button?.image = NSImage(systemSymbolName: icon, accessibilityDescription: "Concentrazione")
        let s = Int(meter.focused)
        item.button?.title = phase == .calibrate || phase == .pointer ? " …" : s >= 3600 ? String(format: " %d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: " %d:%02d", s / 60, s % 60)
        let tag = phase == .paused ? 1 : 0
        if item.menu == nil || item.menu?.items.first?.tag != tag {
            let menu = NSMenu()
            func add(_ title: String, _ action: Selector) { let i = menu.addItem(withTitle: title, action: action, keyEquivalent: ""); i.target = self }
            phase == .paused ? add("Riprendi", #selector(resume)) : add("Pausa", #selector(pause))
            menu.items.first?.tag = tag
            add("Termina la sessione", #selector(finish))
            menu.addItem(.separator())
            add("Apri Tutor AI", #selector(show))
            item.menu = menu
        }
    }

    @objc private func show() { openWindow() }
}

// MARK: prove senza webcam: Tutor AI --prova-concentrazione [foto…]

func focusSelfTest(_ photos: [String]) {
    var bad = 0
    func check(_ ok: Bool, _ name: String) { print((ok ? "ok  " : "NO  ") + name); if !ok { bad += 1 } }
    func near(_ a: Double, _ b: Double) -> Bool { abs(a - b) < 0.45 }
    func play(_ m: inout Meter, _ t: inout Double, _ seconds: Double, _ r: Reason?) {
        for _ in 0..<Int((seconds / 0.2).rounded()) { t += 0.2; m.tick(0.2, at: t, r) }
    }
    var m = Meter(), t = 0.0
    play(&m, &t, 20, nil); play(&m, &t, 1.4, .occhi); play(&m, &t, 10, nil)
    check(m.count == 0 && near(m.focused, 31.4) && m.away == 0, "un'occhiata breve non conta")
    play(&m, &t, 12, .giu)
    check(m.count == 1 && m.state == .away && near(m.away, 12) && near(m.awayFor, 12), "distrazione contata dall'inizio")
    play(&m, &t, 5, nil)
    check(m.state == .focused && near(m.focused, 36.4) && near(m.away, 12), "ritorno")
    check(near(m.reasons["giu"] ?? 0, 12) && (m.reasons["occhi"] ?? 0) == 0, "motivi")
    check(near(m.longest, 31.4), "tratto più lungo")
    m.pause(at: t); t += 60; m.resume(at: t); play(&m, &t, 5, nil)
    check(near(m.focused, 41.4) && near(m.away, 12) && m.segments.map { $0.1.rawValue }.joined() == "cdcpc", "pausa")
    var n = Meter(); t = 0
    for i in 0..<100 { t += 0.2; n.tick(0.2, at: t, i % 10 == 0 ? nil : .testa) }
    check(n.state == .away && n.count == 1, "un fotogramma sbagliato non azzera la distrazione")
    // Un viso simulato con la geometria vera: posto in mm rispetto al centro dello schermo (destra, basso, distanza), testa girata a piacere.
    let half = SIMD2(145.0, 90.0), camera = SIMD2(0.0, -98.0)
    var turnNow = 0
    func face(_ x: Double, _ y: Double, _ turn: Double = 0.02, _ nod: Double = 0.1, at: SIMD3<Double> = SIMD3(10, -40, 550)) -> Look {
        let me = SIMD2(at.x, at.y), t = (SIMD2(x, y) * half - me) / at.z, c = (camera - me) / at.z
        let g = SIMD2(atan(c.x) - atan(t.x), atan(t.y) - atan(c.y))         // rispetto alla webcam, come nell'immagine
        turnNow += 1
        let shake = Double(turnNow % 5 - 2) * 0.002                         // la misura non è mai ferma
        var l = Look()
        l.head = SIMD2(turn, nod)
        l.eye = SIMD2((g.x - 0.7 * turn) / 2.4 + 0.02 + shake, (g.y - 0.6 * nod) / 4.5 - 0.05 - shake)
        l.size = 0.15 * 550 / (at.z * at.z + ((camera - me) * (camera - me)).sum()).squareRoot()
        l.place = SIMD2(-at.x, at.y) / 95
        l.open = 0.36
        return l
    }
    var samples: [Gaze.Sample] = []
    let zero = SIMD2(0.0, 0.0)
    for (x, y) in [(0.0, 0.0), (-0.9, -0.88), (0, -0.88), (0.9, -0.88), (0.9, 0.88), (0, 0.88), (-0.9, 0.88)] {
        for _ in 0..<15 { samples.append(.init(look: face(x, y), target: SIMD2(x, y))) }
    }
    for i in 0..<60 {
        let a = sin(Double(i) / 8)
        samples.append(.init(look: face(0, 0, a * 0.3), target: zero))
        samples.append(.init(look: face(0, 0, 0, 0.1 + a * 0.15), target: zero))
        samples.append(.init(look: face(0, 0, at: SIMD3(10, -40, 550 + a * 90)), target: zero))
    }
    samples.append(.init(look: Look(eye: SIMD2(0.3, 0.3), open: 0.05), target: zero))      // un battito di ciglia
    guard let g = Gaze.fit(samples, screen: [290, 180]) else { print("NO  calibrazione"); exit(1) }
    check(g.error < 0.12, String(format: "calibrazione, errore %.2f", g.error))
    for (name, at) in [("5 cm indietro", SIMD3(10.0, -40.0, 600.0)), ("15 cm indietro", SIMD3(10, -40, 700)), ("10 cm avanti", SIMD3(10, -40, 450)),
                       ("8 cm di lato", SIMD3(90, -40, 550)), ("6 cm più in basso", SIMD3(10, 20, 580))] {
        var worst = 0.0
        for (x, y) in [(0.0, 0.0), (-0.8, -0.7), (0.8, -0.7), (0.8, 0.7), (-0.8, 0.7)] {
            let d = (g.point(face(x, y, at: at)) - SIMD2(x, y)) * half
            worst = max(worst, abs(d.x), abs(d.y))
        }
        check(worst < 20, String(format: "calibrazione valida anche %@: al massimo %.0f mm", name, worst))
    }
    var moved = g
    moved.x[2] += 0.4
    for _ in 0..<25 { let l = face(0.3, 0.2); moved.clicked(SIMD2(0.3, 0.2), seen: moved.point(l), l) }
    check(abs(moved.point(face(0, 0)).x) < 0.12, "i clic correggono la mira")
    func judge(_ l: Look?, paper: Bool = false) -> Reason? {
        var j = Judge()
        j.gaze = g
        j.paper = paper
        var r: Reason?
        for _ in 0..<5 { r = j.reason(l) }
        return r
    }
    check(judge(face(0.3, 0.2, 0.3)) == nil && judge(face(-0.5, 0, -0.3, 0.2)) == nil, "testa girata ma occhi sullo schermo: concentrato")
    check(judge(face(2.5, 0)) == .occhi && judge(face(-2.5, 0)) == .occhi, "testa ferma ma occhi di lato: non concentrato")
    check(judge(face(0, 3)) == .giu && judge(nil) == .assente, "occhi in basso, nessuno davanti")
    var shut = face(0, 0)
    shut.open = 0.08
    check(judge(shut) == .chiusi, "occhi chiusi")
    check(judge(face(0, 3), paper: true) == nil && judge(face(3.5, 0), paper: true) == .occhi, "studio su carta")
    let mix = Alert(["avvisi": [["tipo": "meme", "file": ["a.png"]], ["tipo": "suoneria", "file": ["1.mp3", "2.mp3", "3.mp3"]]]])
    check(mix.meme == "a.png" && mix.video == nil && mix.sounds.count == 3, "meme e più suoni insieme")
    check(Alert(["avvisi": [[String: Any]]()]).isEmpty && Alert(["avviso": "nessuno"]).isEmpty && Alert(["avviso": "suoneria", "file": ["1.mp3"]]).sounds == ["1.mp3"], "nessun avviso, opzioni vecchie")
    let films: [String: Any] = ["avvisi": [["tipo": "video", "file": ["a.mp4", "b.mp4"]]]]
    check((0..<20).allSatisfy { _ in Alert(films, last: "b.mp4").video == "b.mp4" } && Alert(films, last: "tolto.mp4").video != "tolto.mp4", "riprende il video interrotto")
    var quick = Meter()
    quick.leave = 1
    t = 0
    play(&quick, &t, 5, nil); play(&quick, &t, 0.6, .occhi); play(&quick, &t, 5, nil)
    let blink = quick.count
    play(&quick, &t, 1.2, .occhi)
    check(blink == 0 && quick.count == 1 && quick.awayFor >= 0.99, "avviso dopo 1 secondo")
    quick = Meter()
    quick.leave = 0.5
    t = 0
    for i in 0..<200 { t += 0.1; quick.tick(0.1, at: t, i % 20 < 3 ? .chiusi : nil) }       // battiti di ciglia lenti, uno ogni 2 secondi
    let blinks = quick.count
    for _ in 0..<6 { t += 0.1; quick.tick(0.1, at: t, .occhi) }
    check(blinks == 0 && quick.count == 1, "avviso dopo mezzo secondo, ma non per un battito di ciglia")
    quick = Meter()
    quick.leave = 0.1
    t = 0
    for i in 0..<200 { t += 0.1; quick.tick(0.1, at: t, i % 20 < 4 ? .chiusi : nil) }
    let winks = quick.count
    var fast = Judge(), late = 0
    fast.gaze = g
    for _ in 0..<10 { t += 0.1; quick.tick(0.1, at: t, fast.reason(face(0.2, 0))) }
    while quick.state == .focused, late < 20 { late += 1; t += 0.1; quick.tick(0.1, at: t, fast.reason(face(2.5, 0))) }
    check(winks == 0 && late <= 4, "avviso dopo un decimo: parte alla misura \(late) fuori dallo schermo, non per un battito di ciglia")
    if !photos.isEmpty {
        do {
            let model = try IrisModel()
            for path in photos {
                let t0 = Date(), l = photoLook(path, model)
                print("FOTO \((path as NSString).lastPathComponent) " + (l.map { String(format: "occhi %.3f %.3f testa %.3f %.3f palpebre %.3f viso %.4f (%.0f ms)", $0.eye.x, $0.eye.y, $0.head.x, $0.head.y,
                                                                                       $0.open, $0.size, Date().timeIntervalSince(t0) * 1000) } ?? "nessun viso"))
            }
        } catch { print("NO  modello: \(error)"); bad += 1 }
    }
    print(bad == 0 ? "CONCENTRAZIONE OK" : "CONCENTRAZIONE: \(bad) prove non riuscite")
    exit(bad == 0 ? 0 : 1)
}

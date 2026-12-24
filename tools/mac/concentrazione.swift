// Concentrazione: la webcam guarda dove guardi, misura il tempo e ti richiama con un meme, un video o una suoneria.
// I fotogrammi vengono analizzati qui con Vision (Apple) e buttati subito: niente viene salvato o mandato in rete.
// La pagina «Concentrazione» parla con questa parte con tre file, vedi tutor/concentrazione.py:
//   comando.json (dalla pagina), stato.json (verso la pagina), sessioni/*.json (i risultati).
import AppKit
import AVFoundation
import AVKit
import Vision

// MARK: che cosa si vede in un fotogramma

struct Look {
    var yaw = 0.0, pitch = 0.0      // gradi; pitch positivo = testa verso il basso
    var gaze = 0.5                  // pupilla nell'occhio, da 0 a 1 in orizzontale
    var open = 0.3                  // altezza dell'occhio rispetto alla larghezza
}

enum Reason: String { case assente, testa, giu, occhi, chiusi }

func readLook(_ handler: VNImageRequestHandler, size: CGSize) -> Look? {
    let find = VNDetectFaceRectanglesRequest()
    find.revision = VNDetectFaceRectanglesRequestRevision3          // l'unica che dà anche il pitch
    guard (try? handler.perform([find])) != nil,
          let face = find.results?.max(by: { $0.boundingBox.width < $1.boundingBox.width }), face.boundingBox.width > 0.06 else { return nil }
    var look = Look()
    look.yaw = (face.yaw?.doubleValue ?? 0) * 180 / .pi
    look.pitch = (face.pitch?.doubleValue ?? 0) * 180 / .pi
    let marks = VNDetectFaceLandmarksRequest()
    marks.inputFaceObservations = [face]
    guard (try? handler.perform([marks])) != nil, let m = marks.results?.first?.landmarks else { return look }
    var gazes: [Double] = [], opens: [Double] = []
    for (eye, pupil) in [(m.leftEye, m.leftPupil), (m.rightEye, m.rightPupil)] {
        guard let points = eye?.pointsInImage(imageSize: size), let p = pupil?.pointsInImage(imageSize: size).first,
              let x0 = points.map(\.x).min(), let x1 = points.map(\.x).max(), x1 - x0 > 2,
              let y0 = points.map(\.y).min(), let y1 = points.map(\.y).max() else { continue }
        gazes.append(Double((p.x - x0) / (x1 - x0)))
        opens.append(Double((y1 - y0) / (x1 - x0)))
    }
    if !gazes.isEmpty {
        look.gaze = gazes.reduce(0, +) / Double(gazes.count)
        look.open = opens.reduce(0, +) / Double(opens.count)
    }
    return look
}

// MARK: concentrato o no (solo calcoli: si prova con --prova-concentrazione)

struct Judge {
    var base = Look()               // com'eri mentre guardavi lo schermo, all'inizio
    var start = Look()
    var paper = false               // studio su carta: guardare in basso va bene
    var scale = 1.0                 // sensibilità: più piccolo = più severo

    init(_ looks: [Look] = [Look()], paper: Bool = false, sensitivity: String = "media") {
        func median(_ k: KeyPath<Look, Double>) -> Double { looks.map { $0[keyPath: k] }.sorted()[looks.count / 2] }
        base = Look(yaw: median(\.yaw), pitch: median(\.pitch), gaze: median(\.gaze), open: median(\.open))
        start = base
        self.paper = paper
        scale = ["bassa": 1.35, "alta": 0.75][sensitivity] ?? 1
    }

    /// nil = sta studiando
    func reason(_ look: Look?) -> Reason? {
        guard let l = look else { return .assente }
        if abs(l.yaw - base.yaw) > 26 * scale { return .testa }
        let down = l.pitch - base.pitch
        if down < -20 * scale { return .testa }
        if paper { return nil }     // con la testa sul foglio gli occhi sembrano chiusi: non si possono giudicare
        if down > 17 * scale { return .giu }
        if abs(l.gaze - base.gaze) > 0.19 * scale { return .occhi }
        if l.open < base.open * (1 - 0.5 * min(scale, 1.2)) { return .chiusi }
        return nil
    }

    /// Ci si sposta sulla sedia: il riferimento segue piano, ma non si allontana troppo da quello iniziale.
    mutating func follow(_ l: Look, _ dt: Double) {
        let k = min(dt / 120, 0.05)
        func near(_ now: Double, _ new: Double, _ first: Double, _ room: Double) -> Double { min(max(now + k * (new - now), first - room), first + room) }
        base.yaw = near(base.yaw, l.yaw, start.yaw, 10)
        base.pitch = near(base.pitch, l.pitch, start.pitch, 8)
        base.gaze = near(base.gaze, l.gaze, start.gaze, 0.06)
        base.open = near(base.open, l.open, start.open, start.open * 0.25)
    }
}

struct Meter {
    enum State: String { case focused = "c", away = "d", paused = "p" }
    static let leave = 2.0, back = 0.6, forgive = 0.4       // secondi: un'occhiata breve non è una distrazione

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
            if doubt >= (state == .focused ? Meter.leave : Meter.back) { flip(at: t) }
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

// MARK: webcam

final class Eyes: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let queue = DispatchQueue(label: "tutor.sguardo", qos: .userInitiated)
    private var last = 0.0
    var seen: ((Look?) -> Void)?            // chiamata sul filo principale, circa 5 volte al secondo

    func start() throws {
        if session.inputs.isEmpty {
            // Prima la webcam del Mac: quella predefinita può essere un iPhone vicino.
            guard let cam = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .unspecified) ?? AVCaptureDevice.default(for: .video) else {
                throw NSError(domain: "tutor", code: 1, userInfo: [NSLocalizedDescriptionKey: "Non trovo nessuna webcam."])
            }
            let input = try AVCaptureDeviceInput(device: cam)
            let output = AVCaptureVideoDataOutput()
            output.alwaysDiscardsLateVideoFrames = true
            output.setSampleBufferDelegate(self, queue: queue)
            session.beginConfiguration()
            defer { session.commitConfiguration() }
            if session.canSetSessionPreset(.vga640x480) { session.sessionPreset = .vga640x480 }
            guard session.canAddInput(input), session.canAddOutput(output) else {
                throw NSError(domain: "tutor", code: 2, userInfo: [NSLocalizedDescriptionKey: "La webcam non si può usare in questo momento."])
            }
            session.addInput(input)
            session.addOutput(output)
        }
        queue.async { self.session.startRunning() }
    }

    func stop() { queue.async { self.session.stopRunning() } }

    func captureOutput(_ output: AVCaptureOutput, didOutput buffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        let now = ProcessInfo.processInfo.systemUptime
        guard now - last >= 0.19, let image = CMSampleBufferGetImageBuffer(buffer) else { return }
        last = now
        let size = CGSize(width: CVPixelBufferGetWidth(image), height: CVPixelBufferGetHeight(image))
        let look = readLook(VNImageRequestHandler(cvPixelBuffer: image, orientation: .up), size: size)
        DispatchQueue.main.async { self.seen?(look) }
    }
}

// MARK: avviso

final class ClickView: NSView {
    var clicked: (() -> Void)?
    override func mouseDown(with event: NSEvent) { clicked?() }
    override func hitTest(_ point: NSPoint) -> NSView? { frame.contains(point) ? self : nil }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class Alarm {
    private var panel: NSPanel?
    private var player: AVPlayer?
    private var sound: AVAudioPlayer?
    private var watch: NSObjectProtocol?
    private var since = 0.0
    private var limit: Timer?
    private var whole = false               // il video va visto per intero
    private(set) var on = false
    private(set) var problem = ""

    /// kind: meme, video, suoneria, nessuno
    func show(kind: String, file: String, volume: Float, whole: Bool, limit seconds: Double = 90) {
        hide()
        guard kind != "nessuno" else { return }
        problem = ""
        on = true
        since = ProcessInfo.processInfo.systemUptime
        self.whole = whole && kind == "video"
        let url = URL(fileURLWithPath: file)
        let exists = !file.isEmpty && FileManager.default.fileExists(atPath: file)
        if kind == "suoneria" {
            sound = exists ? try? AVAudioPlayer(contentsOf: url) : nil
            if sound == nil { problem = "La suoneria scelta non si può suonare: ne uso una del Mac."
                sound = try? AVAudioPlayer(contentsOf: URL(fileURLWithPath: "/System/Library/Sounds/Glass.aiff")) }
            sound?.volume = volume
            sound?.numberOfLoops = -1
            sound?.play()
        } else if kind == "video", exists {
            let item = AVPlayerItem(url: url)
            let p = AVPlayer(playerItem: item)
            p.volume = volume
            let view = AVPlayerView()
            view.player = p
            view.controlsStyle = .none
            view.videoGravity = .resizeAspect
            open(view, ratio: ratio(url))
            watch = NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: item, queue: .main) { [weak self] _ in
                guard let self = self else { return }
                if self.whole { self.whole = false; self.hide() } else { p.seek(to: .zero); p.play() }
            }
            player = p
            p.play()
        } else {
            let image = exists ? NSImage(contentsOf: url) : nil
            if let image = image, image.size.height > 0 {
                let view = NSImageView(image: image)
                view.imageScaling = .scaleProportionallyUpOrDown
                view.animates = true
                open(view, ratio: image.size.width / image.size.height)
            } else {                        // nessun file: un cartello
                let text = NSTextField(labelWithString: "👀\nTorna sulla sbobina!")
                text.font = .systemFont(ofSize: 44, weight: .bold)
                text.alignment = .center
                text.maximumNumberOfLines = 2
                text.textColor = .white
                open(text, ratio: 1.9, center: true)
            }
        }
        limit = Timer.scheduledTimer(withTimeInterval: self.whole ? 600 : seconds, repeats: false) { [weak self] _ in self?.hide() }
    }

    /// Chi studia è tornato a guardare: suoneria via subito, meme e video restano almeno il tempo di vederli.
    func back() {
        guard on, !whole else { return }
        if sound != nil || ProcessInfo.processInfo.systemUptime - since > 2.5 { hide() }
    }

    func hide() {
        limit?.invalidate()
        limit = nil
        if let w = watch { NotificationCenter.default.removeObserver(w) }
        watch = nil
        player?.pause()
        player = nil
        sound?.stop()
        sound = nil
        panel?.orderOut(nil)
        panel = nil
        whole = false
        on = false
    }

    private func ratio(_ url: URL) -> CGFloat {
        guard let track = AVURLAsset(url: url).tracks(withMediaType: .video).first else { return 16 / 9 }
        let s = track.naturalSize.applying(track.preferredTransform)
        return s.height == 0 ? 16 / 9 : abs(s.width / s.height)
    }

    private func open(_ view: NSView, ratio: CGFloat, center: Bool = false) {
        let screen = (NSScreen.main ?? NSScreen.screens[0]).visibleFrame
        var w = screen.width * 0.6, h = w / max(ratio, 0.2)
        if h > screen.height * 0.75 { h = screen.height * 0.75; w = h * ratio }
        let rect = NSRect(x: screen.midX - w / 2, y: screen.midY - h / 2, width: w, height: h)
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
        panel = p
    }
}

// MARK: la sessione

final class Focus: NSObject {
    enum Phase: String { case idle = "fermo", permission = "permesso", calibrate = "calibra", active = "attivo", paused = "pausa", gone = "lontano", failed = "errore" }

    let folder: URL
    var recording: () -> Bool = { false }           // registri una ripetizione: guardare altrove mentre si pensa è normale
    var openWindow: () -> Void = {}
    private let eyes = Eyes()
    private let alarm = Alarm()
    private var phase = Phase.idle
    private var message = ""
    private var judge = Judge()
    private var meter = Meter()
    private var options: [String: Any] = [:]
    private var exam: Any = NSNull()
    private var looks: [Look] = []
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
    private var running: Bool { [.calibrate, .active, .paused, .gone].contains(phase) }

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
            case "avvia": exam = c["esame"] ?? NSNull(); begin()
            case "pausa": pause()
            case "riprendi": resume()
            case "fine": finish()
            case "prova": if !running || phase == .paused { ring(limit: 8) }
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
        if phase == .calibrate, looks.isEmpty, now - phaseSince > 25 { fail("Non vedo il tuo viso. Controlla la luce e che la webcam ti inquadri, poi riprova.") }
        beat += 1
        if beat % 2 == 0, phase != .idle, phase != .failed { writeState(); updateStatus() }
        if running, uid != "", now - savedAt > 5 { save(done: false) }
    }

    private func tune() {
        judge.paper = options["carta"] as? Bool ?? false
        judge.scale = ["bassa": 1.35, "alta": 0.75][options["sensibilita"] as? String ?? ""] ?? 1
    }

    private func begin() {
        guard !running, phase != .permission else { return }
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
        phase = .failed
        message = text
        stopExtras()
        writeState()
    }

    private func calibrate() {
        looks = []
        uid = ""
        last = 0
        do { try eyes.start() } catch { fail(error.localizedDescription); return }
        phase = .calibrate
        phaseSince = up
        activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "Sessione di concentrazione")
        buildStatus()
        writeState()
    }

    private func see(_ look: Look?) {
        let now = up, dt = last == 0 || now - last > 2 ? 0 : now - last
        last = now
        if message.hasPrefix("Non arrivano") { message = "" }
        faceFor = look == nil ? 0 : faceFor + dt
        if look != nil { lastFace = now }
        switch phase {
        case .calibrate:
            if let l = look, now - phaseSince > 1.5 { looks.append(l) }     // il primo secondo la webcam regola la luce
            guard looks.count >= 15 else { return }
            judge = Judge(looks)
            tune()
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
            writeState()
        case .active:
            let mic = recording()
            let why = mic ? nil : judge.reason(look)
            lastReason = why
            meter.tick(dt, at: offset, why)
            if let l = look, why == nil, !mic { judge.follow(l, dt) }
            if meter.state == .focused {
                alarmed = false
                if why == nil { alarm.back() }
            } else if why != nil, !alarmed, meter.awayFor >= max(3, options["attesa"] as? Double ?? 8) {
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
        let kind = options["avviso"] as? String ?? "meme"
        let files = options["file"] as? [String] ?? []
        alarm.show(kind: kind, file: files.randomElement() ?? "", volume: Float(options["volume"] as? Double ?? 0.7),
                   whole: options["intero"] as? Bool ?? false, limit: limit)
        if !alarm.problem.isEmpty { message = alarm.problem }
    }

    @objc private func sleep() { if phase == .active || phase == .gone { pause() } else if phase == .calibrate { finish() } }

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
               "registra": recording(), "comando": command, "aggiornato": Date().timeIntervalSince1970], "stato.json")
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
        item.button?.title = phase == .calibrate ? " …" : s >= 3600 ? String(format: " %d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: " %d:%02d", s / 60, s % 60)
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
    let j = Judge([Look(yaw: 5, pitch: 4, gaze: 0.5, open: 0.3)])
    check(j.reason(Look(yaw: 8, pitch: 6, gaze: 0.55, open: 0.28)) == nil, "guarda lo schermo")
    check(j.reason(nil) == .assente && j.reason(Look(yaw: 45, pitch: 4)) == .testa && j.reason(Look(yaw: 5, pitch: 30)) == .giu
          && j.reason(Look(yaw: 5, pitch: 4, gaze: 0.8)) == .occhi && j.reason(Look(yaw: 5, pitch: 4, gaze: 0.5, open: 0.08)) == .chiusi, "distrazioni riconosciute")
    var paper = j
    paper.paper = true
    check(paper.reason(Look(yaw: 5, pitch: 40, gaze: 0.8, open: 0.05)) == nil && paper.reason(Look(yaw: 50, pitch: 4)) == .testa && paper.reason(nil) == .assente, "studio su carta")
    for path in photos {
        guard let image = NSImage(contentsOfFile: path)?.cgImage(forProposedRect: nil, context: nil, hints: nil) else { print("FOTO \(path) illeggibile"); continue }
        let l = readLook(VNImageRequestHandler(cgImage: image, orientation: .up), size: CGSize(width: image.width, height: image.height))
        print("FOTO \((path as NSString).lastPathComponent) " + (l.map { String(format: "yaw %.0f pitch %.0f gaze %.2f open %.2f", $0.yaw, $0.pitch, $0.gaze, $0.open) } ?? "nessun viso"))
    }
    print(bad == 0 ? "CONCENTRAZIONE OK" : "CONCENTRAZIONE: \(bad) prove non riuscite")
    exit(bad == 0 ? 0 : 1)
}

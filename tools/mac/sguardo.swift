// Dove stai guardando: iridi e testa → punto dello schermo.
// Vision trova il viso; il modello Iridi (Face Landmarker di Google MediaPipe, licenza Apache 2.0, convertito in Core ML) dà 478 punti,
// iridi comprese. La direzione dello sguardo è la posizione dell'iride nell'occhio sommata a quella della testa: se giri la testa
// ma continui a guardare lo schermo il punto non si sposta. Quanto pesano le due cose per te si impara con la calibrazione.
import AppKit
import AVFoundation
import CoreML
import Vision

struct Look {
    var eye = SIMD2<Double>(0, 0)       // iride rispetto al centro dell'occhio, in larghezze dell'occhio (immagine: destra e basso positivi)
    var spread = 0.0                    // differenza fra i due occhi, serve quando se ne vede uno solo
    var head = SIMD2<Double>(0, 0)      // dove punta il viso
    var place = SIMD2<Double>(0, 0)     // dove sta il viso nell'immagine, in larghezze del viso
    var size = 0.15                     // larghezza del viso rispetto all'immagine: più piccola = più lontano
    var open = 0.3                      // apertura delle palpebre
}

/// Un'immagine BGRA in memoria.
struct Pixels {
    let base: UnsafeRawPointer, row: Int, width: Int, height: Int
}

final class IrisModel {
    private let model: MLModel
    private var input: CVPixelBuffer?
    private var box: (x: Double, y: Double, size: Double, angle: Double)?

    init() throws {
        let file = Bundle.main.url(forResource: "Iridi", withExtension: "mlpackage")
        guard let file = file else { throw NSError(domain: "tutor", code: 3, userInfo: [NSLocalizedDescriptionKey: "Manca il modello che riconosce gli occhi: reinstalla l'app."]) }
        let ready = try MLModel.compileModel(at: file)
        defer { try? FileManager.default.removeItem(at: ready) }
        let conf = MLModelConfiguration()
        conf.computeUnits = .cpuAndNeuralEngine
        model = try MLModel(contentsOf: ready, configuration: conf)
        CVPixelBufferCreate(nil, 256, 256, kCVPixelFormatType_32BGRA, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &input)
    }

    func forget() { box = nil }

    /// find: dà il rettangolo del viso (in pixel, origine in alto) quando il modello l'ha perso.
    func look(_ image: Pixels, find: () -> CGRect?) -> Look? {
        var turns = 1
        if box == nil {
            guard let r = find() else { return nil }
            box = (Double(r.midX), Double(r.midY), Double(max(r.width, r.height)) * 1.6, 0)
            turns = 3
        }
        var p: [SIMD3<Double>] = []
        for _ in 0..<turns {
            guard let b = box, let q = points(image, b) else { box = nil; return nil }
            p = q
            box = IrisModel.around(p)
        }
        return IrisModel.look(p, image.width, image.height)
    }

    private func points(_ im: Pixels, _ b: (x: Double, y: Double, size: Double, angle: Double)) -> [SIMD3<Double>]? {
        guard let input = input, b.size > 20, b.size < 4 * Double(max(im.width, im.height)) else { return nil }
        let k = b.size / 256, c = cos(b.angle) * k, s = sin(b.angle) * k
        CVPixelBufferLockBaseAddress(input, [])
        let out = CVPixelBufferGetBaseAddress(input)!.assumingMemoryBound(to: UInt8.self), outRow = CVPixelBufferGetBytesPerRow(input)
        let src = im.base.assumingMemoryBound(to: UInt8.self)
        for j in 0..<256 {
            for i in 0..<256 {
                let u = Double(i) - 127.5, v = Double(j) - 127.5
                let x = b.x + c * u - s * v - 0.5, y = b.y + s * u + c * v - 0.5
                let o = out + j * outRow + i * 4
                let x0 = Int(x.rounded(.down)), y0 = Int(y.rounded(.down))
                guard x0 >= 0, y0 >= 0, x0 + 1 < im.width, y0 + 1 < im.height else { o[0] = 0; o[1] = 0; o[2] = 0; o[3] = 255; continue }
                let fx = x - Double(x0), fy = y - Double(y0)
                let a = src + y0 * im.row + x0 * 4, d = a + im.row
                for ch in 0..<3 {
                    let top = Double(a[ch]) * (1 - fx) + Double(a[ch + 4]) * fx, low = Double(d[ch]) * (1 - fx) + Double(d[ch + 4]) * fx
                    o[ch] = UInt8(min(255, max(0, top * (1 - fy) + low * fy)))
                }
                o[3] = 255
            }
        }
        CVPixelBufferUnlockBaseAddress(input, [])
        guard let result = try? model.prediction(from: MLDictionaryFeatureProvider(dictionary: ["image": MLFeatureValue(pixelBuffer: input)])),
              let face = result.featureValue(for: "viso")?.multiArrayValue, face[0].doubleValue > 0,
              let raw = result.featureValue(for: "punti")?.multiArrayValue, raw.count == 1434 else { return nil }
        return (0..<478).map { i in
            let u = raw[i * 3].doubleValue - 128, v = raw[i * 3 + 1].doubleValue - 128
            return SIMD3(b.x + c * u - s * v, b.y + s * u + c * v, raw[i * 3 + 2].doubleValue * k)
        }
    }

    /// Il quadrato intorno al viso, dritto rispetto agli occhi: è il ritaglio per il fotogramma dopo.
    private static func around(_ p: [SIMD3<Double>]) -> (x: Double, y: Double, size: Double, angle: Double) {
        let a = atan2(p[263].y - p[33].y, p[263].x - p[33].x), c = cos(a), s = sin(a)
        let xs = p[..<468].map { $0.x * c + $0.y * s }, ys = p[..<468].map { $0.y * c - $0.x * s }
        let x0 = xs.min()!, x1 = xs.max()!, y0 = ys.min()!, y1 = ys.max()!
        let mx = (x0 + x1) / 2, my = (y0 + y1) / 2
        return (mx * c - my * s, mx * s + my * c, 1.5 * max(x1 - x0, y1 - y0), a)
    }

    private static func look(_ p: [SIMD3<Double>], _ width: Int, _ height: Int) -> Look {
        func dot(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> Double { (a * b).sum() }
        func len(_ a: SIMD3<Double>) -> Double { dot(a, a).squareRoot() }
        let across = p[263] - p[33], face = len(across), x = across / face
        var y = p[152] - p[10]
        y -= x * dot(y, x)
        y /= len(y)
        let z = SIMD3(x.y * y.z - x.z * y.y, x.z * y.x - x.x * y.z, x.x * y.y - x.y * y.x)        // si allontana dalla webcam
        var l = Look()
        l.head = SIMD2(-z.x, -z.y)
        func eye(_ a: Int, _ b: Int, _ iris: Int, _ up: [Int], _ low: [Int]) -> (SIMD2<Double>, Double) {
            let w = len(p[b] - p[a]), m = (p[a] + p[b]) / 2, d = p[iris] - m
            return (SIMD2(d.x, d.y) / w, zip(up, low).map { len(p[$0] - p[$1]) }.reduce(0, +) / 3 / w)
        }
        let one = eye(33, 133, 468, [159, 158, 160], [145, 153, 144]), two = eye(362, 263, 473, [386, 385, 387], [374, 380, 373])
        l.spread = (two.0.x - one.0.x) / 2
        l.eye = (one.0 + two.0) / 2
        if l.head.x > 0.4 { l.eye = one.0; l.spread = 1 }           // testa molto girata: conta solo l'occhio verso la webcam
        if l.head.x < -0.4 { l.eye = two.0; l.spread = -1 }
        l.open = (one.1 + two.1) / 2
        let c = (p[33] + p[263] + p[133] + p[362]) / 4
        l.place = SIMD2(c.x - Double(width) / 2, c.y - Double(height) / 2) / face
        l.size = face / Double(width)
        return l
    }
}

// MARK: dal viso allo schermo

/// Le coordinate sono in mezzi schermi: (0, 0) è il centro, (1, 1) l'angolo in basso a destra di quello su cui hai calibrato.
///
/// Occhi e testa si misurano rispetto alla linea fra viso e webcam. Perciò guardare la webcam dà sempre lo stesso valore, ovunque tu sia
/// seduto, e tutto il resto cresce in proporzione alla distanza:  punto = webcam + distanza × (occhi + testa + costante).
/// La distanza si ricava da quanto è grande il viso. Così la calibrazione vale anche se ti sposti.
struct Gaze: Codable {
    var x = [0.0, 0.0, 0.0, 0.0, 0.0], y = [0.0, 0.0, 0.0, 0.0, 0.0]        // pesi: occhio, testa, costante, webcam, posto
    var size = 0.15, open = 0.3, spread = 0.0
    var screen = [290.0, 180.0]                         // millimetri
    var error = 0.0                                     // errore tipico nella calibrazione, in mezzi schermi

    static let distance = 550.0                         // mm: solo il punto di partenza, poi si impara

    struct Sample { var look: Look, target: SIMD2<Double> }

    private func far(_ l: Look) -> Double { min(max(size / max(l.size, 0.01), 0.5), 2) }

    private func parts(_ l: Look) -> (x: [Double], y: [Double]) {
        var eye = l.eye
        if abs(l.spread) == 1 { eye.x += l.spread * spread }        // si vede un occhio solo
        let f = far(l)
        return ([eye.x * f, l.head.x * f, f, 1, l.place.x], [eye.y * f, l.head.y * f, f, 1, l.place.y])
    }

    func point(_ l: Look) -> SIMD2<Double> {
        let p = parts(l)
        return SIMD2(zip(p.x, x).map(*).reduce(0, +), zip(p.y, y).map(*).reduce(0, +))
    }

    /// Minimi quadrati, tenuti vicini ai valori geometrici: bastano pochi puntini.
    /// builtIn: la webcam è quella sopra questo schermo, quindi si sa dov'è.
    static func fit(_ all: [Sample], screen: [Double], builtIn: Bool = true) -> Gaze? {
        var g = Gaze()
        g.screen = screen
        func median(_ v: [Double]) -> Double { v.isEmpty ? 0 : v.sorted()[v.count / 2] }
        g.open = median(all.map(\.look.open))
        let s = all.filter { $0.look.open > g.open * 0.6 }          // via i battiti di ciglia
        guard s.count >= 25 else { return nil }
        g.size = median(s.map(\.look.size))
        g.spread = median(s.filter { abs($0.look.spread) < 1 }.map(\.look.spread))
        let w = distance / (screen[0] / 2), h = distance / (screen[1] / 2), sure = builtIn ? 10.0 : 0.1
        let used = s.map { ($0.target, g.parts($0.look)) }
        func hold(_ a: Double, _ b: Double) -> [Double] { [0.04 / pow(a / 2, 2), 0.04 / pow(b / 2, 2), 1e-6, sure, 30] }
        g.x = solve(used.map(\.1.x), used.map(\.0.x), [-2.7 * w, -0.65 * w, 0, 0, 0], hold(2.7 * w, 0.65 * w))
        g.y = solve(used.map(\.1.y), used.map(\.0.y), [5 * h, 0.65 * h, 0, -1 - 8 / (screen[1] / 2), 0], hold(5 * h, 0.65 * h))
        g.error = median(s.map { let d = g.point($0.look) - $0.target; return max(abs(d.x), abs(d.y)) })
        return g
    }

    private static func solve(_ a: [[Double]], _ t: [Double], _ first: [Double], _ hold: [Double]) -> [Double] {
        let n = first.count
        var keep = [Bool](repeating: true, count: t.count), w = first
        for _ in 0..<3 {
            var m = [[Double]](repeating: [Double](repeating: 0, count: n + 1), count: n)
            for i in 0..<n { m[i][i] = hold[i]; m[i][n] = hold[i] * first[i] }
            for (k, r) in a.enumerated() where keep[k] {
                for i in 0..<n { for j in 0..<n { m[i][j] += r[i] * r[j] }; m[i][n] += r[i] * t[k] }
            }
            for i in 0..<n {
                let p = (i..<n).max { abs(m[$0][i]) < abs(m[$1][i]) }!
                m.swapAt(i, p)
                for j in 0..<n where j != i { let f = m[j][i] / m[i][i]; for k in i...n { m[j][k] -= f * m[i][k] } }
            }
            w = (0..<n).map { m[$0][n] / m[$0][$0] }
            let miss = zip(a, t).map { abs(zip($0, w).map(*).reduce(0, +) - $1) }
            let limit = max(0.25, 2.5 * miss.sorted()[miss.count / 2])
            keep = miss.map { $0 <= limit }
        }
        return w
    }

    /// Quando clicchi stai guardando il puntatore: ogni clic corregge un po' la mira, così non si sposta col passare del tempo.
    mutating func clicked(_ target: SIMD2<Double>, seen p: SIMD2<Double>, _ l: Look) {
        let d = target - p
        guard abs(d.x) < 0.9, abs(d.y) < 0.9 else { return }            // troppo lontano: forse guardavi altrove
        x[2] += 0.15 * d.x / far(l)
        y[2] += 0.15 * d.y / far(l)
    }

    /// All'inizio di ogni sessione basta un puntino al centro: corregge come ti sei seduto oggi.
    mutating func recenter(_ looks: [Look]) {
        guard !looks.isEmpty else { return }
        func median(_ v: [Double]) -> Double { v.sorted()[v.count / 2] }
        open = median(looks.map(\.open))
        let good = looks.filter { $0.open > open * 0.6 }
        x[2] -= median(good.map { point($0).x / far($0) })
        y[2] -= median(good.map { point($0).y / far($0) })
    }
}

/// Gli schermi collegati, nelle coordinate di Gaze.
func screenAreas(_ main: NSScreen) -> [NSRect] {
    let m = main.frame
    return NSScreen.screens.map { s in
        NSRect(x: (s.frame.minX - m.midX) / (m.width / 2), y: (m.midY - s.frame.maxY) / (m.height / 2),
               width: s.frame.width / (m.width / 2), height: s.frame.height / (m.height / 2))
    }
}

func screenID(_ screen: NSScreen) -> CGDirectDisplayID {
    screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID ?? CGMainDisplayID()
}

func screenSize(_ screen: NSScreen) -> [Double] {
    let id = screenID(screen)
    let s = CGDisplayScreenSize(id)
    return s.width > 50 ? [Double(s.width), Double(s.height)] : [290, 180]
}

// MARK: webcam

final class Eyes: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let queue = DispatchQueue(label: "tutor.sguardo", qos: .userInitiated)
    private var model: IrisModel?
    private var last = 0.0
    var seen: ((Look?) -> Void)?            // chiamata sul filo principale
    var pace = 0.19                         // secondi fra due misure; meno durante la calibrazione

    func start() throws {
        if model == nil { model = try IrisModel() }
        if session.inputs.isEmpty {
            // Prima la webcam del Mac: quella predefinita può essere un iPhone vicino.
            guard let cam = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .unspecified) ?? AVCaptureDevice.default(for: .video) else {
                throw NSError(domain: "tutor", code: 1, userInfo: [NSLocalizedDescriptionKey: "Non trovo nessuna webcam."])
            }
            let input = try AVCaptureDeviceInput(device: cam)
            let output = AVCaptureVideoDataOutput()
            output.alwaysDiscardsLateVideoFrames = true
            output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
            output.setSampleBufferDelegate(self, queue: queue)
            session.beginConfiguration()
            defer { session.commitConfiguration() }
            for preset in [AVCaptureSession.Preset.hd1280x720, .vga640x480] where session.canSetSessionPreset(preset) {     // le iridi sono piccole
                session.sessionPreset = preset
                break
            }
            guard session.canAddInput(input), session.canAddOutput(output) else {
                throw NSError(domain: "tutor", code: 2, userInfo: [NSLocalizedDescriptionKey: "La webcam non si può usare in questo momento."])
            }
            session.addInput(input)
            session.addOutput(output)
        }
        queue.async { self.model?.forget(); self.session.startRunning() }
    }

    func stop() { queue.async { self.session.stopRunning() } }

    func captureOutput(_ output: AVCaptureOutput, didOutput buffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        let now = ProcessInfo.processInfo.systemUptime
        guard now - last >= pace, let image = CMSampleBufferGetImageBuffer(buffer), let model = model else { return }
        last = now
        CVPixelBufferLockBaseAddress(image, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(image) else { return }
        let px = Pixels(base: base, row: CVPixelBufferGetBytesPerRow(image), width: CVPixelBufferGetWidth(image), height: CVPixelBufferGetHeight(image))
        let look = model.look(px) { findFace(VNImageRequestHandler(cvPixelBuffer: image, orientation: .up), px.width, px.height) }
        DispatchQueue.main.async { self.seen?(look) }
    }
}

func findFace(_ handler: VNImageRequestHandler, _ width: Int, _ height: Int) -> CGRect? {
    let find = VNDetectFaceRectanglesRequest()
    guard (try? handler.perform([find])) != nil, let face = find.results?.max(by: { $0.boundingBox.width < $1.boundingBox.width }) else { return nil }
    let b = face.boundingBox, w = CGFloat(width), h = CGFloat(height)
    return CGRect(x: b.minX * w, y: (1 - b.maxY) * h, width: b.width * w, height: b.height * h)
}

/// Per le prove: una foto invece della webcam.
func photoLook(_ path: String, _ model: IrisModel) -> Look? {
    guard let image = NSImage(contentsOfFile: path)?.cgImage(forProposedRect: nil, context: nil, hints: nil),
          let c = CGContext(data: nil, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                            bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue) else { return nil }
    c.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
    model.forget()
    return model.look(Pixels(base: c.data!, row: c.bytesPerRow, width: image.width, height: image.height)) {
        findFace(VNImageRequestHandler(cgImage: image, orientation: .up), image.width, image.height)
    }
}

// MARK: puntini a tutto schermo

final class DotView: NSView {
    var dot: NSPoint?                       // nelle coordinate di Gaze
    var text = "", small = ""
    var color = NSColor.white, radius: CGFloat = 13
    var dark = true
    override var isFlipped: Bool { true }
    override func draw(_ dirty: NSRect) {
        if dark { NSColor(calibratedRed: 0.03, green: 0.13, blue: 0.16, alpha: 0.94).setFill(); bounds.fill() }
        func line(_ s: String, _ size: CGFloat, _ y: CGFloat) {
            let t = NSAttributedString(string: s, attributes: [.font: NSFont.systemFont(ofSize: size, weight: .semibold), .foregroundColor: NSColor.white])
            let w = t.size()
            if !dark {
                NSColor.black.withAlphaComponent(0.6).setFill()
                NSBezierPath(roundedRect: NSRect(x: bounds.midX - w.width / 2 - 14, y: y - 7, width: w.width + 28, height: w.height + 14), xRadius: 14, yRadius: 14).fill()
            }
            t.draw(at: NSPoint(x: bounds.midX - w.width / 2, y: y))
        }
        if !text.isEmpty { line(text, dark ? 26 : 17, dark ? bounds.height * 0.3 : bounds.height * 0.06) }
        if !small.isEmpty { line(small, 14, bounds.height * 0.3 + 44) }
        guard let d = dot else { return }
        let c = NSPoint(x: bounds.midX + d.x * bounds.width / 2, y: bounds.midY + d.y * bounds.height / 2)
        func circle(_ r: CGFloat) -> NSBezierPath { NSBezierPath(ovalIn: NSRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)) }
        color.withAlphaComponent(0.3).setFill()
        circle(radius * 1.9).fill()
        color.setFill()
        circle(radius).fill()
        if dark { NSColor.black.setFill(); circle(3).fill() }
    }
}

final class KeyWindow: NSWindow {
    var escape: (() -> Void)?
    override var canBecomeKey: Bool { true }
    override func keyDown(with event: NSEvent) { if event.keyCode == 53 { escape?() } }     // Esc
}

final class Dots {
    private var window: KeyWindow?
    private(set) var view = DotView()

    /// clear: si vede lo schermo sotto e i clic passano (per il puntino che segue lo sguardo)
    func open(on screen: NSScreen, clear: Bool, cancel: @escaping () -> Void) {
        close()
        let w = KeyWindow(contentRect: screen.frame, styleMask: .borderless, backing: .buffered, defer: false)
        w.level = .screenSaver
        w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        w.isOpaque = false
        w.backgroundColor = .clear
        w.ignoresMouseEvents = clear
        w.isReleasedWhenClosed = false
        w.escape = cancel
        view = DotView(frame: NSRect(origin: .zero, size: screen.frame.size))
        view.dark = !clear
        w.contentView = view
        w.setFrame(screen.frame, display: true)
        if clear { w.orderFrontRegardless() } else { NSApp.activate(ignoringOtherApps: true); w.makeKeyAndOrderFront(nil) }
        window = w
    }

    func close() { window?.orderOut(nil); window = nil }
}

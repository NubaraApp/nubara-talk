// Helper de captura nativa para F4.
//
// Crea un Core Audio Process Tap global (macOS 14.4+) sobre el dispositivo de salida
// por defecto, lo mete en un dispositivo agregado privado, y escribe el audio por
// stdout: una línea JSON de cabecera y después float32 crudo, mono.
//
// Se compila solo desde src/audio/swift_tap.py. No necesita BlackHole ni Multi-Output.
//
//   swiftc -O src/audio/tap_helper.swift -o <bin>
//   <bin> [--exclude-pid N]...

import AudioToolbox
import CoreAudio
import Foundation

// MARK: - Utilidades de Core Audio

func check(_ status: OSStatus, _ what: String) {
    guard status == noErr else {
        let code = String(format: "%d", status)
        FileHandle.standardError.write("nubara-tap: \(what) falló con OSStatus \(code)\n".data(using: .utf8)!)
        exit(2)
    }
}

func defaultOutputDevice() -> AudioObjectID {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var device = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    check(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &device),
          "leer el dispositivo de salida por defecto")
    return device
}

func deviceUID(_ device: AudioObjectID) -> String {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyDeviceUID,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var uid: CFString = "" as CFString
    var size = UInt32(MemoryLayout<CFString>.size)
    check(withUnsafeMutablePointer(to: &uid) {
        AudioObjectGetPropertyData(device, &addr, 0, nil, &size, $0)
    }, "leer el UID del dispositivo")
    return uid as String
}

func tapUID(_ tap: AudioObjectID) -> String {
    // El UID que devuelve el tap creado es el que hay que poner en la lista del
    // agregado. Usar `desc.uuid` a ciegas da un agregado sin stream de entrada, que
    // se lee como silencio en vez de fallar.
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioTapPropertyUID,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var uid: CFString = "" as CFString
    var size = UInt32(MemoryLayout<CFString>.size)
    check(withUnsafeMutablePointer(to: &uid) {
        AudioObjectGetPropertyData(tap, &addr, 0, nil, &size, $0)
    }, "leer el UID del tap")
    return uid as String
}

func inputChannels(_ device: AudioObjectID) -> Int {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyStreamConfiguration,
        mScope: kAudioDevicePropertyScopeInput,
        mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(device, &addr, 0, nil, &size) == noErr, size > 0 else {
        return 0
    }
    let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: 8)
    defer { raw.deallocate() }
    guard AudioObjectGetPropertyData(device, &addr, 0, nil, &size, raw) == noErr else { return 0 }
    let list = UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self))
    return list.reduce(0) { $0 + Int($1.mNumberChannels) }
}

func tapFormat(_ tap: AudioObjectID) -> AudioStreamBasicDescription {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioTapPropertyFormat,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var asbd = AudioStreamBasicDescription()
    var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    check(AudioObjectGetPropertyData(tap, &addr, 0, nil, &size, &asbd), "leer el formato del tap")
    return asbd
}

func nominalRate(_ device: AudioObjectID, fallback: Double) -> Double {
    // La frecuencia a la que de verdad llegan las muestras es la del agregado, que corre
    // al reloj de la salida. El formato del tap puede decir otra: con unos auriculares
    // Bluetooth en modo manos libres el tap dice 48 kHz y la salida trabaja a 16 kHz.
    // Creerle al tap etiquetaba el audio con el triple de su frecuencia: Python lo
    // remuestreaba a un tercio de su largo y Whisper no reconocía nada.
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyNominalSampleRate,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var rate: Float64 = 0
    var size = UInt32(MemoryLayout<Float64>.size)
    guard AudioObjectGetPropertyData(device, &addr, 0, nil, &size, &rate) == noErr, rate > 0 else {
        return fallback
    }
    return rate
}

// MARK: - Anillo entre el IOProc y el hilo que escribe
//
// El IOProc corre en un hilo de tiempo real: no puede escribir en un pipe, porque un
// pipe lleno lo bloquearía y cortaría el audio. Copia al anillo y sigue; el hilo
// principal es el que escribe. El candado se sostiene sólo lo que dura un memcpy de
// unos pocos cientos de muestras.

final class Ring {
    private var buffer: [Float]
    private var head = 0  // dónde escribe el IOProc
    private var tail = 0  // dónde lee el escritor
    private let lock = NSLock()
    private(set) var dropped = 0

    init(capacity: Int) { buffer = [Float](repeating: 0, count: capacity) }

    func write(_ src: UnsafePointer<Float>, _ count: Int) {
        lock.lock()
        defer { lock.unlock() }
        let free = buffer.count - (head - tail) - 1
        if count > free {
            dropped += count - free
            return
        }
        for i in 0..<count {
            buffer[(head + i) % buffer.count] = src[i]
        }
        head += count
    }

    func read(into dst: inout [Float]) -> Int {
        lock.lock()
        defer { lock.unlock() }
        let available = min(head - tail, dst.count)
        for i in 0..<available {
            dst[i] = buffer[(tail + i) % buffer.count]
        }
        tail += available
        return available
    }
}

// MARK: - Argumentos

var excluded: [AudioObjectID] = []
var args = Array(CommandLine.arguments.dropFirst())
while let i = args.firstIndex(of: "--exclude-pid") {
    guard i + 1 < args.count, let pid = Int32(args[i + 1]) else {
        FileHandle.standardError.write("nubara-tap: --exclude-pid necesita un PID\n".data(using: .utf8)!)
        exit(64)
    }
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var object = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    var value = pid
    let status = AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject), &addr,
        UInt32(MemoryLayout<pid_t>.size), &value, &size, &object)
    if status == noErr, object != kAudioObjectUnknown { excluded.append(object) }
    args.removeSubrange(i...(i + 1))
}

// MARK: - Montaje del tap
//
// El tap es global: agarra lo que suena en la Mac sin importar por dónde salga. El
// dispositivo agregado es sólo el transporte para leerlo — se arma sobre la salida que
// el sistema ya tiene puesta, es privado (no aparece en Ajustes de Sonido ni en Audio
// MIDI Setup) y muere con este proceso. Nada se crea ni se cambia en la Mac del usuario.

let env = ProcessInfo.processInfo.environment
let desc = env["NUBARA_TAP_STEREO"] != nil
    ? CATapDescription(stereoGlobalTapButExcludeProcesses: excluded)
    : CATapDescription(monoGlobalTapButExcludeProcesses: excluded)
desc.name = "nubara-talk tap"
desc.isPrivate = env["NUBARA_TAP_PUBLIC"] == nil
desc.muteBehavior = CATapMuteBehavior.unmuted

var tapID = AudioObjectID(kAudioObjectUnknown)
let tapStatus = AudioHardwareCreateProcessTap(desc, &tapID)
if tapStatus != noErr {
    FileHandle.standardError.write("""
    nubara-tap: AudioHardwareCreateProcessTap falló con OSStatus \(tapStatus).
    Si es -4 (unimplemented) o 560947818 ('!pri'), falta el permiso de grabación de
    audio del sistema: Ajustes > Privacidad y seguridad > Grabación de audio.

    """.data(using: .utf8)!)
    exit(3)
}

let debug = env["NUBARA_TAP_DEBUG"] != nil
nonisolated(unsafe) var debugCount = 0

// Estado del agregado. Cambia cuando el usuario cambia la salida en medio de la reunión
// (enchufa auriculares, sale del dock): ahí el agregado viejo deja de dar callbacks, así
// que se rehace sobre la salida nueva. El tap no se toca.
nonisolated(unsafe) var aggID = AudioObjectID(kAudioObjectUnknown)
nonisolated(unsafe) var procID: AudioDeviceIOProcID?
nonisolated(unsafe) var channels = 0
nonisolated(unsafe) var currentRate: Double = 0
nonisolated(unsafe) var currentOutputUID = ""
nonisolated(unsafe) var rebuilds = 0
nonisolated(unsafe) var mixdown = [Float](repeating: 0, count: 8192)
let captureLock = NSLock()

func makeAggregate(over output: AudioObjectID) -> AudioObjectID {
    rebuilds += 1
    let outputUID = deviceUID(output)
    currentOutputUID = outputUID
    let aggUID = "com.nubara-talk.tap.\(ProcessInfo.processInfo.processIdentifier).\(rebuilds)"
    let aggDescription: [String: Any] = [
        kAudioAggregateDeviceNameKey: "nubara-talk Tap",
        kAudioAggregateDeviceUIDKey: aggUID,
        kAudioAggregateDeviceMainSubDeviceKey: outputUID,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
        kAudioAggregateDeviceTapListKey: [[
            kAudioSubTapUIDKey: tapUID(tapID),
            kAudioSubTapDriftCompensationKey: true,
        ]],
    ]
    var id = AudioObjectID(kAudioObjectUnknown)
    check(AudioHardwareCreateAggregateDevice(aggDescription as CFDictionary, &id),
          "crear el dispositivo agregado")
    return id
}

let firstAgg = makeAggregate(over: defaultOutputDevice())
aggID = firstAgg

let asbd = tapFormat(tapID)
channels = Int(asbd.mChannelsPerFrame)
currentRate = nominalRate(aggID, fallback: asbd.mSampleRate)

// La frecuencia de la cabecera manda: el lado Python arma un resampler con ella y no la
// vuelve a leer. Si la salida nueva trabaja a otra frecuencia, se ajusta acá.
let baseRate = currentRate

if debug {
    FileHandle.standardError.write(
        "nubara-tap: tapUID=\(tapUID(tapID)) descUUID=\(desc.uuid.uuidString) "
            .appending("aggInputCh=\(inputChannels(aggID)) salida=\(currentOutputUID)\n")
            .data(using: .utf8)!)
    FileHandle.standardError.write("nubara-tap: asbd sr=\(asbd.mSampleRate) agg sr=\(currentRate) ch=\(channels)"
        .appending(" fmt=\(asbd.mFormatFlags) bpf=\(asbd.mBytesPerFrame)\n").data(using: .utf8)!)
}

// Cabecera: el lado Python la lee antes de tocar un solo byte de audio.
let header = #"{"sample_rate": \#(baseRate), "channels": 1, "format": "f32"}"# + "\n"
FileHandle.standardOutput.write(header.data(using: .utf8)!)

let ring = Ring(capacity: Int(baseRate) * 8)  // 8 s de margen

// MARK: - Entrada al anillo, con reajuste de frecuencia si hizo falta rehacer el agregado

nonisolated(unsafe) var resamplePos: Double = 0
nonisolated(unsafe) var resampleLast: Float = 0
nonisolated(unsafe) var scratch = [Float](repeating: 0, count: 16384)

func pushMono(_ p: UnsafePointer<Float>, _ count: Int) {
    guard count > 0 else { return }
    if currentRate == baseRate {
        ring.write(p, count)
        return
    }
    // Interpolación lineal: es el camino de excepción —la salida cambió a un dispositivo
    // que corre a otra frecuencia— y la alternativa es entregar audio con el tono
    // corrido. Para transcribir alcanza de sobra.
    let step = currentRate / baseRate
    var pos = resamplePos
    var n = 0
    while pos <= Double(count - 1), n < scratch.count {
        let floored = pos.rounded(.down)
        let i = Int(floored)
        let frac = Float(pos - floored)
        let a = i < 0 ? resampleLast : p[i]
        let b = p[min(i + 1, count - 1)]
        scratch[n] = a + (b - a) * frac
        n += 1
        pos += step
    }
    resampleLast = p[count - 1]
    resamplePos = pos - Double(count)
    if n > 0 { scratch.withUnsafeBufferPointer { ring.write($0.baseAddress!, n) } }
}

// MARK: - IOProc

func attachIOProc() {
    var newProc: AudioDeviceIOProcID?
    check(AudioDeviceCreateIOProcIDWithBlock(&newProc, aggID, nil) { _, inInput, _, _, _ in
        let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inInput))
        if debug, debugCount < 3 {
            debugCount += 1
            var line = "nubara-tap: cb buffers=\(list.count)"
            for b in list { line += " [ch=\(b.mNumberChannels) bytes=\(b.mDataByteSize)]" }
            FileHandle.standardError.write((line + "\n").data(using: .utf8)!)
        }
        guard let first = list.first, first.mDataByteSize > 0, let data = first.mData else { return }

        if list.count > 1 {
            // No entrelazado: un buffer por canal. Se promedian a mono.
            let frames = Int(first.mDataByteSize) / MemoryLayout<Float>.size
            if frames > mixdown.count { return }
            for i in 0..<frames { mixdown[i] = 0 }
            for buf in list {
                guard let p = buf.mData?.assumingMemoryBound(to: Float.self) else { continue }
                for i in 0..<frames { mixdown[i] += p[i] }
            }
            let scale = 1.0 / Float(list.count)
            for i in 0..<frames { mixdown[i] *= scale }
            mixdown.withUnsafeBufferPointer { pushMono($0.baseAddress!, frames) }
            return
        }

        let samples = Int(first.mDataByteSize) / MemoryLayout<Float>.size
        let p = data.assumingMemoryBound(to: Float.self)
        if channels <= 1 {
            pushMono(p, samples)
            return
        }
        // Entrelazado con más de un canal: promedio por frame.
        let frames = samples / channels
        if frames > mixdown.count { return }
        for f in 0..<frames {
            var acc: Float = 0
            for c in 0..<channels { acc += p[f * channels + c] }
            mixdown[f] = acc / Float(channels)
        }
        mixdown.withUnsafeBufferPointer { pushMono($0.baseAddress!, frames) }
    }, "crear el IOProc")
    procID = newProc
    check(AudioDeviceStart(aggID, procID), "arrancar el dispositivo agregado")
}

func detachIOProc() {
    if aggID != AudioObjectID(kAudioObjectUnknown) {
        AudioDeviceStop(aggID, procID)
        if let procID { AudioDeviceDestroyIOProcID(aggID, procID) }
        AudioHardwareDestroyAggregateDevice(aggID)
    }
    procID = nil
    aggID = AudioObjectID(kAudioObjectUnknown)
}

attachIOProc()

// MARK: - Seguir la salida activa
//
// Enchufar auriculares o desconectar el dock cambia la salida por defecto: el agregado
// viejo queda colgado de un dispositivo que ya no suena y los callbacks se cortan sin
// error. Se rehace sobre la salida nueva. Es lo contrario de obligar al usuario a dejar
// puesto un Multi-Output nuestro.

let outputWatcher = DispatchQueue(label: "com.nubara-talk.tap.salida")
var defaultOutputAddr = AudioObjectPropertyAddress(
    mSelector: kAudioHardwarePropertyDefaultOutputDevice,
    mScope: kAudioObjectPropertyScopeGlobal,
    mElement: kAudioObjectPropertyElementMain)

let watcherStatus = AudioObjectAddPropertyListenerBlock(
    AudioObjectID(kAudioObjectSystemObject), &defaultOutputAddr, outputWatcher
) { _, _ in
    captureLock.lock()
    defer { captureLock.unlock() }

    let output = defaultOutputDevice()
    let uid = deviceUID(output)
    guard uid != currentOutputUID else { return }

    detachIOProc()
    aggID = makeAggregate(over: output)
    let format = tapFormat(tapID)
    channels = Int(format.mChannelsPerFrame)
    currentRate = nominalRate(aggID, fallback: format.mSampleRate)
    resamplePos = 0
    resampleLast = 0
    attachIOProc()

    FileHandle.standardError.write(
        "nubara-tap: la salida por defecto cambió a \(uid) (\(Int(currentRate)) Hz); "
            .appending("agregado rehecho\n").data(using: .utf8)!)
}
if watcherStatus != noErr {
    FileHandle.standardError.write(
        "nubara-tap: no pude escuchar los cambios de salida (OSStatus \(watcherStatus))\n"
            .data(using: .utf8)!)
}

// MARK: - Bucle de escritura

// El hilo principal se queda en el bucle de escritura, así que no hay run loop que
// atienda un DispatchSourceSignal: el manejador tiene que ser el de C, sin capturas.
nonisolated(unsafe) var stopFlag: sig_atomic_t = 0
signal(SIGPIPE, SIG_IGN)
for sig in [SIGINT, SIGTERM] {
    signal(sig, { _ in stopFlag = 1 })
}

// Unos auriculares Bluetooth cambian de frecuencia sin cambiar de dispositivo: al abrirse
// el micrófono pasan a manos libres (de 44,1 kHz a 16 kHz), y eso llega después de armado
// el agregado. El listener de salida no se entera porque el UID es el mismo, así que la
// frecuencia se vuelve a mirar seguido. Sin esto el audio salía etiquetado con casi el
// triple de su frecuencia y Whisper no reconocía nada.
var lastRateCheck = DispatchTime.now().uptimeNanoseconds

func refreshRate() {
    let now = DispatchTime.now().uptimeNanoseconds
    guard now - lastRateCheck >= 500_000_000 else { return }
    lastRateCheck = now
    captureLock.lock()
    defer { captureLock.unlock() }
    let rate = nominalRate(aggID, fallback: currentRate)
    guard rate != currentRate else { return }
    currentRate = rate
    FileHandle.standardError.write(
        "nubara-tap: la salida cambió de frecuencia a \(Int(rate)) Hz; se reajusta a \(Int(baseRate)) Hz\n"
            .data(using: .utf8)!)
}

var chunk = [Float](repeating: 0, count: 4096)
let out = FileHandle.standardOutput
while stopFlag == 0 {
    refreshRate()
    let n = ring.read(into: &chunk)
    if n == 0 {
        // Sin audio en vuelo no hay `write` que falle, así que el pipe roto no se nota
        // y el helper queda tapeando después de que muere el sidecar. Preguntar por el
        // padre es la única señal que llega cuando no se escribe nada.
        if getppid() == 1 { break }
        usleep(5000)
        continue
    }
    let written = chunk.withUnsafeBytes { raw -> Int in
        write(out.fileDescriptor, raw.baseAddress!, n * MemoryLayout<Float>.size)
    }
    if written <= 0 { break }  // el lado Python cerró el pipe
}

AudioObjectRemovePropertyListenerBlock(
    AudioObjectID(kAudioObjectSystemObject), &defaultOutputAddr, outputWatcher, { _, _ in })
captureLock.lock()
detachIOProc()
captureLock.unlock()
AudioHardwareDestroyProcessTap(tapID)
if ring.dropped > 0 {
    FileHandle.standardError.write("nubara-tap: \(ring.dropped) muestras perdidas\n".data(using: .utf8)!)
}

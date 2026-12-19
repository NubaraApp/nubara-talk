// Borra el Multi-Output Device que dejaron las versiones viejas de la app.
//
// La app ya no crea dispositivos: el audio del sistema sale de un process tap privado
// sobre la salida activa. Este script existe sólo para limpiar lo que quedó dando vueltas
// en Ajustes de Sonido. No pide contraseña y no toca ningún otro dispositivo.
//
//   swiftc -O scripts/remove_multioutput.swift -o /tmp/remove_multioutput
//   /tmp/remove_multioutput

import CoreAudio
import Foundation

let TARGET_UID = "com.nubara-talk.multioutput"

let systemObject = AudioObjectID(kAudioObjectSystemObject)

func allDevices() -> [AudioDeviceID] {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDevices,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(systemObject, &addr, 0, nil, &size) == noErr else {
        return []
    }
    var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    guard AudioObjectGetPropertyData(systemObject, &addr, 0, nil, &size, &ids) == noErr else {
        return []
    }
    return ids
}

func stringProperty(_ id: AudioObjectID, _ selector: AudioObjectPropertySelector) -> String? {
    var addr = AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<CFString?>.size)
    var value: CFString?
    let status = withUnsafeMutablePointer(to: &value) {
        AudioObjectGetPropertyData(id, &addr, 0, nil, &size, $0)
    }
    guard status == noErr, let value else { return nil }
    return value as String
}

func defaultOutput() -> AudioDeviceID {
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    var device = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(systemObject, &addr, 0, nil, &size, &device)
    return device
}

let match = allDevices().first { stringProperty($0, kAudioDevicePropertyDeviceUID) == TARGET_UID }

guard let match else {
    print("No hay ningún dispositivo con UID \(TARGET_UID). Nada que borrar.")
    exit(0)
}

let name = stringProperty(match, kAudioObjectPropertyName) ?? "(sin nombre)"

// Borrarlo mientras es la salida activa dejaría a la Mac sin sonido hasta que el usuario
// elija otra: mejor avisar y que lo cambie él.
if match == defaultOutput() {
    print("""
    \(name) es la salida por defecto ahora mismo. Elegí otra salida en Ajustes del
    Sistema > Sonido y volvé a correr esto.
    """)
    exit(1)
}

let status = AudioHardwareDestroyAggregateDevice(match)
if status == noErr {
    print("Borrado: \(name)")
} else {
    print("No pude borrar \(name): OSStatus \(status). Sacalo desde Configuración de Audio MIDI.")
    exit(2)
}

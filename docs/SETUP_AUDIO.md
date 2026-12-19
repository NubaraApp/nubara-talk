# Setup de audio

**La app no crea ni cambia dispositivos de audio.** Graba del micrófono que el sistema ya
tiene puesto y del audio que sale por el dispositivo de salida activo, con un Core Audio
Process Tap (macOS 14.4+). El agregado que usa el tap por dentro es privado: no aparece en
Ajustes de Sonido ni en Configuración de Audio MIDI, y muere cuando termina la sesión. Ver
[ADR-042](DECISIONS.md).

Nada de BlackHole, nada de Multi-Output Device, nada de cambiar la salida por defecto.

## 1. Lanzar la app desde `/Applications`

El permiso de grabación de audio del sistema se le da a una app que el sistema reconozca.
El mismo helper devuelve **silencio absoluto** lanzado desde una terminal y audio real
lanzado por la app firmada (ADR-021).

```bash
cd ~/Documents/nubara-talk
export PATH="$HOME/.cargo/bin:$PATH"
npx tauri build
codesign --force --deep --sign - --identifier com.nubara-talk.app \
  "src-tauri/target/release/bundle/macos/Nubara Talk.app"
cp -R "src-tauri/target/release/bundle/macos/Nubara Talk.app" /Applications/
open -a "/Applications/Nubara Talk.app"
```

Si aparece el diálogo de permiso la primera vez, aceptalo. Si no, activalo a mano en
**Configuración del Sistema > Privacidad y seguridad > Grabación de pantalla y audio del
sistema**.

**Si recompilás la app, el permiso se puede perder.** La firma es ad-hoc: al cambiar el
binario cambia el hash y el sistema la trata como otra app. Volvé a aceptar el permiso.

## 2. Micrófono

Se usa la entrada por defecto del sistema, la que está en **Ajustes del Sistema > Sonido >
Entrada**. Para cambiar de micrófono, cambiala ahí: la app agarra lo que haya puesto.

Una excepción: si la entrada por defecto es un dispositivo virtual —BlackHole, Loopback,
Soundflower, un agregado— la app la saltea y usa el primer micrófono real, y lo avisa en
la ventana. Esa entrada no es un micrófono, es el audio del sistema volviendo a entrar: si
se grabara, la reunión saldría duplicada en las dos pistas.

Esto pasa solo: el instalador de BlackHole se deja a sí mismo como entrada por defecto.

## 3. Salida

No hay que elegir nada. El tap se cuelga de la salida activa, sea la que sea, y si la
cambiás en medio de la reunión —enchufás auriculares, salís del dock— el helper rehace su
agregado sobre la nueva y sigue grabando.

Las teclas de volumen siguen funcionando: no hay ningún Multi-Output de por medio.

## 4. Limpiar lo que dejaron las versiones viejas

Las versiones anteriores creaban un `nubara-talk Multi-Output` y lo dejaban como salida
por defecto. Ya no se usa. Para borrarlo:

```bash
swiftc -O scripts/remove_multioutput.swift -o /tmp/remove_multioutput && /tmp/remove_multioutput
```

Si es la salida activa, el script no lo borra: elegí otra salida en Ajustes del Sistema >
Sonido y volvé a correrlo. También se puede sacar a mano desde Configuración de Audio MIDI
con el `-`.

Y si BlackHole te quedó como entrada por defecto, ponete el micrófono real en **Ajustes
del Sistema > Sonido > Entrada**. Desinstalar BlackHole, si no lo usás para otra cosa:

```bash
brew uninstall --cask blackhole-2ch
```

## 5. Verificar

```bash
./scripts/setup.sh
```

El chequeo de audio dice qué micrófono se va a usar, cuáles entradas son virtuales, y si
macOS y `swiftc` están en condiciones de compilar el helper.

## Nombres de dispositivo en este equipo

macOS en español nombra los dispositivos integrados en español:

- Micrófono: `Micrófono de MacBook Pro`
- Salida: `Bocinas de MacBook Pro`

`find_device()` busca por subcadena y sin distinguir mayúsculas ni acentos, así que
`--mic-device "macbook"` alcanza.

## Apéndice — BlackHole, sólo para los spikes de terminal

Los spikes (`python -m src.spikes.f0_capture`) no tienen identidad de app, así que el tap
les devuelve silencio. Para capturar audio del sistema desde la terminal sigue estando el
camino viejo, con todo lo que tiene de molesto: instala un driver, deja un dispositivo
nuevo a la vista y hay que dejarlo como salida por defecto de la Mac.

```bash
brew install --cask blackhole-2ch
sudo killall coreaudiod      # o reiniciá la Mac
```

Después hay que crear un dispositivo de salida múltiple en **Configuración de Audio MIDI**
con la salida real + `BlackHole 2ch` (corrección de deriva tildada en BlackHole, la salida
real primera como maestro de reloj), elegirlo en Ajustes del Sistema > Sonido > Salida, y
correr el spike con `--sys-device BlackHole`.

Mientras ese dispositivo esté activo, las teclas de volumen no funcionan y cualquier
auricular que enchufes deja la pista `sys` muda. Por eso la app no lo usa.

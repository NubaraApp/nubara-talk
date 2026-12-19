import { bindDropdown } from "./ui/dropdown-menu.js";
import { createTheme } from "./theme.js";
import { storage } from "../lib/storage.js";

const AUTO_EXPAND_KEY = "auto-ampliar";
const AUTO_SUMMARY_KEY = "resumir-al-parar";
const INACTIVITY_KEY = "inactividad";
const PRESET_KEY = "idiomas";
const MIC_KEY = "idioma-mic";
const SYS_KEY = "idioma-sys";

const NOMBRES = {
  en: "inglés",
  es: "español",
  pt: "portugués",
  fr: "francés",
  de: "alemán",
  it: "italiano",
  ca: "catalán",
  nl: "neerlandés",
  ja: "japonés",
  zh: "chino",
};

const nombreDe = (code) => NOMBRES[code] || code;

/** Los pares de idiomas de un solo clic. Cada valor es "ellos/yo", con "" por detectar.
 *
 * Elegir pista por pista sigue estando, pero abajo: en una reunión uno sabe de entrada
 * en qué idioma va a ser, y decirlo dos veces en dos desplegables distintos es un paso
 * de más. Ver ADR-041.
 */
const PRESETS = {
  auto: ["", ""],
  "en-es": ["en", "es"],
  es: ["es", "es"],
  en: ["en", "en"],
};

/** El menú de ajustes: idiomas, apariencia y las casillas de comportamiento.
 *
 * Es el único lugar que sabe qué preferencia se guarda y cuál dura lo que dura la
 * ventana; el resto de la app le pregunta por el valor y nada más.
 */
export function createSettings({
  menu,
  langPreset,
  langPair,
  langMic,
  langSys,
  langDetected,
  translate,
  autoExpand,
  autoSummary,
  inactivity,
  theme,
}) {
  bindDropdown(menu);
  createTheme(theme);

  autoExpand.checked = storage.getBool(AUTO_EXPAND_KEY, autoExpand.checked);
  autoExpand.addEventListener("change", () => storage.setBool(AUTO_EXPAND_KEY, autoExpand.checked));

  autoSummary.checked = storage.getBool(AUTO_SUMMARY_KEY, autoSummary.checked);
  autoSummary.addEventListener("change", () =>
    storage.setBool(AUTO_SUMMARY_KEY, autoSummary.checked),
  );

  // "nunca" es 0 y es una respuesta válida: `getNumber` descarta el 0, así que este
  // valor se lee como texto y se convierte acá.
  inactivity.value = storage.get(INACTIVITY_KEY, inactivity.value);
  if (!inactivity.value) inactivity.value = "0";
  inactivity.addEventListener("change", () => storage.set(INACTIVITY_KEY, inactivity.value));

  // Lo que el motor fue detectando en esta reunión, por pista. Se limpia al arrancar
  // otra: el idioma de la reunión de ayer no dice nada de la de hoy.
  const detected = {};

  function paintDetected() {
    const partes = [];
    if (!langSys.value && detected.sys) partes.push(`ellos ${nombreDe(detected.sys)}`);
    if (!langMic.value && detected.mic) partes.push(`vos ${nombreDe(detected.mic)}`);
    langDetected.textContent = partes.length ? `Detectado: ${partes.join(" · ")}.` : "";
    langDetected.classList.toggle("hidden", partes.length === 0);
  }

  function applyPreset() {
    const pair = PRESETS[langPreset.value];
    // "elegir uno por uno" no toca los selects: los muestra y deja al usuario.
    if (pair) [langSys.value, langMic.value] = pair;
    langPair.classList.toggle("hidden", Boolean(pair));
    storage.set(PRESET_KEY, langPreset.value);
    storage.set(SYS_KEY, langSys.value);
    storage.set(MIC_KEY, langMic.value);
    paintDetected();
  }

  langPreset.value = storage.get(PRESET_KEY, langPreset.value);
  if (!(langPreset.value in PRESETS) && langPreset.value !== "custom") langPreset.value = "auto";
  if (langPreset.value === "custom") {
    langSys.value = storage.get(SYS_KEY, langSys.value);
    langMic.value = storage.get(MIC_KEY, langMic.value);
  }
  applyPreset();

  langPreset.addEventListener("change", applyPreset);
  for (const select of [langSys, langMic]) {
    select.addEventListener("change", () => {
      storage.set(SYS_KEY, langSys.value);
      storage.set(MIC_KEY, langMic.value);
      paintDetected();
    });
  }

  return {
    langMic: () => langMic.value,
    langSys: () => langSys.value,

    /** En qué idioma leo yo, con nombre, para pedírselo al LLM. Si dejé la pista en
     *  detectar, vale lo que el motor haya fijado en esta reunión. */
    myLanguage: () => nombreDe(langMic.value || detected.mic || "es"),

    // El subtitulado traduce a mi idioma, no siempre al español. Con la pista en
    // detectar arranca en español y el sidecar lo corrige apenas la fija.
    translate: () => (translate.checked ? langMic.value || detected.mic || "es" : null),

    autoExpand: () => autoExpand.checked,

    /** Si al parar la reunión se pide el resumen sin que nadie lo pida. Ver ADR-048. */
    autoSummary: () => autoSummary.checked,

    /** Cuánto silencio para la reunión sola, en segundos. 0 es no pararla nunca. */
    inactivitySeconds: () => Number(inactivity.value) || 0,

    // "tap" no es un dispositivo: lo resuelve make_source() del lado de Python. Es el
    // único camino de la app — se cuelga de la salida que la Mac ya tiene puesta y no
    // crea ni cambia nada. BlackHole quedó sólo para los spikes.
    sysDevice: () => "tap",

    setDetected(track, lang) {
      detected[track] = lang;
      paintDetected();
    },

    clearDetected() {
      delete detected.mic;
      delete detected.sys;
      paintDetected();
    },
  };
}

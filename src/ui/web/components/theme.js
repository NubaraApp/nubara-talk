import { storage } from "../lib/storage.js";

const KEY = "tema";
const MODES = ["system", "light", "dark"];

/** Apariencia. Con `system` se aplica lo que dice el sistema y se actualiza si macOS
 *  cambia de aspecto mientras la app está abierta. */
export function createTheme(select) {
  const systemDark = window.matchMedia("(prefers-color-scheme: dark)");

  const apply = (mode) => {
    document.documentElement.dataset.theme =
      mode === "system" ? (systemDark.matches ? "dark" : "light") : mode;
  };

  // Nubara está diseñado primero para su lienzo editorial oscuro. Una preferencia que
  // la persona ya eligió sigue ganando; sólo cambia el valor inicial de instalaciones
  // nuevas.
  const stored = storage.get(KEY, "dark");
  select.value = MODES.includes(stored) ? stored : "dark";
  apply(select.value);

  select.addEventListener("change", () => {
    apply(select.value);
    storage.set(KEY, select.value);
  });

  systemDark.addEventListener("change", () => {
    if (select.value === "system") apply("system");
  });
}

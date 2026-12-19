import { storage } from "../lib/storage.js";

const DEFAULT = 330;
const MIN = 240;
const MAX_RATIO = 0.62; // el panel nunca se come la transcripción entera
const KEY = "aside";

/** El separador que mueve el ancho del panel lateral. Escribe `--aside` y lo recuerda. */
export function createSplitter(splitter) {
  const current = () => parseInt(getComputedStyle(document.documentElement).getPropertyValue("--aside"), 10) || DEFAULT;

  /** Aplica el ancho, acotado a la ventana. No guarda: eso lo decide quien llama.
   *
   * Durante un reflow la ventana puede reportar ancho 0. Acotar contra eso daría el
   * mínimo y, si además se guardara, se perdería el ancho que eligió el usuario.
   */
  function apply(px) {
    const room = window.innerWidth || 0;
    const max = room > 400 ? Math.round(room * MAX_RATIO) : Infinity;
    const width = Math.round(Math.min(Math.max(px, MIN), max));
    document.documentElement.style.setProperty("--aside", `${width}px`);
    return width;
  }

  /** Aplica y recuerda. Sólo para cambios que pidió el usuario. */
  const set = (px) => storage.set(KEY, apply(px));

  apply(storage.getNumber(KEY, DEFAULT));

  splitter.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    // Capturar el puntero: sin esto, arrastrar rápido lo pierde apenas sale del
    // separador, que tiene 7 px de ancho.
    splitter.setPointerCapture(event.pointerId);
    splitter.dataset.dragging = "";
    document.body.dataset.resizing = "";

    const move = (moveEvent) => set(window.innerWidth - moveEvent.clientX - 3);
    const stop = () => {
      delete splitter.dataset.dragging;
      delete document.body.dataset.resizing;
      splitter.removeEventListener("pointermove", move);
      splitter.removeEventListener("pointerup", stop);
      splitter.removeEventListener("pointercancel", stop);
    };

    splitter.addEventListener("pointermove", move);
    splitter.addEventListener("pointerup", stop);
    splitter.addEventListener("pointercancel", stop);
  });

  splitter.addEventListener("dblclick", () => set(DEFAULT));

  splitter.addEventListener("keydown", (event) => {
    const step = event.shiftKey ? 40 : 12;
    if (event.key === "ArrowLeft") set(current() + step);
    else if (event.key === "ArrowRight") set(current() - step);
    else return;
    event.preventDefault();
  });

  // Achicar la ventana acota el panel, pero no cambia el ancho elegido: al volver a
  // agrandarla se recupera.
  window.addEventListener("resize", () => apply(storage.getNumber(KEY, current())));
}

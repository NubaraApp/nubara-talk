import { storage } from "../lib/storage.js";

const KEY = "respuestas-zoom";
const MIN = 0.8;
const MAX = 2;
const STEP = 0.1;

/** Tamaño de letra del panel de respuestas. Escala la tarjeta entera (texto, metadatos
 *  y botones) para que no quede un texto grande con etiquetas diminutas al lado. Se
 *  guarda en esta máquina. Clic en el porcentaje vuelve al 100 %. */
export function createAnswersZoom({ target, smaller, larger, reset }) {
  const clamp = (v) => Math.min(MAX, Math.max(MIN, Math.round(v * 10) / 10));
  let scale = clamp(storage.getNumber(KEY, 1));

  const apply = () => {
    target.style.setProperty("--answers-zoom", String(scale));
    reset.textContent = `${Math.round(scale * 100)} %`;
    smaller.disabled = scale <= MIN;
    larger.disabled = scale >= MAX;
    storage.set(KEY, scale);
  };

  smaller.addEventListener("click", () => { scale = clamp(scale - STEP); apply(); });
  larger.addEventListener("click", () => { scale = clamp(scale + STEP); apply(); });
  reset.addEventListener("click", () => { scale = 1; apply(); });

  apply();
}

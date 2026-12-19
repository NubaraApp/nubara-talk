import { storage } from "../lib/storage.js";

const KEY = "instrucciones";

/** Las instrucciones del usuario: quién es y cómo quiere que le contesten. Van en cada
 *  pregunta al LLM y se guardan en esta máquina. */
export function createInstructions({ box, card, counter }) {
  const refresh = () => {
    const chars = box.value.trim().length;
    counter.textContent = chars ? `(${chars} caracteres)` : "(vacío)";
  };

  box.value = storage.get(KEY, "");
  // Abierto si ya hay algo escrito: vacío no vale la pena que ocupe lugar.
  card.open = box.value.trim().length > 0;
  refresh();

  box.addEventListener("input", () => {
    refresh();
    storage.set(KEY, box.value);
  });

  return { value: () => box.value };
}

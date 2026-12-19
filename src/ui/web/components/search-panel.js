import { h, render } from "../lib/dom.js";
import { seconds } from "../lib/format.js";

const DEBOUNCE_MS = 250;

/** Buscador de la transcripción. Espera a que el usuario deje de escribir: cada tecla es
 *  una consulta de texto completo contra SQLite. */
export function createSearchPanel({ input, results, onlySession, speakers, onSearch, onOpen }) {
  let timer = null;

  const run = () => {
    const q = input.value.trim();
    if (!q) return render(results);
    onSearch(q, onlySession.checked);
  };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(run, DEBOUNCE_MS);
  });

  return {
    /** Vacía los resultados. Los pide la pantalla al cambiar de reunión: una frase
     *  encontrada en otra reunión no dice nada dentro de esta. */
    clear() {
      clearTimeout(timer);
      input.value = "";
      render(results);
    },

    show(rows) {
      render(
        results,
        rows.map((row) =>
          h(
            "div",
            { class: "list-item", on: { click: () => onOpen(row.session_id) } },
            h("div", { text: row.text }),
            h("small", { text: `${speakers[row.track] || row.track} · ${seconds(row.t_start)}` }),
          ),
        ),
      );
    },
  };
}

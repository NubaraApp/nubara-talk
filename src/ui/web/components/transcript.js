import { toggle } from "../lib/dom.js";
import { plural } from "../lib/format.js";
import { TurnCard, turnId, turnKey } from "./turn.js";

/** Cuánto silencio corta una tanda. Más que esto y la frase vuelve a mostrar quién habla
 *  y a qué hora: retomar después de una pausa larga es empezar algo, no seguir. */
const PAUSA_S = 20;

/** Cuánto puede durar una tanda antes de cortarse igual. Sin este tope, quien habla diez
 *  minutos seguidos queda en un solo bloque sin una sola hora a la vista, y ubicarse
 *  dentro de la reunión se vuelve imposible. */
const TANDA_S = 60;

/** La transcripción y lo que está elegido dentro de ella.
 *
 * Van juntas a propósito: seleccionar es una operación sobre esta lista, y separarlas
 * obligaba a que las dos supieran cómo está armado el DOM de la otra.
 */
export function createTranscript({ container, pane, emptyState, speakers, onSelectionChange, onAsk }) {
  const selected = new Map(); // "pista-índice" -> {track, turn_index}
  let templates = [];
  let lastClicked = null;

  function turnFor(track, index) {
    const existing = document.getElementById(turnId(track, index));
    if (existing) return existing;

    const node = TurnCard({
      track,
      index,
      speaker: speakers[track] || track,
      onToggle: toggleSelect,
    });
    applyTemplates(node);
    container.appendChild(node);
    toggle(emptyState, false);
    return node;
  }

  function applyTemplates(node) {
    node.setTemplates(templates, {
      onPick: toggleSelect,
      // Si la frase ya es parte de una selección, la acción va sobre toda la selección.
      // Si no, va sobre esta sola, sin tocar lo que hubiera elegido antes.
      onAsk: (template, turn) =>
        onAsk(template.id, selected.has(keyOf(turn)) ? [...selected.values()] : [turnKey(turn)]),
    });
  }

  function toggleSelect(node, event) {
    // Shift extiende desde la última frase tocada: elegir un tramo de diálogo de a un
    // clic es tedioso en medio de una reunión.
    if (event?.shiftKey && lastClicked) {
      const nodes = [...container.children];
      const from = nodes.indexOf(lastClicked);
      const to = nodes.indexOf(node);
      if (from !== -1 && to !== -1) {
        for (const turn of nodes.slice(Math.min(from, to), Math.max(from, to) + 1)) select(turn, true);
        lastClicked = node;
        return onSelectionChange(summary());
      }
    }
    select(node, !node.isSelected());
    lastClicked = node;
    onSelectionChange(summary());
  }

  function select(node, on) {
    if (on) selected.set(keyOf(node), turnKey(node));
    else selected.delete(keyOf(node));
    node.setSelected(on);
  }

  function summary() {
    const nodes = [...container.children].filter((turn) => turn.isSelected());
    return {
      count: selected.size,
      keys: [...selected.values()],
      preview: nodes.map((turn) => turn.querySelector(".turn-text").textContent).join(" · "),
      label: plural(selected.size, "frase"),
    };
  }

  const keyOf = (node) => turnId(node.dataset.track, node.dataset.index);

  /** Marca la frase como continuación de la anterior.
   *
   * El detector de turnos corta por silencio, así que una misma intervención llega
   * partida en varias frases: con una tarjeta completa por cada una —nombre, hora y
   * dieciocho píxeles de aire— seguir a quien habla se volvía difícil. Agrupar es sólo
   * visual: cada frase sigue siendo su propia unidad para elegir y para preguntar.
   */
  function markGroup(node) {
    const prev = node.previousElementSibling;
    const inicio = Number(node.dataset.start);
    const fin = Number(prev?.dataset.end ?? prev?.dataset.start ?? 0);
    // Cada frase lleva cuándo empezó su tanda, así no hay que recorrer hacia atrás.
    const tanda = Number(prev?.dataset.tanda ?? 0);
    const cont =
      Boolean(prev) &&
      prev.dataset.track === node.dataset.track &&
      inicio - fin < PAUSA_S &&
      inicio - tanda < TANDA_S;
    node.toggleAttribute("data-cont", cont);
    node.dataset.tanda = cont ? tanda : inicio;
  }

  return {
    /** Crea o actualiza la frase que llega del motor de transcripción. */
    upsert({ track, turn_index, text, t_start, t_end, final }) {
      const node = turnFor(track, turn_index);
      node.setText(text);
      node.setStart(t_start, t_end);
      node.setPartial(!final);
      markGroup(node);
      // Sólo se sigue el final si el usuario ya estaba abajo: si subió a leer algo, se
      // queda donde está.
      const atBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 120;
      if (atBottom) pane.scrollTop = pane.scrollHeight;
      return node;
    },

    setTranslation({ track, turn_index, text }) {
      turnFor(track, turn_index).setTranslation(text);
    },

    /** Pinta una reunión guardada, de cero. */
    load(rows) {
      this.clear();
      for (const row of rows) {
        const node = turnFor(row.track, row.turn_index);
        node.setText(row.text);
        node.setStart(row.t_start, row.t_end);
        node.setTranslation(row.text_trad);
        node.setPartial(row.status !== "confirmed");
        markGroup(node);
      }
    },

    clear() {
      container.replaceChildren();
      selected.clear();
      lastClicked = null;
      toggle(emptyState, true);
      onSelectionChange(summary());
    },

    /** Las plantillas llegan al conectar, que puede ser después de pintar frases. */
    setTemplates(next) {
      templates = next;
      for (const node of container.children) applyTemplates(node);
    },

    clearSelection() {
      for (const node of container.children) node.setSelected(false);
      selected.clear();
      lastClicked = null;
      onSelectionChange(summary());
    },

    /** Elige lo último que se dijo.
     *
     * Se compara por `t_start` y no por posición en el DOM: las frases se crean cuando
     * llega su primer parcial, y dos pistas no siempre transcriben en el mismo orden.
     * Tampoco se filtra por pista: el micrófono levanta también la voz de la sala, así
     * que quedarse con `sys` termina contestando algo del principio de la reunión.
     */
    selectLast() {
      const last = [...container.children].reduce(
        (best, node) =>
          !best || Number(node.dataset.start || 0) >= Number(best.dataset.start || 0) ? node : best,
        null,
      );
      if (!last) return null;
      this.clearSelection();
      select(last, true);
      lastClicked = last;
      onSelectionChange(summary());
      last.scrollIntoView({ block: "center" });
      return last;
    },

    selection: summary,

    /** Lo que dicen las frases `keys`, como lo arma el sidecar. Es el título que lleva
     *  una respuesta mientras espera: el de verdad llega cuando empieza a escribirse. */
    textOf(keys) {
      return keys
        .map(({ track, turn_index }) => {
          const node = document.getElementById(turnId(track, turn_index));
          const text = node?.querySelector(".turn-text").textContent;
          return text ? `${speakers[track] || track}: ${text}` : null;
        })
        .filter(Boolean)
        .join("\n");
    },

    /** Cuántas frases hay pintadas. Lo usa el resumen automático: pedir un resumen de
     *  una reunión sin nada dicho sólo devuelve un error. */
    count: () => container.children.length,
  };
}

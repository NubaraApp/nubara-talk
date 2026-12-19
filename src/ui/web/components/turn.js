import { h } from "../lib/dom.js";
import { seconds } from "../lib/format.js";
import { Button } from "./ui/button.js";
import { Separator } from "./ui/separator.js";

/** Una frase de la transcripción.
 *
 * El nodo lleva su pista y su índice en `dataset`: quien lo tenga en la mano sabe a qué
 * turno corresponde sin leer el `id` ni las clases.
 */
export function TurnCard({ track, index, speaker, onToggle }) {
  const text = h("div", { class: "turn-text" });
  const translation = h("div", { class: "turn-translation" });
  const time = h("span", { class: "turn-time" });
  const actions = h("div", { class: "turn-actions" });

  const node = h(
    "article",
    {
      class: "turn",
      id: turnId(track, index),
      dataset: { track, index },
      on: { click: (event) => onToggle(node, event) },
    },
    actions,
    h("div", { class: "turn-speaker" }, h("b", { text: speaker }), time),
    text,
    translation,
  );

  node.setText = (value) => (text.textContent = value);
  node.setTranslation = (value) => (translation.textContent = value || "");
  node.setStart = (value, end) => {
    node.dataset.start = value;
    // El final también viaja en el nodo: agrupar frases seguidas necesita saber cuánto
    // silencio hubo entre una y la siguiente, no sólo cuándo empezaron.
    if (end != null) node.dataset.end = end;
    time.textContent = seconds(value);
  };
  node.setPartial = (partial) => node.toggleAttribute("data-partial", partial);
  node.setSelected = (on) => node.toggleAttribute("data-selected", on);
  node.isSelected = () => node.hasAttribute("data-selected");

  /** Las acciones viven encima de la frase y aparecen al pasar el mouse: es donde ya
   *  está mirando el usuario. Se rearman cuando llegan las plantillas. */
  node.setTemplates = (templates, { onPick, onAsk }) => {
    actions.replaceChildren(
      Button({
        label: "✓",
        variant: "inverted",
        size: "icon",
        title: "Sumar esta frase a la selección",
        onClick: (event) => {
          event.stopPropagation();
          onPick(node, event);
        },
      }),
      ...(templates.length ? [Separator({ orientation: "vertical" })] : []),
      ...templates.map((template) =>
        Button({
          label: template.corto || template.nombre,
          title: template.descripcion || "",
          variant: "inverted",
          onClick: (event) => {
            event.stopPropagation();
            onAsk(template, node);
          },
        }),
      ),
    );
  };

  return node;
}

export const turnId = (track, index) => `${track}-${index}`;
export const turnKey = (node) => ({ track: node.dataset.track, turn_index: Number(node.dataset.index) });

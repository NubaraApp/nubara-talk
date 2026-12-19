import { h } from "../lib/dom.js";
import { clockTime, plural, sessionLabel, toDate } from "../lib/format.js";

/** Un renglón de la lista de reuniones. */
export function MeetingItem(row, { recording = false, onOpen }) {
  // El título lo escribe el resumen. Sin resumir no hay de qué agarrarse más que la
  // hora, así que la hora pasa a ser el nombre — y entonces la columna de la derecha
  // sobra, porque diría lo mismo dos veces en el mismo renglón.
  const title = (row.title || "").trim();
  const date = toDate(row.started_at);
  const name = title || sessionLabel(row);
  const state = recording ? " · grabando" : row.ended_at ? "" : " · abierta";

  return h(
    "div",
    {
      class: "meeting",
      dataset: { recording: recording || null },
      title: `${name}\n${row.id}`,
      on: { click: () => onOpen(row.id) },
    },
    h("span", { class: "meeting-icon", "aria-hidden": "true" }),
    h(
      "div",
      { class: "truncate" },
      h("div", { class: "meeting-name truncate", text: name }),
      h("small", { text: `Yo · ${plural(row.segmentos, "segmento")}${state}` }),
    ),
    h("span", { class: "meeting-time", text: title && date ? clockTime(date) : "" }),
  );
}

import { h, render, toggle } from "../lib/dom.js";
import { dayLabel, sessionLabel, toDate } from "../lib/format.js";
import { MeetingItem } from "./meeting-item.js";

/** La pantalla de inicio: las reuniones que ya hay, agrupadas por día, y el aviso de la
 *  que se está grabando ahora. */
export function createMeetingsScreen({ list, empty, query, liveBanner, liveText, onOpen, getState }) {
  let sessions = [];

  const matches = (row, needle) =>
    !needle ||
    (row.title || "").toLowerCase().includes(needle) ||
    sessionLabel(row).toLowerCase().includes(needle);

  function render_() {
    const { running, sessionId } = getState();
    const needle = query.value.trim().toLowerCase();
    const rows = sessions.filter((row) => matches(row, needle));

    empty.textContent = needle
      ? "Ninguna reunión coincide con eso."
      : "Todavía no hay reuniones. Dale a Nueva reunión y empezá a grabar.";
    toggle(empty, rows.length === 0);

    let day = null;
    const children = [];
    for (const row of rows) {
      const label = dayLabel(toDate(row.started_at));
      if (label !== day) {
        day = label;
        children.push(h("div", { class: "meeting-day", text: label }));
      }
      children.push(MeetingItem(row, { recording: running && row.id === sessionId, onOpen }));
    }
    render(list, children);

    // La sesión recién creada todavía no está en el listado que mandó el sidecar: el
    // aviso de que hay algo grabando no puede esperar a la próxima consulta.
    const live = running && sessionId ? find(sessionId) : null;
    toggle(liveBanner, Boolean(running && sessionId));
    liveText.textContent = live
      ? `${(live.title || "").trim() || sessionLabel(live)} · ${live.segmentos} segmentos`
      : "recién empezada";
  }

  const find = (id) => sessions.find((row) => row.id === id) || null;

  query.addEventListener("input", render_);

  return {
    setSessions(rows) {
      sessions = rows;
      render_();
    },
    refresh: render_,
    find,
    /** Nombre de una reunión, para el encabezado. */
    nameOf(id) {
      const row = find(id);
      return row ? (row.title || "").trim() || sessionLabel(row) : "";
    },
  };
}

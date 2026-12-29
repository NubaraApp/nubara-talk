/** Elegir qué se captura: un monitor o una ventana, con miniaturas. Ver ADR-058.
 *
 * Vale para Explicar pantalla y para Compartir pantalla. Sólo existe en el anfitrión: el
 * botón aparece cuando el sidecar dice qué fuente está elegida, y a un visor no se lo dice.
 */
import { h, render } from "../lib/dom.js";

const GROUPS = [
  { title: "Monitores", match: (row) => row.tipo === "monitor" },
  {
    title: "Navegador",
    hint: "Cada ventana aparece con el título de su pestaña activa, y se captura la pestaña que tenga al frente. Para fijar una sola, separala en su propia ventana.",
    match: (row) => row.tipo === "ventana" && row.navegador,
  },
  { title: "Otras ventanas", match: (row) => row.tipo === "ventana" && !row.navegador },
];

/** La miniatura llega en base64; la CSP sólo deja imágenes `blob:`. */
function toUrl(base64) {
  const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
}

export function createSourcePicker({ button, label, dialog, body, refresh, send }) {
  let current = null;
  let urls = [];

  function clear() {
    urls.forEach((url) => URL.revokeObjectURL(url));
    urls = [];
    render(body);
  }

  const note = (text) => render(body, h("p", { class: "source-hint", text }));

  function load() {
    clear();
    note(send({ type: "screen_sources" }) ? "Buscando pantallas y ventanas…" : "Sin conexión con el sidecar. Probá de nuevo en un momento.");
  }

  function open() {
    if (!dialog.open) dialog.showModal();
    load();
  }

  function card(row) {
    let thumb = "Sin vista previa";
    if (row.imagen) {
      const url = toUrl(row.imagen);
      urls.push(url);
      thumb = h("img", { src: url, alt: "" });
    }
    return h(
      "button",
      {
        class: "source-card",
        type: "button",
        title: row.nombre,
        "aria-pressed": String(isCurrent(row)),
        on: {
          click: () => {
            if (send({ type: "screen_source", id: row.id })) dialog.close();
            else note("Sin conexión con el sidecar. Probá de nuevo en un momento.");
          },
        },
      },
      h("span", { class: "source-thumb" }, thumb),
      h("b", { class: "truncate", text: row.nombre }),
      h("small", { class: "truncate", text: row.app || row.detalle || "" }),
    );
  }

  // Sin nada elegido se usa el principal, y es esa la tarjeta que se marca.
  const isCurrent = (row) =>
    current?.id ? row.id === current.id : row.tipo === "monitor" && row.nombre.endsWith("(principal)");

  button.addEventListener("click", open);
  refresh.addEventListener("click", load);
  dialog.addEventListener("close", clear);

  return {
    open,
    setCurrent(source) {
      current = source;
      button.classList.remove("hidden");
      label.textContent = `Pantalla: ${source.nombre}`;
    },
    setSources(msg) {
      if (!dialog.open) return;
      clear();
      if (msg.error) return void note(msg.error);
      if (msg.source) current = msg.source;
      const sections = GROUPS.flatMap(({ title, hint, match }) => {
        const rows = msg.rows.filter(match);
        if (!rows.length) return [];
        return [
          h("h3", { class: "source-group", text: title }),
          hint ? h("p", { class: "source-hint", text: hint }) : null,
          h("div", { class: "source-grid" }, rows.map(card)),
        ];
      });
      if (!sections.length) return void note("No se encontró ninguna pantalla para capturar.");
      render(body, sections);
    },
  };
}

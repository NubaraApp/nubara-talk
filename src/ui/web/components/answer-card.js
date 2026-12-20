import { h } from "../lib/dom.js";
import { renderMarkdown } from "../lib/markdown.js";
import { Tag } from "./ui/tag.js";

/** Tarjeta de una respuesta del LLM.
 *
 * Guarda en `dataset` a qué frases contestaba y de qué respuesta cuelga: es lo que
 * necesita el botón de ampliar para volver a preguntar sobre lo mismo.
 */
export function AnswerCard(data, { templateName, templateTag }) {
  const meta = h("div", { class: "answer-meta" });
  const body = h("div", { class: "prose" });
  const actions = h("div", { class: "answer-actions" });

  const node = h("div", { class: "answer", dataset: { fresh: true } }, meta, body, actions);

  node.setMeta = (values) =>
    meta.replaceChildren(...metaParts(values, templateName, templateTag(values.template)));
  node.setBody = (text) => renderMarkdown(body, text);
  node.setActions = (buttons) => actions.replaceChildren(...buttons);
  node.text = () => body.textContent;

  node.setData = (values) => {
    node.dataset.turnos = values.turnos || JSON.stringify(values.keys || []);
    node.dataset.id = values.id || "";
    node.dataset.template = values.template || "";
    // Lo que se preguntó. La ampliación de la pantalla lo vuelve a mandar: sin frases
    // elegidas, es lo único que dice qué se quería de la captura.
    node.dataset.pregunta = values.pregunta || "";
    // De qué respuesta cuelga: si el panel se recarga mientras se escribe, es por lo que
    // vuelve a encontrar su grupo.
    node.dataset.parent = values.parent_id || "";
    // La etiqueta queda en el nodo: es por lo que filtra el panel.
    node.dataset.tag = templateTag(values.template);
    node.toggleAttribute("data-expanded", Boolean(values.parent_id));
  };

  /** Las frases a las que contestaba. Una respuesta vieja puede no haberlas guardado. */
  node.keys = () => {
    try {
      return JSON.parse(node.dataset.turnos || "[]");
    } catch {
      return [];
    }
  };

  /** Mientras el modelo escribe, el texto se pinta crudo y sin acciones. */
  node.setPending = (pending, label = "pensando…") => {
    node.toggleAttribute("data-pending", pending);
    if (pending) body.textContent = label;
  };

  node.appendChunk = (text) => {
    if (node.dataset.streaming !== "1") {
      body.textContent = "";
      node.dataset.streaming = "1";
    }
    body.textContent += text;
  };

  node.setData(data);
  node.setMeta(data);
  node.setBody(data.text || "");
  return node;
}

/** De qué tipo es la respuesta, qué CLI contestó, en qué idioma y cuánto tardó. La
 *  hora la dice el grupo. */
function metaParts(data, templateName, tag) {
  const origin = data.local ? `${data.cli} · local` : null;
  const lang = data.idioma || data.lang || "";
  // Recién pedida, el sidecar todavía no dijo qué modelo la va a escribir.
  if (!data.cli) {
    return [Tag({ tag }), h("span", { class: "answer-meta-template", text: templateName(data.template) })];
  }
  const elapsed =
    data.elapsed !== undefined ? ` · ${data.elapsed.toFixed(1)}s` : data.created_at ? "" : " · escribiendo…";

  return [
    Tag({ tag }),
    h("span", { class: "answer-meta-template", text: templateName(data.template) }),
    h(
      "span",
      {},
      // Que se vea antes de leer si el texto salió de la máquina o viajó a un proveedor.
      origin || h("span", { class: "answer-meta-remote", text: `${data.cli} · remota` }),
      `${lang ? ` · en ${lang}` : ""}${elapsed}`,
    ),
  ];
}

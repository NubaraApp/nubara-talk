import { h } from "../lib/dom.js";
import { renderMarkdown } from "../lib/markdown.js";
import { Tag } from "./ui/tag.js";
import { toast, toastOk } from "./ui/toast.js";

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
  // El texto tal como lo escribió el modelo. Copiar y ampliar usan éste y no lo pintado:
  // lo pintado ya perdió los ``` y la sangría del código.
  let raw = "";
  const copied = (ok) => (ok ? toastOk("Código copiado.") : toast("El portapapeles no dejó copiar."));
  const paint = () => renderMarkdown(body, raw, { onCopy: copied });

  node.setBody = (text) => {
    raw = text || "";
    paint();
  };
  node.setActions = (buttons) => actions.replaceChildren(...buttons);
  node.text = () => raw;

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
    if (pending) {
      raw = "";
      body.textContent = label;
    }
  };

  // Mientras escribe se pinta con formato, así el código ya se lee como código. Se
  // repinta a lo sumo una vez por cuadro: los trozos llegan de a pocas letras.
  let frame = 0;
  node.appendChunk = (text) => {
    if (node.dataset.streaming !== "1") {
      raw = "";
      node.dataset.streaming = "1";
    }
    raw += text;
    if (!frame) {
      frame = requestAnimationFrame(() => {
        frame = 0;
        paint();
      });
    }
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

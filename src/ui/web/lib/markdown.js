import { h } from "./dom.js";

/** Pinta el poco markdown que los modelos usan de verdad.
 *
 * No es un renderizador de markdown: son negritas, código y viñetas. El texto entra como
 * texto —nunca como HTML—, así que la respuesta del modelo no puede meter etiquetas en
 * el documento.
 */
export function renderMarkdown(container, text) {
  container.replaceChildren();
  let list = null;

  for (const raw of String(text || "").split("\n")) {
    const line = raw.trimEnd();

    const bullet = line.match(/^\s*[*-]\s+(.*)$/);
    if (bullet) {
      if (!list) container.appendChild((list = h("ul")));
      list.appendChild(inline("li", bullet[1]));
      continue;
    }

    list = null;
    if (!line.trim()) continue;

    // Un renglón que es todo negrita es un título de sección, no un párrafo en negrita.
    // El resumen viene con seis de estos y sin separarlos se lee como un bloque solo.
    const heading = line.trim().match(/^\*\*(.+?)\*\*:?$/);
    container.appendChild(heading ? h("h4", { text: heading[1] }) : inline("p", line));
  }

  return container;
}

/** Un renglón con sus negritas y su código, armado nodo por nodo. */
function inline(tag, text) {
  const node = h(tag);
  const pattern = /\*\*(.+?)\*\*|`([^`]+)`/g;
  let cursor = 0;

  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) node.append(text.slice(cursor, match.index));
    node.append(
      match[1] !== undefined ? h("strong", { text: match[1] }) : h("code", { text: match[2] }),
    );
    cursor = match.index + match[0].length;
  }

  node.append(text.slice(cursor));
  return node;
}

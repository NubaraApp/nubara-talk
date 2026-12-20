import { h } from "./dom.js";
import { highlight } from "./highlight.js";

/** Pinta el poco markdown que los modelos usan de verdad.
 *
 * No es un renderizador de markdown completo: títulos, negritas, código, viñetas, listas
 * numeradas, bloques de código con colores y la notación matemática simple que se cuela
 * en las complejidades (`$O(n \log n)$`). El texto entra como texto —nunca como HTML—,
 * así que la respuesta del modelo no puede meter etiquetas en el documento.
 *
 * Aguanta texto a medio escribir: un bloque de código sin cerrar se pinta como bloque
 * igual. Es lo que permite formatear mientras el modelo escribe.
 */
export function renderMarkdown(container, text, { onCopy } = {}) {
  container.replaceChildren();
  let list = null;
  let listTag = "";
  let code = null; // { lang, lines } mientras se está dentro de un bloque ```

  const closeList = () => {
    list = null;
    listTag = "";
  };
  const openList = (tag) => {
    if (!list || listTag !== tag) {
      container.appendChild((list = h(tag)));
      listTag = tag;
    }
    return list;
  };

  for (const raw of String(text || "").split("\n")) {
    const fence = raw.match(/^(\s*)(```|~~~)\s*([\w+#.-]*)\s*$/);
    if (code) {
      if (fence && !fence[3]) {
        container.appendChild(codeBlock(code.lang, code.lines.join("\n"), onCopy));
        code = null;
      } else {
        // Un bloque dentro de una lista viene sangrado entero: esa sangría no es del
        // código.
        const body = raw.startsWith(code.indent) ? raw.slice(code.indent.length) : raw.trimStart();
        code.lines.push(body.replace(/\s+$/, ""));
      }
      continue;
    }
    if (fence) {
      closeList();
      code = { lang: fence[3], lines: [], indent: fence[1] };
      continue;
    }

    const line = raw.trimEnd();

    const bullet = line.match(/^\s*[*-]\s+(.*)$/);
    if (bullet) {
      openList("ul").appendChild(inline("li", bullet[1]));
      continue;
    }
    const numbered = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    if (numbered) {
      const ol = openList("ol");
      if (!ol.children.length && numbered[1] !== "1") ol.setAttribute("start", numbered[1]);
      ol.appendChild(inline("li", numbered[2]));
      continue;
    }

    // Una línea en blanco no corta una lista: los modelos separan así los puntos largos.
    if (!line.trim()) continue;
    closeList();

    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      container.appendChild(h("hr"));
      continue;
    }

    // `# Título` y también un renglón que es todo negrita: es un título de sección, no un
    // párrafo en negrita. El resumen viene con seis de estos y sin separarlos se lee
    // como un bloque solo.
    const hashes = line.match(/^\s*#{1,6}\s+(.*?)\s*#*$/);
    // Sólo si es corto: un párrafo entero en negrita es énfasis, no un título.
    const bold = line.trim().length <= 70 && line.trim().match(/^\*\*(.+?)\*\*:?$/);
    if (hashes || bold) {
      container.appendChild(inline("h4", (hashes ? hashes[1] : bold[1]).replace(/\*\*/g, "")));
      continue;
    }
    container.appendChild(inline("p", line));
  }

  if (code) container.appendChild(codeBlock(code.lang, code.lines.join("\n"), onCopy, true));
  return container;
}

/** Un bloque de código: el lenguaje y un botón para copiarlo arriba, el código abajo
 *  con su sangría intacta y con colores. */
function codeBlock(lang, source, onCopy, open = false) {
  const pre = h("pre", { class: "code-block-body" });
  const codeNode = h("code");
  for (const { type, text } of highlight(source, lang)) {
    codeNode.append(type ? h("span", { class: `tok-${type}`, text }) : text);
  }
  pre.append(codeNode);

  const copy = h("button", {
    class: "code-block-copy",
    type: "button",
    title: "Copia sólo este código",
    text: "Copiar código",
    on: {
      click: () =>
        navigator.clipboard
          .writeText(source)
          .then(() => onCopy?.(true))
          .catch(() => onCopy?.(false)),
    },
  });

  return h(
    "div",
    { class: "code-block", dataset: { open } },
    h("div", { class: "code-block-head" }, h("span", { text: lang || "código" }), copy),
    pre,
  );
}

/** `$O(n \log n)$` → `O(n log n)`: lo poco de LaTeX que se cuela en una complejidad. */
const LATEX = [
  [/\\(?:log|ln|sqrt|max|min|sum)\b/g, (m) => m.slice(1)],
  [/\\cdot|\\times/g, "·"],
  [/\\le(?:q)?\b/g, "≤"],
  [/\\ge(?:q)?\b/g, "≥"],
  [/\\neq?\b/g, "≠"],
  [/\\(?:to|rightarrow|implies)\b/g, "→"],
  [/\\infty/g, "∞"],
  [/\\[lc]?dots/g, "…"],
  [/\\text\{([^}]*)\}|\\mathrm\{([^}]*)\}/g, (_, a, b) => a ?? b],
  [/\\_/g, "_"],
  [/\\([{}])/g, "$1"],
  [/\^\{([^}]*)\}/g, "^$1"],
  [/_\{([^}]*)\}/g, "_$1"],
  [/\\,|\\;|\\!|\\ /g, " "],
];
const math = (text) => LATEX.reduce((out, [pattern, to]) => out.replace(pattern, to), text);

/** Un renglón con sus negritas, su código y su matemática, armado nodo por nodo. */
function inline(tag, text) {
  const node = h(tag);
  const pattern = /\*\*(.+?)\*\*|`([^`]+)`|\$([^$\n]+)\$/g;
  let cursor = 0;

  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) node.append(text.slice(cursor, match.index));
    if (match[1] !== undefined) node.append(h("strong", { text: math(match[1]).replace(/\$/g, "") }));
    else if (match[2] !== undefined) node.append(h("code", { text: match[2] }));
    else node.append(h("span", { class: "math", text: math(match[3]) }));
    cursor = match.index + match[0].length;
  }

  node.append(text.slice(cursor));
  return node;
}

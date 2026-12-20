/** Colores para el código que escriben los modelos.
 *
 * No es un analizador de ningún lenguaje: separa comentarios, cadenas, números,
 * palabras clave, tipos y llamadas, que es lo que hace falta para leer de un vistazo una
 * solución de entrevista. Sin dependencias, porque la app funciona sin internet. Devuelve
 * trozos de texto con su tipo: quien los pinta los mete como texto, nunca como HTML.
 */

const KEYWORDS = {
  python: `and as assert async await break class continue def del elif else except finally
    for from global if import in is lambda nonlocal not or pass raise return try while with
    yield match case None True False self`,
  js: `async await break case catch class const continue debugger default delete do else
    export extends finally for function if import in instanceof let new of return static
    super switch this throw try typeof var void while yield null undefined true false
    interface type enum implements private public protected readonly as`,
  c: `auto break case catch class const continue default delete do else enum explicit
    extern final for friend goto if inline namespace new noexcept operator override private
    protected public return sizeof static struct switch template this throw try typedef
    typename union using virtual volatile while abstract extends implements import package
    interface instanceof synchronized throws var val fun when is in object let mut fn impl
    trait pub use mod match loop where self Self crate func go defer chan select range map
    struct type nil null true false NULL nullptr`,
  sql: `select from where and or not insert into values update set delete create table join
    left right inner outer on group by order having limit as distinct count sum avg min max
    null is in like between case when then else end`,
};

const TYPES = `int float str bool list dict set tuple bytes object void char short long double
  boolean string number any never unknown byte usize isize u8 u16 u32 u64 i8 i16 i32 i64
  f32 f64 rune error vector size_t auto`;

const words = (text) => new Set(text.split(/\s+/).filter(Boolean));
const KEYWORD_SETS = Object.fromEntries(
  Object.entries(KEYWORDS).map(([family, list]) => [family, words(list)]),
);
const TYPE_SET = words(TYPES);

/** A qué familia se parece un lenguaje: decide los comentarios y las palabras clave. */
function family(lang) {
  const name = (lang || "").toLowerCase();
  if (["py", "python", "python3", "rb", "ruby", "sh", "bash", "shell", "zsh"].includes(name)) {
    return "python";
  }
  if (["js", "javascript", "ts", "typescript", "jsx", "tsx", "node"].includes(name)) return "js";
  if (["sql", "postgres", "mysql", "sqlite"].includes(name)) return "sql";
  if (!name) return "python";
  return "c";
}

/** Las piezas que se reconocen, en orden de prioridad. Cada una es una regex con `y`. */
function rules(fam) {
  const lineComment = fam === "python" ? /#[^\n]*/y : fam === "sql" ? /--[^\n]*/y : /\/\/[^\n]*/y;
  return [
    ["comment", lineComment],
    ["comment", fam === "python" || fam === "sql" ? null : /\/\*[\s\S]*?(?:\*\/|$)/y],
    ["string", /"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)/y],
    ["string", /[fFrRbBuU]{0,2}"(?:\\.|[^"\\\n])*"?|[fFrRbBuU]{0,2}'(?:\\.|[^'\\\n])*'?/y],
    ["string", fam === "js" ? /`(?:\\.|[^`\\])*`?/y : null],
    ["decorator", /@[A-Za-z_][\w.]*/y],
    ["number", /\b(?:0[xX][\da-fA-F_]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)\b/y],
    ["word", /[A-Za-z_$][\w$]*/y],
    ["punct", /[{}()[\];,.:]/y],
    ["operator", /[+\-*/%=<>!&|^~?]+/y],
    ["space", /\s+/y],
  ].filter(([, pattern]) => pattern);
}

/** Parte el código en trozos `{ type, text }`. `type` vacío es texto sin color. */
export function highlight(code, lang) {
  const fam = family(lang);
  const keywords = KEYWORD_SETS[fam];
  const list = rules(fam);
  const tokens = [];
  let cursor = 0;

  const push = (type, text) => {
    const last = tokens[tokens.length - 1];
    if (last && last.type === type) last.text += text;
    else tokens.push({ type, text });
  };

  while (cursor < code.length) {
    let matched = false;
    for (const [type, pattern] of list) {
      pattern.lastIndex = cursor;
      const match = pattern.exec(code);
      if (!match || !match[0]) continue;
      const text = match[0];
      cursor += text.length;
      matched = true;

      if (type !== "word") {
        push(type === "space" || type === "punct" ? "" : type, text);
        break;
      }
      const lookup = fam === "sql" ? text.toLowerCase() : text;
      if (keywords.has(lookup)) push("keyword", text);
      else if (TYPE_SET.has(text) || /^[A-Z][a-z0-9]\w*$/.test(text)) push("type", text);
      else if (/^\s*\(/.test(code.slice(cursor, cursor + 40))) push("function", text);
      else push("", text);
      break;
    }
    if (!matched) push("", code[cursor++]);
  }
  return tokens;
}

/** Utilidades de DOM. Es el piso sobre el que se escriben todos los componentes.
 *
 * Sin framework, la alternativa a esto es `innerHTML` con plantillas de texto: rápido de
 * escribir y una puerta abierta a inyectar HTML con el texto del modelo o de la
 * transcripción. Acá se arman nodos, y el texto entra siempre como texto.
 */

/** Crea un elemento.
 *
 * `props` acepta `class`, `text`, `dataset`, `on` (mapa de eventos) y cualquier
 * atributo suelto; un valor `null`/`undefined`/`false` no escribe el atributo, que es lo
 * que permite pasar variantes opcionales sin un `if` alrededor.
 */
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  const { class: className, text, dataset, on, ...attrs } = props || {};

  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);

  for (const [key, value] of Object.entries(dataset || {})) {
    if (value === undefined || value === null || value === false) continue;
    node.dataset[key] = value === true ? "" : String(value);
  }

  for (const [event, handler] of Object.entries(on || {})) {
    if (handler) node.addEventListener(event, handler);
  }

  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    node.setAttribute(name, value === true ? "" : String(value));
  }

  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

export const el = (id) => document.getElementById(id);

/** Vacía un contenedor y le pone lo que venga. Reemplaza al `innerHTML = ""` de siempre. */
export function render(container, ...children) {
  container.replaceChildren(...children.flat().filter(Boolean));
  return container;
}

/** Muestra u oculta sin tocar el `display` que le corresponda al elemento. */
export function toggle(node, visible) {
  node.classList.toggle("hidden", !visible);
  return node;
}

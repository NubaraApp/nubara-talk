import { h } from "../../lib/dom.js";

const LIFETIME_MS = 6000;

/** Aviso efímero. Es la única forma en que la interfaz dice "eso no se pudo". */
export function toast(message, { variant } = {}) {
  const node = h("div", { class: "toast", dataset: { variant }, text: message });
  document.body.appendChild(node);
  setTimeout(() => node.remove(), LIFETIME_MS);
  return node;
}

export const toastOk = (message) => toast(message, { variant: "success" });

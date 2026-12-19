import { h } from "../../lib/dom.js";

export function Separator({ orientation = "horizontal" } = {}) {
  return h("div", { class: "separator", role: "separator", dataset: { orientation } });
}

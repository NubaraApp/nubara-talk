/** Repuebla un `<select>` conservando el valor elegido si sigue existiendo.
 *
 * `options` es una lista de `{value, label, disabled}`.
 */
import { h } from "../../lib/dom.js";

export function setOptions(select, options) {
  const previous = select.value;
  select.replaceChildren(
    ...options.map((option) =>
      h("option", {
        value: option.value,
        text: option.label,
        disabled: option.disabled || null,
      }),
    ),
  );
  if (options.some((option) => option.value === previous)) select.value = previous;
  return select;
}

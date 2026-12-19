/** Punto de estado: sin estado (apagado), "online" o "recording". El latido lo pone el
 *  CSS a partir del atributo. */
export function setDotState(dot, state) {
  if (state) dot.dataset.state = state;
  else delete dot.dataset.state;
  return dot;
}

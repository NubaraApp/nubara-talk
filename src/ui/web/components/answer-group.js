import { h } from "../lib/dom.js";
import { answerTime } from "../lib/format.js";

/** Un grupo es una pregunta: la respuesta corta y su ampliación.
 *
 * Sin agrupar, el panel es una pila de tarjetas parecidas donde no se ve dónde termina
 * una y empieza la otra — justo lo que hay que ver cuando se piden varias seguidas.
 */
export function AnswerGroup(data) {
  const number = h("span", { class: "answer-group-number" });
  const quote = h("span", { class: "answer-group-quote truncate" });
  const time = h("span", { class: "answer-group-time" });
  const cards = h("div", { class: "answer-group-cards" });

  const node = h(
    "details",
    {
      class: "answer-group",
      dataset: { collapsible: true, root: data.parent_id ? String(data.parent_id) : String(data.id || "") },
      open: true,
    },
    h("summary", {}, number, quote, time),
    cards,
  );

  node.setHead = (values) => {
    // Si la respuesta salió de una pregunta escrita a mano, el título del grupo es la
    // pregunta: es lo que uno busca al volver, no el fragmento del que salió.
    const pregunta = (values.pregunta || "").trim();
    quote.textContent = pregunta || values.fragmento || "sin fragmento";
    quote.title = pregunta ? `${pregunta}\n\n${values.fragmento || ""}`.trim() : values.fragmento || "";
    quote.toggleAttribute("data-question", Boolean(pregunta));
    time.textContent = answerTime(values);
  };

  node.setNumber = (value) => (number.textContent = `#${value}`);
  // Dentro del grupo manda el orden de lectura: primero la corta, debajo la ampliación.
  node.addCard = (card) => cards.appendChild(card);
  node.isEmpty = () => cards.children.length === 0;

  node.setHead(data);
  return node;
}

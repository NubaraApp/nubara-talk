import { h, render, toggle } from "../lib/dom.js";
import { Button } from "./ui/button.js";
import { setOptions } from "./ui/select.js";
import { bindDropdown } from "./ui/dropdown-menu.js";
import { Tag } from "./ui/tag.js";

/** La barra de la reunión.
 *
 * Junta las dos formas de pedirle algo al LLM: las recetas —las plantillas de
 * `config/prompts.yaml`, de un clic sobre lo que esté elegido— y un campo donde
 * escribir cualquier otra cosa. Antes esto era la barra de la selección, que sólo
 * aparecía con frases elegidas y no dejaba preguntar nada que no tuviera botón.
 * Ver ADR-039.
 */
export function createComposer({
  root,
  chips,
  recipes,
  recipesList,
  input,
  send,
  selectionChip,
  cli,
  idioma,
  onAsk,
  onQuestion,
  onSummarize,
  onScreen,
  onClear,
}) {
  bindDropdown(recipes);

  let selection = { count: 0, label: "", preview: "" };

  const question = () => {
    const text = input.value.trim();
    if (!text) return input.focus();
    onQuestion(text);
    input.value = "";
  };

  send.addEventListener("click", question);
  input.addEventListener("keydown", (event) => {
    // ↵ manda; ⇧↵ no hace nada especial porque el campo es de un renglón: una pregunta
    // sobre lo que se acaba de decir es corta por definición.
    if (event.key === "Enter") {
      event.preventDefault();
      question();
    }
  });

  selectionChip.addEventListener("click", onClear);

  /** Cierra el menú antes de disparar: si no, queda abierto tapando la respuesta. */
  const fromMenu = (run) => () => {
    recipes.open = false;
    run();
  };

  return {
    /** Las recetas que van de un clic sobre lo elegido. Son las mismas que aparecen
     *  encima de cada frase, para que el mismo nombre haga siempre lo mismo. */
    setTemplates(templates) {
      render(
        chips,
        templates.map((template) =>
          Button({
            label: template.corto || template.nombre,
            title: template.descripcion || "",
            size: "sm",
            onClick: () => onAsk(template.id),
          }),
        ),
      );
    },

    /** El menú de todas las recetas: nombre largo, descripción y etiqueta. Los chips
     *  de arriba entran de a cuatro o cinco; acá está el catálogo completo, con lo que
     *  hace cada una escrito al lado. */
    setRecipes(templates) {
      const sobreLoElegido = templates.filter((template) => !template.alcance || template.alcance === "fragmento");
      const sobreLaReunion = templates.filter((template) => template.alcance === "sesion");
      const sobreLaPantalla = templates.filter((template) => template.alcance === "pantalla");

      render(
        recipesList,
        [
          sobreLoElegido.length ? h("p", { class: "recipes-group", text: "Sobre lo elegido" }) : null,
          ...sobreLoElegido.map((template) => recipeRow(template, fromMenu(() => onAsk(template.id)))),
          sobreLaReunion.length ? h("p", { class: "recipes-group", text: "Sobre la reunión entera" }) : null,
          ...sobreLaReunion.map((template) => recipeRow(template, fromMenu(onSummarize))),
          sobreLaPantalla.length ? h("p", { class: "recipes-group", text: "Sobre la pantalla" }) : null,
          ...sobreLaPantalla.map((template) => recipeRow(template, fromMenu(onScreen))),
        ].filter(Boolean),
      );
    },

    /** Qué modelo contesta. Se ve antes de mandar nada si el texto sale de la máquina.
     *  El que no está listo aparece igual, apagado: que falte se ve, y en Ajustes ▸
     *  Modelos se arregla. Ver ADR-044. */
    setClis(clis) {
      setOptions(
        cli,
        clis.map((option) => ({
          value: option.id,
          label: `${option.nombre || option.id} · ${option.local ? "local" : "remoto"}${
            option.installed ? "" : " (no está listo)"
          }`,
          disabled: !option.installed,
        })),
      );
      const usable = clis.find((option) => option.installed);
      if (usable) cli.value = usable.id;
    },

    /** Lo elegido viaja como un adjunto de la barra: se ve qué se está por mandar y se
     *  saca de un clic. Sin nada elegido, la pregunta va sobre la reunión. */
    setSelection(next) {
      selection = next;
      toggle(selectionChip, next.count > 0);
      selectionChip.textContent = next.count ? `${next.label} ✕` : "";
      selectionChip.title = next.preview || "Quitar la selección";
      input.placeholder = next.count
        ? `Preguntá sobre ${next.label}…`
        : "Preguntá lo que quieras sobre la reunión…";
      root.toggleAttribute("data-idle", next.count === 0);
    },

    /** La primera receta: la que dispara ⌘↵ y "Responder al último". */
    trigger: () => chips.querySelector("button")?.click(),

    focus: () => input.focus(),
    /** Lo escrito en el campo, que se vacía: lo usa el botón de la pantalla como pregunta. */
    takeText() {
      const text = input.value.trim();
      input.value = "";
      return text;
    },
    keys: () => selection.keys || [],
    cli: () => cli.value || null,
    idioma: () => idioma.value,
  };
}

function recipeRow(template, onClick) {
  return h(
    "button",
    { class: "recipe", type: "button", on: { click: onClick } },
    h("span", { class: "recipe-head" }, h("b", { text: template.nombre }), Tag({ tag: template.etiqueta })),
    template.descripcion ? h("small", { class: "recipe-hint", text: template.descripcion }) : null,
  );
}

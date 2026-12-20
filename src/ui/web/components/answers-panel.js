import { h, render, toggle } from "../lib/dom.js";
import { Button } from "./ui/button.js";
import { toast, toastOk } from "./ui/toast.js";
import { AnswerCard } from "./answer-card.js";
import { AnswerGroup } from "./answer-group.js";
import { Tag, tagName } from "./ui/tag.js";

/** El panel de respuestas: grupos, tarjetas, streaming y los botones que amplían. */
export function createAnswersPanel({ container, counter, filters, emptyHint, onAsk }) {
  let templates = [];
  // Las tarjetas pedidas que todavía no volvieron, por el `req` del pedido. El sidecar
  // atiende al LLM de a uno: con un solo lugar para "la que se escribe", lo pedido
  // mientras otra se escribía no se veía hasta que le tocaba, y el `answer_start` que
  // llegaba después pisaba a la anterior.
  const pendings = new Map();
  let active = null; // la que está recibiendo trozos ahora mismo
  let filter = null; // etiqueta elegida, o null para verlas todas

  const templateOf = (id) => templates.find((template) => template.id === id);
  const templateName = (id) => {
    const found = templateOf(id);
    return found ? found.corto || found.nombre : id;
  };
  /** De qué familia es una respuesta. La declara la plantilla en config/prompts.yaml. */
  const templateTag = (id) => templateOf(id)?.etiqueta || "respuesta";

  /** Numera los grupos. El de arriba es el número más alto: así se los nombra sin dudas. */
  function renumber() {
    const groups = [...container.children];
    groups.forEach((group, position) => group.setNumber(groups.length - position));
  }

  function refreshCounter() {
    const groups = container.children.length;
    const cards = container.querySelectorAll(".answer").length;
    counter.textContent = groups ? `(${groups} · ${cards} textos)` : "";
    toggle(emptyHint, cards === 0);
    renumber();
    applyFilter();
    paintFilters();
  }

  /** Devuelve el grupo de una respuesta, creándolo si es la primera. */
  function groupFor(data) {
    const root = data.parent_id ? String(data.parent_id) : String(data.id || "");
    const found = root && container.querySelector(`.answer-group[data-root="${root}"]`);
    if (found) return found;

    const group = AnswerGroup(data);
    // Sólo queda abierto el de arriba: con todos abiertos el panel vuelve a ser un muro
    // de texto, y plegados la lista de preguntas entra entera de un vistazo.
    for (const other of container.children) other.open = false;
    container.prepend(group);
    container.scrollTop = 0;
    renumber();
    return group;
  }

  function addCard(data) {
    const card = AnswerCard(data, { templateName, templateTag });
    groupFor(data).addCard(card);
    return card;
  }

  /** Cuántas tarjetas hay de cada etiqueta, en el orden en que aparecen en el panel. */
  function tagCounts() {
    const counts = new Map();
    for (const card of container.querySelectorAll(".answer")) {
      const tag = card.dataset.tag || "respuesta";
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    return counts;
  }

  /** Esconde lo que no es de la etiqueta elegida, y con ello los grupos que quedan
   *  vacíos: un grupo con el título solo se lee como una respuesta que se perdió. */
  function applyFilter() {
    for (const group of container.children) {
      let visibles = 0;
      for (const card of group.querySelectorAll(".answer")) {
        const shown = !filter || card.dataset.tag === filter;
        toggle(card, shown);
        if (shown) visibles += 1;
      }
      toggle(group, visibles > 0);
      // Un grupo filtrado a una sola tarjeta se abre: si no, el filtro deja una lista
      // de títulos plegados y hay que abrirlos de a uno para ver lo que se buscaba.
      if (filter && visibles > 0) group.open = true;
    }
  }

  /** La fila de etiquetas. Sólo se pintan las que existen en esta reunión: filtrar por
   *  una familia que no se pidió nunca no lleva a ninguna parte. */
  function paintFilters() {
    const counts = tagCounts();
    if (filter && !counts.has(filter)) filter = null;

    const chip = (tag, label, count) =>
      h(
        "button",
        {
          class: "filter-chip",
          type: "button",
          dataset: { tag, active: (filter || "todas") === tag },
          on: {
            click: () => {
              filter = tag === "todas" ? null : tag;
              applyFilter();
              paintFilters();
            },
          },
        },
        tag === "todas" ? h("span", { text: label }) : Tag({ tag }),
        h("small", { text: count }),
      );

    render(filters, [
      counts.size > 1 ? chip("todas", "Todas", container.querySelectorAll(".answer").length) : null,
      ...(counts.size > 1
        ? [...counts].map(([tag, count]) => chip(tag, tagName(tag), count))
        : []),
    ]);
    toggle(filters, counts.size > 1);
  }

  /** Ampliar tiene sentido sobre una respuesta a un par de frases; sobre el resumen de
   *  la reunión entera, no: pediría desarrollar una respuesta a una reunión completa.
   *  Una respuesta sobre la pantalla se amplía con la ampliación de la pantalla, que
   *  vuelve a mirarla; las de frases, con las que no la miran. */
  function fillActions(card) {
    const own = templates.find((template) => template.id === card.dataset.template);
    const pantalla = own?.alcance === "pantalla";
    const expandable =
      own?.alcance === "sesion"
        ? []
        : templates.filter(
            (template) => template.usa_respuesta && (template.alcance === "pantalla") === pantalla,
          );

    card.setActions([
      ...expandable.map((template) =>
        Button({
          label: template.corto || template.nombre,
          title: template.descripcion || "",
          size: "xs",
          onClick: () => {
            const keys = card.keys();
            if (!keys.length && !pantalla) {
              return toast("Esa respuesta no guardó a qué frases contestaba.");
            }
            onAsk(template.id, keys, {
              respuesta: card.text(),
              parent_id: Number(card.dataset.id) || null,
              ...(pantalla ? { pregunta: card.dataset.pregunta || "" } : {}),
            });
          },
        }),
      ),
      Button({
        label: "Copiar",
        title: "Copia el texto al portapapeles",
        size: "xs",
        onClick: () =>
          navigator.clipboard
            .writeText(card.text())
            .then(() => toastOk("Copiado."))
            .catch(() => toast("El portapapeles no dejó copiar.")),
      }),
    ]);
  }

  const clearFresh = () => {
    for (const card of container.querySelectorAll(".answer")) card.removeAttribute("data-fresh");
  };

  return {
    setTemplates(next) {
      templates = next;
    },

    /** Se acaba de pedir: la tarjeta aparece ya, arriba de todo, aunque el sidecar
     *  todavía esté contestando otra. Una ampliación va dentro del grupo de su padre. */
    queue(data) {
      clearFresh();
      // Si el filtro la escondiera, lo recién pedido no se vería en ningún lado.
      if (filter && !data.parent_id && templateTag(data.template) !== filter) filter = null;
      const card = addCard(data);
      card.setPending(true, "en cola…");
      pendings.set(data.req, card);
      refreshCounter();
    },

    /** Llega la orden de escribir. Si la pidió esta ventana ya tiene tarjeta; si no
     *  —la pidió otra ventana—, aparece ahora. */
    start(data) {
      let card = data.req && pendings.get(data.req);
      if (card) {
        card.setMeta(data);
        // El fragmento de verdad lo arma el sidecar con lo que encontró en la base.
        const group = card.closest(".answer-group");
        if (group && !group.dataset.root) group.setHead(data);
      } else {
        clearFresh();
        card = addCard(data);
        pendings.set(data.req || card, card);
      }
      card.setPending(true);
      active = card;
      refreshCounter();
    },

    chunk({ text }) {
      active?.appendChunk(text);
    },

    /** Respuesta terminada: se rearma con formato y aparecen sus acciones. */
    finish(data) {
      const card =
        (data.req && pendings.get(data.req)) || (!data.req && active) || addCard(data);
      for (const [key, value] of pendings) if (value === card) pendings.delete(key);
      if (active === card) active = null;
      // Si un `answers` la trajo de la base mientras volvía, queda una sola.
      for (const twin of container.querySelectorAll(`.answer[data-id="${data.id}"]`)) {
        if (twin !== card) twin.remove();
      }
      card.setPending(false);
      card.setMeta(data);
      card.setBody(data.text);
      card.setData(data);

      // El grupo nace sin id: `answer_start` todavía no lo sabe, se asigna al guardar.
      // Sin esto la ampliación no encontraría a su grupo y abriría uno aparte.
      const group = card.closest(".answer-group");
      if (group && !group.dataset.root) {
        group.dataset.root = data.id || "";
        group.setHead(data);
      }
      for (const empty of container.querySelectorAll(".answer-group")) {
        if (empty.isEmpty()) empty.remove();
      }

      fillActions(card);
      refreshCounter();
      return card;
    },

    /** Vacía el panel. Lo usa una reunión nueva: lo que había era de la anterior. */
    clear() {
      container.replaceChildren();
      pendings.clear();
      active = null;
      filter = null;
      refreshCounter();
    },

    /** Historial de una reunión. Llega de la más nueva a la más vieja: se recorre al
     *  revés para que cada ampliación encuentre a su padre ya puesto.
     *
     *  Lo que se está escribiendo no está en la base todavía: se vuelve a poner encima,
     *  o dentro del grupo de su padre, en vez de desaparecer hasta que termine. */
    load(rows) {
      const inflight = [...new Set(pendings.values())];
      container.replaceChildren();
      for (const row of [...rows].reverse()) fillActions(addCard(row));
      for (const card of inflight) {
        const parent = card.dataset.parent;
        const own = card.closest(".answer-group");
        const home =
          (parent && container.querySelector(`.answer-group[data-root="${parent}"]`)) || own;
        if (home !== own) home.addCard(card);
        if (!home.isConnected) container.prepend(home);
      }
      clearFresh();
      refreshCounter();
    },

    /** Falló el pedido `req`: su tarjeta se va, y con ella su grupo si queda como un
     *  título sin nada debajo. Sin `req` se van todas: se cortó el sidecar y ninguna va
     *  a volver. */
    dropPending(req) {
      const cards = req ? [pendings.get(req)].filter(Boolean) : [...new Set(pendings.values())];
      for (const card of cards) {
        for (const [key, value] of pendings) if (value === card) pendings.delete(key);
        if (active === card) active = null;
        const group = card.closest(".answer-group");
        card.remove();
        if (group?.isEmpty()) group.remove();
      }
      if (cards.length) refreshCounter();
      return cards.length;
    },
  };
}

import { h, render } from "../lib/dom.js";
import { storage } from "../lib/storage.js";

const KEY = "nubara-workspace";
const defaults = {
  projects: [{ id: "p1", title: "Sistema visual de Nubara", state: "en curso" }],
  notes: [{ id: "n1", title: "Dirección del tema", body: "Composición editorial, sin tarjetas repetidas. Grafito y teal para los estados importantes.", created: "Hoy" }],
  team: [{ id: "t1", name: "Nubara Studio", role: "Espacio de trabajo" }],
  archive: [{ id: "a1", name: "Guía de estilo", kind: "Documento" }],
};

function load() {
  try {
    const saved = JSON.parse(storage.get(KEY, ""));
    return saved && Object.keys(defaults).every((key) => Array.isArray(saved[key])) ? saved : structuredClone(defaults);
  } catch {
    return structuredClone(defaults);
  }
}

const id = () => `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

/** Áreas locales que acompañan a las reuniones: no reemplazan el sidecar ni su base de
 * datos. Su estado se guarda por navegador para que las notas y la organización sigan
 * ahí al cerrar la ventana. */
export function createWorkspaceSections({ projects, notes, team, archive }) {
  let data = load();
  const save = () => storage.set(KEY, JSON.stringify(data));

  function paintProjects() {
    render(projects, data.projects.map((project) => h("article", { class: "section-row" }, [
      h("div", {}, [h("strong", { text: project.title }), h("small", { text: project.state })]),
      h("button", { class: "text-action", type: "button", text: project.state === "en curso" ? "Marcar listo" : "Reabrir", onclick: () => {
        project.state = project.state === "en curso" ? "listo" : "en curso";
        save(); paintProjects();
      } }),
    ])));
  }

  function paintNotes() {
    render(notes, data.notes.map((note) => h("article", { class: "section-row section-row-note" }, [
      h("div", {}, [h("strong", { text: note.title }), h("p", { text: note.body }), h("small", { text: note.created })]),
      h("div", { class: "row-actions" }, [
        h("button", { class: "text-action", type: "button", text: "Archivar", onclick: () => {
          data.archive.unshift({ id: id(), name: note.title, kind: "Nota" });
          data.notes = data.notes.filter((entry) => entry.id !== note.id);
          save(); paintNotes(); paintArchive();
        } }),
        h("button", { class: "text-action", type: "button", text: "Eliminar", onclick: () => {
          data.notes = data.notes.filter((entry) => entry.id !== note.id);
          save(); paintNotes();
        } }),
      ]),
    ])));
  }

  function paintTeam() {
    render(team, data.team.map((member) => h("article", { class: "section-row" }, [
      h("strong", { text: member.name }), h("small", { text: member.role }),
    ])));
  }

  function paintArchive() {
    render(archive, data.archive.map((item) => h("article", { class: "section-row" }, [
      h("strong", { text: item.name }), h("small", { text: item.kind }),
    ])));
  }

  function bindForm(formId, fields, add) {
    document.getElementById(formId).addEventListener("submit", (event) => {
      event.preventDefault();
      const values = fields.map((field) => document.getElementById(field));
      if (values.some((field) => !field.value.trim())) return;
      add(...values.map((field) => field.value.trim()));
      values.forEach((field) => (field.value = ""));
    });
  }

  bindForm("project-form", ["project-input"], (title) => {
    data.projects.unshift({ id: id(), title, state: "en curso" }); save(); paintProjects();
  });
  bindForm("note-form", ["note-title", "note-body"], (title, body) => {
    data.notes.unshift({ id: id(), title, body, created: "Ahora" }); save(); paintNotes();
  });
  bindForm("team-form", ["team-name", "team-role"], (name, role) => {
    data.team.push({ id: id(), name, role }); save(); paintTeam();
  });
  bindForm("archive-form", ["archive-input"], (name) => {
    data.archive.unshift({ id: id(), name, kind: "Recurso" }); save(); paintArchive();
  });

  paintProjects(); paintNotes(); paintTeam(); paintArchive();
}

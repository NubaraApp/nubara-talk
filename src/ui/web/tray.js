// Ventanita del ícono de la barra de menús: calendario del mes y las acciones de la app.

import { storage } from "./lib/storage.js";

const MONTHS = [
  "enero", "febrero", "marzo", "abril", "mayo", "junio",
  "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
];
const WEEKDAYS = ["L", "M", "X", "J", "V", "S", "D"];

const $ = (id) => document.getElementById(id);

// Mismo tema que la ventana principal: comparten origen y, por eso, localStorage.
function applyTheme() {
  const mode = storage.get("tema", "dark");
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme =
    mode === "system" ? (dark ? "dark" : "light") : mode === "light" ? "light" : "dark";
}

let shown = firstOfMonth(new Date());

function firstOfMonth(date) {
  return new Date(date.getFullYear(), date.getMonth(), 1);
}

function render() {
  const today = new Date();
  const year = shown.getFullYear();
  const month = shown.getMonth();
  $("title").textContent = `${MONTHS[month]} ${year}`;

  const grid = $("grid");
  grid.replaceChildren();
  for (const day of WEEKDAYS) {
    const cell = document.createElement("span");
    cell.className = "cal-weekday";
    cell.textContent = day;
    grid.append(cell);
  }

  // La semana empieza el lunes.
  const offset = (shown.getDay() + 6) % 7;
  const start = new Date(year, month, 1 - offset);
  for (let i = 0; i < 42; i++) {
    const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    const cell = document.createElement("span");
    cell.className = "cal-day";
    cell.textContent = String(date.getDate());
    if (date.getMonth() !== month) cell.dataset.outside = "";
    if (date.toDateString() === today.toDateString()) cell.dataset.today = "";
    grid.append(cell);
  }
}

function move(months) {
  shown = new Date(shown.getFullYear(), shown.getMonth() + months, 1);
  render();
}

function invoke(command) {
  const ipc = window.__TAURI_INTERNALS__;
  if (ipc) ipc.invoke(command);
}

$("prev").addEventListener("click", () => move(-1));
$("next").addEventListener("click", () => move(1));
$("title").addEventListener("click", () => {
  shown = firstOfMonth(new Date());
  render();
});
$("open").addEventListener("click", () => invoke("tray_open"));
$("quit").addEventListener("click", () => invoke("tray_quit"));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") invoke("tray_hide");
});

// La ventana se oculta y se vuelve a mostrar, no se recarga: al aparecer otra vez
// vuelve al mes de hoy y relee el tema por si cambió en la ventana principal.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  shown = firstOfMonth(new Date());
  applyTheme();
  render();
});
window.addEventListener("focus", () => {
  shown = firstOfMonth(new Date());
  applyTheme();
  render();
});

applyTheme();
render();

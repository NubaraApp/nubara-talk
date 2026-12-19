/** Formato de fechas, horas y etiquetas. Todo el texto que depende del reloj sale de acá. */

const LOCALE = "es";

/** Las sesiones viejas guardaban `time.monotonic()`, que son segundos desde que arrancó
 *  la máquina y no una fecha. Se reconocen porque son números chicos. */
export function toDate(epochSeconds) {
  return !epochSeconds || epochSeconds < 1e9 ? null : new Date(epochSeconds * 1000);
}

export function clockTime(date) {
  return date.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
}

/** Nombre de una reunión sin título: el día y la hora en que empezó. */
export function sessionLabel(row) {
  const date = toDate(row.started_at);
  if (!date) return row.id;
  const time = clockTime(date);
  if (isSameDay(date, new Date())) return `Hoy ${time}`;
  return `${date.toLocaleDateString(LOCALE, { day: "numeric", month: "short" })} ${time}`;
}

/** Encabezado del día. "Hoy" y "Ayer" por nombre: es como uno busca una reunión. */
export function dayLabel(date) {
  if (!date) return "sin fecha";
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (isSameDay(date, today)) return "Hoy";
  if (isSameDay(date, yesterday)) return "Ayer";
  return date.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short" });
}

/** Cuándo se pidió una respuesta. Las que se están escribiendo todavía no tienen hora. */
export function answerTime(data) {
  const date = data.created_at ? new Date(data.created_at * 1000) : null;
  return date ? clockTime(date) : "recién";
}

export function seconds(value) {
  return `${Number(value).toFixed(1)}s`;
}

/** Un plazo largo, en palabras cortas: "8 min", "1 h 5 min". Los segundos exactos no
 *  le dicen nada a quien está leyendo cuánto hace que nadie habla. */
export function minutes(value) {
  const total = Math.max(1, Math.round(Number(value) / 60));
  const horas = Math.floor(total / 60);
  const resto = total % 60;
  if (!horas) return `${resto} min`;
  return resto ? `${horas} h ${resto} min` : `${horas} h`;
}

export function plural(count, singular, suffix = "s") {
  return `${count} ${singular}${count === 1 ? "" : suffix}`;
}

function isSameDay(a, b) {
  return a.toDateString() === b.toDateString();
}

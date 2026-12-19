/** Preferencias en localStorage.
 *
 * En modo privado o con el storage lleno, escribir tira excepción. Ninguna preferencia
 * de esta app vale que se caiga la ventana: si no se puede guardar, dura lo que dure la
 * sesión y listo.
 */
export const storage = {
  get(key, fallback = null) {
    try {
      const value = localStorage.getItem(key);
      return value === null ? fallback : value;
    } catch {
      return fallback;
    }
  },

  set(key, value) {
    try {
      localStorage.setItem(key, String(value));
    } catch {
      // Sin storage la preferencia vale para esta ventana y nada más.
    }
  },

  getBool(key, fallback) {
    const value = storage.get(key);
    return value === null ? fallback : value === "1";
  },

  setBool(key, value) {
    storage.set(key, value ? "1" : "0");
  },

  getNumber(key, fallback = 0) {
    const value = Number(storage.get(key));
    return Number.isFinite(value) && value > 0 ? value : fallback;
  },
};

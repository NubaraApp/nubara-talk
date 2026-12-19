import { h, render } from "../lib/dom.js";
import { Button } from "./ui/button.js";
import { toast, toastOk } from "./ui/toast.js";

/** El panel de modelos.
 *
 * Antes el catálogo se editaba a mano en `config/prompts.yaml` y la ventana sólo decía
 * "ninguna CLI está instalada": el usuario no tenía desde dónde arreglarlo ni cómo
 * enterarse de qué faltaba. Acá se ve el estado de cada uno, se baja el que falta, se
 * pega la clave del que la pide y se agrega uno nuevo de un preajuste. Ver ADR-044.
 *
 * Ninguna clave vuelve del sidecar: se sabe si está puesta y de dónde salió, nada más.
 */

const ESTADOS = {
  listo: { texto: "listo", dot: "online" },
  falta_binario: { texto: "no instalado", dot: null },
  servidor_caido: { texto: "servidor apagado", dot: null },
  falta_modelo: { texto: "sin bajar", dot: null },
  sin_clave: { texto: "falta la clave", dot: null },
  error: { texto: "error", dot: null },
};

const TIPOS = {
  cli: "CLI instalada",
  ollama: "Ollama",
  openai: "API compatible con OpenAI",
  anthropic: "API de Anthropic",
};

/** Un id nuevo que no choque con los que ya están. */
function idLibre(base, catalogo) {
  const limpio = (base || "modelo").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-|-$/g, "");
  if (!catalogo.some((m) => m.id === limpio)) return limpio;
  for (let n = 2; ; n += 1) {
    const intento = `${limpio}-${n}`;
    if (!catalogo.some((m) => m.id === intento)) return intento;
  }
}

export function createModels({ dialog, body, send }) {
  let catalogo = [];
  let presets = [];
  let timeout = 120;
  let archivo = "";
  let sucio = false;
  let abierto = null; // id del modelo desplegado para editar
  const progreso = new Map(); // id -> texto de avance de la bajada
  const disponibles = new Map(); // id -> nombres de modelo que ofrece ese servidor
  let esperando = null; // resuelve cuando vuelve el catálogo guardado
  let botonGuardar = null;

  /** Marca que hay cambios sin guardar y despierta el botón.
   *
   * No repinta: escribir en un campo no puede rehacer el formulario, porque el cursor se
   * pierde a la primera tecla. Por eso el botón se toca a mano.
   */
  function ensuciar() {
    sucio = true;
    if (!botonGuardar) return;
    botonGuardar.disabled = false;
    botonGuardar.textContent = "Guardar cambios";
    botonGuardar.dataset.variant = "primary";
  }

  dialog.addEventListener("close", () => {
    if (sucio) toast("Los cambios quedaron sin guardar.");
  });

  // ------------------------------------------------------------------ guardar

  function pedirCatalogo() {
    send({ type: "modelos" });
  }

  /** Guarda si hace falta y espera a que el sidecar confirme.
   *
   * Probar, bajar o pegar una clave necesitan que el modelo exista del lado del
   * sidecar: si se acaba de agregar y todavía no se guardó, no hay a qué apuntar.
   */
  function asegurarGuardado() {
    if (!sucio) return Promise.resolve();
    return new Promise((resolve) => {
      esperando = resolve;
      guardar();
    });
  }

  function guardar() {
    send({
      type: "modelos_guardar",
      timeout_s: Number(timeout) || 120,
      modelos: catalogo.map((m) => ({
        id: m.id,
        tipo: m.tipo,
        nombre: m.nombre || "",
        comando: m.tipo === "cli" ? m.comando || [] : undefined,
        modelo: m.tipo === "cli" ? undefined : m.modelo || "",
        base_url: m.base_url || "",
        api_key_env: m.api_key_env || "",
        local: Boolean(m.local),
        opciones: m.opciones || {},
      })),
    });
  }

  // ------------------------------------------------------------------ pintar

  function fila(modelo, indice) {
    const estado = ESTADOS[modelo.estado] || ESTADOS.error;
    const avance = progreso.get(modelo.id);
    const destino =
      modelo.tipo === "cli" ? (modelo.comando || []).join(" ") : `${modelo.modelo} · ${modelo.base_url || "por defecto"}`;

    const acciones = [
      modelo.accion === "bajar"
        ? Button({
            label: "Bajar el modelo",
            variant: "primary",
            size: "sm",
            title: `Baja ${modelo.modelo} con ollama, sin salir de la app`,
            onClick: async () => {
              await asegurarGuardado();
              progreso.set(modelo.id, "empezando…");
              pintar();
              send({ type: "modelo_bajar", id: modelo.id, modelo: modelo.modelo });
            },
          })
        : null,
      modelo.tipo === "ollama" && modelo.estado === "listo" && !modelo.cargado
        ? Button({
            label: "Precargar",
            size: "sm",
            title: "Deja el modelo en memoria: la primera respuesta deja de pagar la carga",
            onClick: async () => {
              await asegurarGuardado();
              send({ type: "modelo_precargar", id: modelo.id });
            },
          })
        : null,
      Button({
        label: "Probar",
        size: "sm",
        title: "Le pide una palabra y mide cuánto tarda",
        onClick: async () => {
          await asegurarGuardado();
          progreso.set(modelo.id, "probando…");
          pintar();
          send({ type: "modelo_probar", id: modelo.id });
        },
      }),
      Button({
        label: abierto === modelo.id ? "Listo" : "Editar",
        variant: "ghost",
        size: "sm",
        onClick: () => {
          abierto = abierto === modelo.id ? null : modelo.id;
          pintar();
        },
      }),
      Button({
        label: "↑",
        variant: "ghost",
        size: "sm",
        title: "Subir: se usa el primero que esté listo",
        disabled: indice === 0 || null,
        onClick: () => mover(indice, -1),
      }),
      Button({
        label: "↓",
        variant: "ghost",
        size: "sm",
        title: "Bajar en la lista",
        disabled: indice === catalogo.length - 1 || null,
        onClick: () => mover(indice, 1),
      }),
      Button({
        label: "Quitar",
        variant: "ghost",
        size: "sm",
        onClick: () => {
          catalogo.splice(indice, 1);
          ensuciar();
          pintar();
        },
      }),
    ].filter(Boolean);

    return h(
      "div",
      { class: "modelo", dataset: { estado: modelo.estado } },
      h(
        "div",
        { class: "modelo-head" },
        h("span", { class: "dot", dataset: { state: estado.dot } }),
        h(
          "div",
          { class: "modelo-name" },
          h("b", { text: modelo.nombre || modelo.id }),
          h("small", { class: "text-muted", text: `${TIPOS[modelo.tipo] || modelo.tipo} · ${destino}` }),
        ),
        h("span", {
          class: "tag",
          dataset: { tag: modelo.local ? "respuesta" : "explicacion" },
          title: modelo.local
            ? "El texto de la reunión no sale de esta máquina"
            : "El texto de la reunión viaja al proveedor",
          text: modelo.local ? "local" : "remoto",
        }),
        h("div", { class: "modelo-actions" }, ...acciones),
      ),
      avance || modelo.detalle
        ? h("p", { class: "modelo-detalle", text: avance || modelo.detalle })
        : null,
      abierto === modelo.id ? formulario(modelo, indice) : null,
    );
  }

  function mover(indice, paso) {
    const destino = indice + paso;
    if (destino < 0 || destino >= catalogo.length) return;
    [catalogo[indice], catalogo[destino]] = [catalogo[destino], catalogo[indice]];
    ensuciar();
    pintar();
  }

  /** Un campo de texto atado a una propiedad del modelo. */
  function campo(modelo, prop, etiqueta, { hint, lista, placeholder } = {}) {
    const input = h("input", {
      class: "input",
      type: "text",
      value: modelo[prop] || "",
      placeholder: placeholder || "",
      list: lista || null,
      on: {
        input: (event) => {
          modelo[prop] = event.target.value;
          ensuciar();
        },
      },
    });
    return h(
      "label",
      { class: "label modelo-campo" },
      h("span", { text: etiqueta }),
      input,
      hint ? h("small", { class: "label-hint", text: hint }) : null,
    );
  }

  function formulario(modelo, indice) {
    const opciones = (modelo.opciones = modelo.opciones || {});
    const nombres = disponibles.get(modelo.id) || [];
    const listaId = `modelos-${modelo.id}`;

    const porTipo = {
      cli: [
        h(
          "label",
          { class: "label modelo-campo" },
          h("span", { text: "Comando" }),
          h("input", {
            class: "input",
            type: "text",
            value: (modelo.comando || []).join(" "),
            placeholder: "claude -p",
            on: {
              input: (event) => {
                modelo.comando = event.target.value.split(/\s+/).filter(Boolean);
                ensuciar();
              },
            },
          }),
          h("small", {
            class: "label-hint",
            text: "El prompt va por stdin. Usa la sesión que ya tenés abierta: sin claves.",
          }),
        ),
      ],
      ollama: [
        campo(modelo, "modelo", "Modelo", {
          lista: listaId,
          placeholder: "gemma3",
          hint: "El nombre tal cual lo lista ollama. Si no está bajado, la app lo baja.",
        }),
        campo(modelo, "base_url", "Dirección", { placeholder: "http://127.0.0.1:11434" }),
      ],
      openai: [
        campo(modelo, "modelo", "Modelo", { lista: listaId, placeholder: "gpt-4o-mini" }),
        campo(modelo, "base_url", "Dirección de la API", {
          placeholder: "http://127.0.0.1:1234/v1",
          hint: "Sirve cualquier servidor con la API de OpenAI: LM Studio, llama.cpp, vLLM, Groq, OpenRouter…",
        }),
      ],
      anthropic: [
        campo(modelo, "modelo", "Modelo", { placeholder: "claude-sonnet-4-5" }),
        campo(modelo, "base_url", "Dirección de la API", { placeholder: "https://api.anthropic.com" }),
      ],
    };

    return h(
      "div",
      { class: "modelo-form" },
      h(
        "div",
        { class: "modelo-grid" },
        campo(modelo, "nombre", "Nombre", { hint: "Cómo se llama en la barra de la reunión." }),
        h(
          "label",
          { class: "label modelo-campo" },
          h("span", { text: "Tipo" }),
          h(
            "select",
            {
              class: "select",
              on: {
                change: (event) => {
                  modelo.tipo = event.target.value;
                  ensuciar();
                  pintar();
                },
              },
            },
            ...Object.entries(TIPOS).map(([valor, texto]) =>
              h("option", { value: valor, text: texto, selected: valor === modelo.tipo || null }),
            ),
          ),
        ),
        ...(porTipo[modelo.tipo] || []),
      ),

      nombres.length
        ? h("datalist", { id: listaId }, ...nombres.map((n) => h("option", { value: n })))
        : null,

      modelo.tipo !== "cli"
        ? Button({
            label: "Ver los modelos que hay",
            variant: "ghost",
            size: "sm",
            title: "Le pregunta al servidor qué modelos ofrece",
            onClick: async () => {
              await asegurarGuardado();
              send({ type: "modelos_disponibles", id: modelo.id });
            },
          })
        : null,

      modelo.tipo === "ollama"
        ? h(
            "div",
            { class: "modelo-grid" },
            h(
              "label",
              { class: "label", "data-layout": "inline" },
              h("input", {
                type: "checkbox",
                checked: opciones.think === true || null,
                on: {
                  change: (event) => {
                    opciones.think = event.target.checked;
                    ensuciar();
                  },
                },
              }),
              " Razonar antes de contestar (mucho más lento)",
            ),
            campo(opciones, "keep_alive", "Tenerlo en memoria", {
              placeholder: "30m",
              hint: "Cuánto queda cargado entre preguntas. Sin esto, ollama lo descarga a los 5 minutos.",
            }),
          )
        : null,

      modelo.tipo !== "cli" && !modelo.local
        ? h(
            "div",
            { class: "modelo-clave" },
            h(
              "label",
              { class: "label modelo-campo" },
              h("span", { text: "Clave de API" }),
              h("input", {
                class: "input",
                type: "password",
                autocomplete: "off",
                placeholder: modelo.tiene_clave ? "•••••••• (ya está puesta)" : "pegá la clave acá",
                on: {
                  keydown: (event) => {
                    if (event.key === "Enter") event.target.nextElementSibling?.click();
                  },
                },
              }),
              Button({
                label: "Guardar la clave",
                size: "sm",
                onClick: async (event) => {
                  const input = event.target.previousElementSibling;
                  const valor = input.value.trim();
                  if (!valor) return toast("Escribí la clave antes de guardarla.");
                  await asegurarGuardado();
                  send({ type: "modelo_clave", id: modelo.id, valor });
                  input.value = "";
                },
              }),
              h("small", {
                class: "label-hint",
                text: modelo.clave_desde
                  ? `Clave: ${modelo.clave_desde}. Se guarda en ~/.config/nubara-talk/claves.json, fuera del repo.`
                  : "Se guarda en ~/.config/nubara-talk/claves.json, con permisos 0600. Nunca en el repo.",
              }),
            ),
            campo(modelo, "api_key_env", "Variable de entorno", {
              placeholder: "OPENAI_API_KEY",
              hint: "Si ya la tenés exportada, esa gana y no hace falta pegar nada.",
            }),
            modelo.tiene_clave
              ? Button({
                  label: "Olvidar la clave",
                  variant: "ghost",
                  size: "sm",
                  onClick: () => send({ type: "modelo_clave", id: modelo.id, valor: "" }),
                })
              : null,
          )
        : null,

      h(
        "label",
        { class: "label", "data-layout": "inline" },
        h("input", {
          type: "checkbox",
          checked: modelo.local || null,
          on: {
            change: (event) => {
              modelo.local = event.target.checked;
              ensuciar();
              pintar();
            },
          },
        }),
        " El texto no sale de esta máquina",
      ),
      h("small", { class: "label-hint", text: `id: ${modelo.id} · posición ${indice + 1}` }),
    );
  }

  function agregar(preset) {
    const nuevo = {
      id: idLibre(preset.id, catalogo),
      tipo: preset.tipo,
      nombre: preset.nombre,
      comando: [...(preset.comando || [])],
      modelo: preset.modelo || "",
      base_url: preset.base_url || "",
      api_key_env: preset.api_key_env || "",
      local: Boolean(preset.local),
      opciones: {},
      estado: "error",
      detalle: preset.ayuda || "Completá los datos y guardá para probarlo.",
    };
    catalogo.push(nuevo);
    abierto = nuevo.id;
    ensuciar();
    pintar();
  }

  function pintar() {
    const preset = h(
      "select",
      { class: "select", id: "modelo-preset" },
      ...presets.map((p, i) => h("option", { value: String(i), text: p.nombre })),
    );

    render(
      body,
      h("p", { class: "modelos-hint", text: "Se usa el primero de la lista que esté listo. Arrastralos con ↑ ↓." }),
      h("div", { class: "modelos-lista" }, ...catalogo.map(fila)),
      h(
        "div",
        { class: "modelos-agregar" },
        preset,
        Button({
          label: "Agregar modelo",
          size: "sm",
          onClick: () => agregar(presets[Number(preset.value) || 0]),
        }),
        h(
          "label",
          { class: "label", "data-layout": "inline" },
          "Tiempo de espera",
          h("input", {
            class: "input",
            type: "number",
            min: "10",
            max: "3600",
            value: String(timeout),
            on: {
              input: (event) => {
                timeout = event.target.value;
                ensuciar();
              },
            },
          }),
          " s",
        ),
      ),
      h(
        "div",
        { class: "modelos-pie" },
        h("small", { class: "text-muted", text: archivo ? `Se guarda en ${archivo}` : "" }),
        Button({ label: "Actualizar estado", variant: "ghost", size: "sm", onClick: pedirCatalogo }),
        (botonGuardar = Button({
          label: sucio ? "Guardar cambios" : "Guardado",
          variant: sucio ? "primary" : "ghost",
          disabled: sucio ? null : true,
          onClick: guardar,
        })),
      ),
    );
  }

  return {
    open() {
      if (!dialog.open) dialog.showModal();
      pedirCatalogo();
    },

    /** Llegó el catálogo del sidecar: es la verdad, y pisa lo que había en pantalla. */
    setCatalog(msg) {
      catalogo = msg.modelos.map((m) => ({ ...m, comando: m.comando || [], opciones: { ...(m.opciones || {}) } }));
      presets = msg.presets || presets;
      timeout = msg.timeout_s ?? timeout;
      archivo = msg.archivo || archivo;
      sucio = false;
      progreso.clear();
      pintar();
      if (esperando) {
        const resolver = esperando;
        esperando = null;
        resolver();
      }
    },

    progress(msg) {
      progreso.set(
        msg.id,
        msg.pct != null ? `${msg.estado} · ${msg.pct}%` : msg.estado || "bajando…",
      );
      pintar();
    },

    testResult(msg) {
      progreso.delete(msg.id);
      if (msg.ok) toastOk(`${msg.id}: contestó en ${msg.elapsed} s — ${msg.texto}`);
      else toast(`${msg.id}: ${msg.error}`);
      pedirCatalogo();
    },

    availableModels(msg) {
      if (msg.error) return toast(`${msg.id}: ${msg.error}`);
      if (!msg.modelos.length) return toast(`${msg.id}: el servidor no ofreció ninguno.`);
      disponibles.set(msg.id, msg.modelos);
      pintar();
      toastOk(`${msg.modelos.length} modelos disponibles en ${msg.id}.`);
    },

    loaded(msg) {
      if (msg.cargado) toastOk(`${msg.id} quedó cargado en memoria.`);
      pedirCatalogo();
    },
  };
}

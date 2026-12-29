/** La pantalla compartida por el enlace LAN. Ver ADR-052.
 *
 * En el anfitrión es un botón que prende y apaga el envío; sólo aparece si el equipo
 * comparte por LAN. En el visor es un panel flotante con el último JPEG que llegó, que
 * se puede ampliar. No hay video: son imágenes sueltas, una o dos por segundo.
 */
export function createScreen({ shareButton, viewButton, askButton, panel, image, empty, age, sizeButton, closeButton, send, notify, onAsk }) {
  let viewer = false;
  let canAsk = false;
  let lanHost = false;
  let sharing = false;
  let currentUrl = null;
  let lastFrameAt = 0;
  let userClosed = false;

  shareButton.addEventListener("click", () => send({ type: "screen_share", on: !sharing }));
  askButton.addEventListener("click", () => onAsk());
  viewButton.addEventListener("click", () => {
    userClosed = false;
    panel.classList.remove("hidden");
  });
  closeButton.addEventListener("click", () => {
    userClosed = true;
    panel.classList.add("hidden");
  });
  sizeButton.addEventListener("click", () => {
    const large = panel.dataset.size !== "large";
    panel.dataset.size = large ? "large" : "small";
    sizeButton.textContent = large ? "Reducir" : "Ampliar";
  });

  // Cuánto hace que llegó la última imagen. Con la pantalla quieta el anfitrión no
  // manda nada nuevo, así que "hace 8 s" es normal; lo que avisa de un corte es que
  // crezca sin parar.
  setInterval(() => {
    if (!viewer || !sharing || !lastFrameAt) return void (age.textContent = "");
    const seconds = Math.round((Date.now() - lastFrameAt) / 1000);
    age.textContent = seconds < 3 ? "en vivo" : `hace ${seconds} s`;
  }, 1000);

  function paint() {
    shareButton.classList.toggle("hidden", viewer || !lanHost);
    shareButton.textContent = sharing ? "Dejar de compartir" : "Compartir pantalla";
    shareButton.dataset.variant = sharing ? "destructive" : "ghost";
    shareButton.setAttribute("aria-pressed", String(sharing));

    viewButton.classList.toggle("hidden", !viewer || !sharing);
    // En el visor se ve aunque el anfitrión no comparta: escondido parecía una versión
    // vieja de la app. Al apretarlo, `askProblem` dice qué falta. Ver ADR-055.
    askButton.classList.toggle("hidden", !canAsk);
    if (!viewer) return void panel.classList.add("hidden");
    if (sharing && !userClosed) panel.classList.remove("hidden");
    if (!sharing) {
      clearImage();
      empty.textContent = "El anfitrión no está compartiendo la pantalla.";
    }
  }

  function clearImage() {
    image.removeAttribute("src");
    image.classList.add("hidden");
    empty.classList.remove("hidden");
    if (currentUrl) URL.revokeObjectURL(currentUrl);
    currentUrl = null;
    lastFrameAt = 0;
  }

  return {
    /** Por qué no se puede pedir que el modelo mire la pantalla, o "" si se puede. El
     *  sidecar lo rechaza igual; acá se avisa antes de vaciar la pregunta escrita. */
    askProblem() {
      return viewer && !sharing
        ? "El anfitrión no está compartiendo la pantalla. Pedile que apriete «Compartir pantalla» en su equipo y probá de nuevo."
        : "";
    },
    /** Si el catálogo trae una plantilla que mira la pantalla. */
    setAskAvailable(available) {
      canAsk = Boolean(available);
      paint();
    },
    /** El modo de la ventana: visor LAN o equipo propio. */
    setViewer(isViewer) {
      viewer = isViewer;
      paint();
    },
    /** Lo que trae la foto de estado del sidecar al conectar. */
    onState(msg) {
      if ("lan_host" in msg) lanHost = Boolean(msg.lan_host);
      if ("screen" in msg) sharing = Boolean(msg.screen);
      paint();
    },
    onScreen(msg) {
      const was = sharing;
      sharing = Boolean(msg.sharing);
      if (sharing && !was) {
        userClosed = false;
        empty.textContent = "Esperando la primera imagen…";
      }
      if (msg.error && !viewer) notify(msg.error);
      paint();
    },
    onFrame(blob) {
      if (!viewer) return;
      const url = URL.createObjectURL(blob);
      const previous = currentUrl;
      currentUrl = url;
      lastFrameAt = Date.now();
      // Se suelta la imagen anterior recién cuando la nueva está pintada: si no, parpadea.
      image.onload = () => previous && URL.revokeObjectURL(previous);
      image.src = url;
      image.classList.remove("hidden");
      empty.classList.add("hidden");
    },
  };
}

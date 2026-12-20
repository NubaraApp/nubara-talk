/** Cliente del sidecar. Reconecta solo y reparte cada mensaje al handler de su `type`.
 *
 * El `switch` gigante de antes obligaba a tocar un archivo central para agregar una
 * pantalla; acá cada módulo registra lo suyo con `on()`.
 */
export function createSocket({ port, url, onOpen, onClose, retryMs = 1500 }) {
  const handlers = new Map();
  let binaryHandler = null;
  let socket = null;

  function connect() {
    socket = new WebSocket(url || `ws://127.0.0.1:${port}`);
    socket.onopen = () => onOpen?.();
    socket.onclose = () => {
      onClose?.();
      setTimeout(connect, retryMs);
    };
    socket.onmessage = (event) => {
      // Lo único binario son los frames de la pantalla del anfitrión (JPEG). Ver ADR-052.
      if (typeof event.data !== "string") return void binaryHandler?.(event.data);
      const message = JSON.parse(event.data);
      handlers.get(message.type)?.(message);
    };
  }

  return {
    connect,
    on(type, handler) {
      handlers.set(type, handler);
      return this;
    },
    onBinary(handler) {
      binaryHandler = handler;
      return this;
    },
    /** Manda si hay conexión. Devuelve si salió: un pedido que no salió no tiene que
     *  dejar una tarjeta esperando una respuesta que nunca va a llegar. */
    send(message) {
      if (!socket || socket.readyState !== WebSocket.OPEN) return false;
      socket.send(JSON.stringify(message));
      return true;
    },
  };
}

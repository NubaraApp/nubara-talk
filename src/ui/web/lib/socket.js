/** Cliente del sidecar. Reconecta solo y reparte cada mensaje al handler de su `type`.
 *
 * El `switch` gigante de antes obligaba a tocar un archivo central para agregar una
 * pantalla; acá cada módulo registra lo suyo con `on()`.
 */
export function createSocket({ port, url, onOpen, onClose, retryMs = 1500 }) {
  const handlers = new Map();
  let socket = null;

  function connect() {
    socket = new WebSocket(url || `ws://127.0.0.1:${port}`);
    socket.onopen = () => onOpen?.();
    socket.onclose = () => {
      onClose?.();
      setTimeout(connect, retryMs);
    };
    socket.onmessage = (event) => {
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
    send(message) {
      if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
    },
  };
}

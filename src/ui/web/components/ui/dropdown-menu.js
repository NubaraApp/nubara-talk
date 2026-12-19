/** Cierra un menú desplegable al hacer clic afuera. Es lo único que le falta a un
 *  `<details>` para portarse como un menú. */
export function bindDropdown(menu) {
  document.addEventListener("click", (event) => {
    if (menu.open && !menu.contains(event.target)) menu.open = false;
  });
  return menu;
}

import "./account-mock.js";
import "./checkout-mock.js";
import "./password.js";
import "./cart-mock.js";
import "./search-mock.js";
import "./category-mock.js";
import "./reveal.js";
import "./rooms.js";
import "./menu.js";
import "./viewer.js";
import "./buy-bar.js";
import "./legal.js";

htmx.onLoad((root) => {
  root
    .querySelectorAll("[data-autofocus]")
    .forEach((element) => element.focus());
});

const header = document.querySelector("[data-header]");

if (header) {
  const update = () =>
    header.toggleAttribute("data-scrolled", window.scrollY > 8);

  update();
  window.addEventListener("scroll", update, { passive: true });
}

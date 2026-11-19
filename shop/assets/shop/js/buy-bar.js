const bar = document.querySelector("[data-buy-bar]");
const anchor = document.querySelector("[data-buy-anchor]");

if (bar && anchor) {
  const HEADER_PIXELS = 80;

  const update = () => {
    const passed = anchor.getBoundingClientRect().bottom < HEADER_PIXELS;

    if (passed === bar.hasAttribute("data-visible")) return;
    bar.toggleAttribute("data-visible", passed);
    bar.inert = !passed;
  };

  update();
  window.addEventListener("scroll", update, { passive: true });
  window.addEventListener("resize", update);
}

const HEADER_PIXELS = 80;

export function buyBar(bar, { signal }) {
  const anchor = document.querySelector("[data-buy-anchor]");
  if (!anchor) return;

  const update = () => {
    const passed = anchor.getBoundingClientRect().bottom < HEADER_PIXELS;

    if (passed === bar.hasAttribute("data-visible")) return;
    bar.toggleAttribute("data-visible", passed);
    bar.inert = !passed;
  };

  update();
  window.addEventListener("scroll", update, { passive: true, signal });
  window.addEventListener("resize", update, { signal });
}

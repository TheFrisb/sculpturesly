export function buyBar(bar, { signal }) {
  const anchor = document.querySelector("[data-buy-anchor]");
  const header = document.querySelector("[data-header]");
  if (!anchor || !header) return;

  const update = () => {
    const passed =
      anchor.getBoundingClientRect().bottom <
      header.getBoundingClientRect().bottom;

    if (passed === bar.hasAttribute("data-visible")) return;
    bar.toggleAttribute("data-visible", passed);
    bar.inert = !passed;
  };

  update();
  window.addEventListener("scroll", update, { passive: true, signal });
  window.addEventListener("resize", update, { signal });
}

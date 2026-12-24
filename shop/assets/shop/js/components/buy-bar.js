const WIDE = "(min-width: 64rem)";

export function buyBar(bar, { signal }) {
  const anchor = document.querySelector("[data-buy-anchor]");
  const header = document.querySelector("[data-header]");
  if (!anchor || !header) return;
  const wide = window.matchMedia(WIDE);

  const isNeeded = () => {
    const button = anchor.getBoundingClientRect();
    const top = header.getBoundingClientRect().bottom;

    if (button.bottom < top) return true;
    return !wide.matches && button.bottom > window.innerHeight;
  };

  const update = () => {
    const needed = isNeeded();

    if (needed === bar.hasAttribute("data-visible")) return;
    bar.toggleAttribute("data-visible", needed);
    bar.inert = !needed;
  };

  const firstLook = new IntersectionObserver(() => {
    firstLook.disconnect();
    update();
  });

  firstLook.observe(anchor);
  signal.addEventListener("abort", () => firstLook.disconnect(), {
    once: true,
  });
  window.addEventListener("scroll", update, { passive: true, signal });
  window.addEventListener("resize", update, { signal });
  wide.addEventListener("change", update, { signal });
}

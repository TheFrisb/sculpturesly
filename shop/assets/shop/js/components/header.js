const SCROLLED_PIXELS = 8;

export function header(element, { signal }) {
  const update = () =>
    element.toggleAttribute("data-scrolled", window.scrollY > SCROLLED_PIXELS);

  update();
  window.addEventListener("scroll", update, { passive: true, signal });
}

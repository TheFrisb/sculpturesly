const WIDE = "(width >= 64rem)";

export function fold(details, { signal }) {
  const wide = window.matchMedia(WIDE);

  const openWide = () => {
    if (wide.matches) details.open = true;
  };
  const openNamed = () => {
    if (details.id && location.hash === `#${details.id}`) details.open = true;
  };

  openWide();
  openNamed();
  wide.addEventListener("change", openWide, { signal });
  window.addEventListener("hashchange", openNamed, { signal });
}

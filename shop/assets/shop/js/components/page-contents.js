const WIDE = "(width >= 64rem)";

export function pageContents(details, { signal }) {
  const wide = window.matchMedia(WIDE);
  const fit = () => {
    details.open = wide.matches;
  };
  const isLoose = () => details.open && !wide.matches;

  fit();
  wide.addEventListener("change", fit, { signal });
  document.addEventListener(
    "click",
    (event) => {
      const isInside = details.contains(event.target);
      if (isLoose() && (!isInside || event.target.closest("a"))) {
        details.open = false;
      }
    },
    { signal },
  );
  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape" || !isLoose()) return;
      details.open = false;
      details.querySelector("summary").focus();
    },
    { signal },
  );
}

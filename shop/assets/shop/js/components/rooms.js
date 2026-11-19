export function rooms(element, { signal }) {
  const panels = [...element.querySelectorAll("[data-room]")];

  const select = (active) => {
    for (const panel of panels) {
      panel.toggleAttribute("data-active", panel === active);
    }
  };

  for (const panel of panels) {
    panel.addEventListener("click", () => select(panel), { signal });
    panel.addEventListener("focusin", () => select(panel), { signal });
    panel.addEventListener(
      "pointerenter",
      (event) => {
        if (event.pointerType === "mouse") select(panel);
      },
      { signal },
    );
  }
}

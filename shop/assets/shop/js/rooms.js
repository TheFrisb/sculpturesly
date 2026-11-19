const rooms = document.querySelector("[data-rooms]");

if (rooms) {
  const panels = [...rooms.querySelectorAll("[data-room]")];

  const select = (active) => {
    panels.forEach((panel) => {
      panel.toggleAttribute("data-active", panel === active);
    });
  };

  panels.forEach((panel) => {
    panel.addEventListener("click", () => select(panel));
    panel.addEventListener("focusin", () => select(panel));
    panel.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse") select(panel);
    });
  });
}

export function keepScroll() {
  document.addEventListener("htmx:before:history:update", (event) => {
    const { detail } = event;
    if (detail.response?.status >= 400) {
      event.preventDefault();
      return;
    }
    if (detail.history.type !== "push") return;
    history.replaceState({ ...history.state, scroll: window.scrollY }, "");
  });
  document.addEventListener("htmx:after:swap", ({ detail: { ctx } }) => {
    const top = history.state?.scroll;
    if (ctx.target !== document.body || top === undefined) return;
    window.scrollTo({ top, behavior: "instant" });
  });
}

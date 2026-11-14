htmx.onLoad((root) => {
  root.querySelectorAll("[data-autofocus]").forEach((element) => element.focus());
});

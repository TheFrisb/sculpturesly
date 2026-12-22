export function contact(form, { signal }) {
  const showBlocks = () => {
    const topic = form.querySelector("[data-contact-topic]:checked")?.value;

    for (const block of form.querySelectorAll("[data-contact-for]")) {
      const isShown = block.dataset.contactFor.split(" ").includes(topic);

      block.hidden = !isShown;
      block.disabled = !isShown;
    }
  };

  form.addEventListener(
    "change",
    (event) => {
      if (event.target.matches("[data-contact-topic]")) showBlocks();
    },
    { signal },
  );

  form.addEventListener(
    "htmx:before:request",
    (event) => {
      if (event.detail.ctx.sourceElement !== form) return;
      form.querySelector("[role=status]")?.remove();
    },
    { signal },
  );

  form.addEventListener(
    "htmx:after:swap",
    (event) => {
      const { ctx } = event.detail;

      if (ctx.target !== form || ctx.response.status >= 400) return;
      form.reset();
      showBlocks();
    },
    { signal },
  );

  window.addEventListener("pageshow", showBlocks, { signal });

  showBlocks();
}

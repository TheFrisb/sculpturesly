document.querySelectorAll("[data-print]").forEach((button) => {
  button.addEventListener("click", () => window.print());
});

const links = [...document.querySelectorAll("[data-contents] a")];

if (links.length) {
  const sections = links.map((link) =>
    document.getElementById(link.hash.slice(1)),
  );

  const update = () => {
    const line = window.innerHeight * 0.3;
    const passed = sections.filter(
      (section) => section.getBoundingClientRect().top <= line,
    ).length;
    const current = Math.max(passed - 1, 0);

    links.forEach((link, index) => {
      if (index === current) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  };

  update();
  window.addEventListener("scroll", update, { passive: true });
}

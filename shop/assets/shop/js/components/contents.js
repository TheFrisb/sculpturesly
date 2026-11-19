const READING_LINE = 0.3;

export function contents(element, { signal }) {
  const entries = [...element.querySelectorAll("a")]
    .map((link) => ({
      link,
      section: document.getElementById(link.hash.slice(1)),
    }))
    .filter((entry) => entry.section);
  if (!entries.length) return;

  const update = () => {
    const line = window.innerHeight * READING_LINE;
    const passed = entries.filter(
      (entry) => entry.section.getBoundingClientRect().top <= line,
    ).length;
    const current = Math.max(passed - 1, 0);

    entries.forEach((entry, index) => {
      if (index === current) {
        entry.link.setAttribute("aria-current", "location");
      } else {
        entry.link.removeAttribute("aria-current");
      }
    });
  };

  update();
  window.addEventListener("scroll", update, { passive: true, signal });
}

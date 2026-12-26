const READING_LINE = 0.3;

export function contents(element, { signal }) {
  const entries = [...element.querySelectorAll("a")]
    .map((link) => ({
      link,
      section: document.getElementById(link.hash.slice(1)),
    }))
    .filter((entry) => entry.section);
  if (!entries.length) return;
  const now = element.querySelector("[data-contents-now]");

  const update = () => {
    const line = window.innerHeight * READING_LINE;
    const passed = entries.filter(
      (entry) => entry.section.getBoundingClientRect().top <= line,
    ).length;
    const page = document.documentElement;
    const isAtEnd =
      now && window.innerHeight + window.scrollY >= page.scrollHeight - 4;
    const current = isAtEnd ? entries.length - 1 : Math.max(passed - 1, 0);

    entries.forEach((entry, index) => {
      if (index === current) {
        entry.link.setAttribute("aria-current", "location");
      } else {
        entry.link.removeAttribute("aria-current");
      }
    });
    if (now) now.textContent = entries[current].link.textContent;
  };

  update();
  window.addEventListener("scroll", update, { passive: true, signal });
}

const observer = new IntersectionObserver(
  (entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.toggleAttribute("data-revealed", true);
      observer.unobserve(entry.target);
    }
  },
  { rootMargin: "0px 0px -8% 0px" },
);

export function reveal(element, { signal }) {
  document.documentElement.toggleAttribute("data-reveal-ready", true);
  observer.observe(element);
  signal.addEventListener("abort", () => observer.unobserve(element));
}

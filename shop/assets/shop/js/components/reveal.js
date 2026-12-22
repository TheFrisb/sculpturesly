const show = (element) => element.toggleAttribute("data-revealed", true);

const scrolled = new IntersectionObserver(
  (entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      show(entry.target);
      scrolled.unobserve(entry.target);
    }
  },
  { rootMargin: "0px 0px -8% 0px" },
);

const arrived = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    arrived.unobserve(entry.target);
    if (entry.isIntersecting) show(entry.target);
    else scrolled.observe(entry.target);
  }
  document.documentElement.toggleAttribute("data-reveal-ready", true);
});

export function reveal(element, { signal }) {
  arrived.observe(element);
  signal.addEventListener("abort", () => {
    arrived.unobserve(element);
    scrolled.unobserve(element);
  });
}

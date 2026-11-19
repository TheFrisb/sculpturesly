const targets = document.querySelectorAll("[data-reveal]");

if (targets.length) {
  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.toggleAttribute("data-revealed", true);
        observer.unobserve(entry.target);
      });
    },
    { rootMargin: "0px 0px -8% 0px" },
  );

  document.documentElement.toggleAttribute("data-reveal-ready", true);
  targets.forEach((target) => observer.observe(target));
}

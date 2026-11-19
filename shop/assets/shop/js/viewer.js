const viewer = document.querySelector("[data-viewer]");

if (viewer) {
  const openers = [...document.querySelectorAll("[data-viewer-open]")];
  const track = viewer.querySelector("[data-viewer-track]");
  const count = viewer.querySelector("[data-viewer-count]");
  const caption = viewer.querySelector("[data-viewer-caption]");
  const template = viewer.querySelector("[data-viewer-slide]");
  const steps = [...viewer.querySelectorAll("[data-viewer-step]")];
  let current = 0;
  let active = null;

  const slides = openers.map((opener) => {
    const slide = template.content.firstElementChild.cloneNode(true);
    const picture = opener.querySelector("picture").cloneNode(true);
    const image = picture.querySelector("img");

    picture.querySelectorAll("source").forEach((source) => {
      source.sizes = template.dataset.sizes;
    });
    image.className = template.dataset.imageClass;
    image.loading = "lazy";
    image.removeAttribute("fetchpriority");
    slide.append(picture);
    track.append(slide);
    return slide;
  });

  const render = () => {
    count.textContent = `${current + 1} / ${slides.length}`;
    caption.textContent = slides[current].querySelector("img").alt;
    steps.forEach((step) => {
      const next = current + Number(step.dataset.viewerStep);
      step.disabled = next < 0 || next >= slides.length;
    });
  };

  const show = (index, behavior) => {
    current = Math.max(0, Math.min(index, slides.length - 1));
    track.scrollTo({ left: slides[current].offsetLeft, behavior });
    render();
  };

  openers.forEach((opener, index) => {
    opener.addEventListener("click", () => {
      active = opener;
      document.documentElement.classList.add("overflow-hidden");
      viewer.showModal();
      show(index, "instant");
      track.focus();
    });
  });
  steps.forEach((step) => {
    step.addEventListener("click", () => {
      show(current + Number(step.dataset.viewerStep), "smooth");
    });
  });
  track.addEventListener(
    "scroll",
    () => {
      const index = Math.round(track.scrollLeft / track.clientWidth);
      if (index === current) return;
      current = index;
      render();
    },
    { passive: true },
  );
  viewer.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    show(current + (event.key === "ArrowRight" ? 1 : -1), "smooth");
  });
  viewer
    .querySelector("[data-viewer-close]")
    .addEventListener("click", () => viewer.close());
  viewer.addEventListener("close", () => {
    document.documentElement.classList.remove("overflow-hidden");
    active.focus();
  });
}

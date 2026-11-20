(() => {
  const DESKTOP_WIDTH = 1440;
  const DELAY = 500;
  const pane = document.getElementById("post-preview");
  const form = document.getElementById("post_form");
  if (!pane || !form) return;

  const frame = pane.querySelector("iframe");
  const box = pane.querySelector(".frame");
  const state = pane.querySelector("[data-state]");
  let timer = 0;
  let request = null;

  const show = (name, label) => {
    state.dataset.state = name;
    state.textContent = label;
  };

  const typed = () => {
    const data = new FormData(form);
    for (const [name, value] of [...data]) {
      if (value instanceof File) data.delete(name);
    }
    return data;
  };

  const fit = () => {
    if (pane.dataset.size !== "desktop") {
      frame.removeAttribute("style");
      return;
    }
    const style = getComputedStyle(box);
    const width =
      box.clientWidth -
      parseFloat(style.paddingLeft) -
      parseFloat(style.paddingRight);
    const height = box.clientHeight - parseFloat(style.paddingTop);
    const scale = width / DESKTOP_WIDTH;
    frame.style.width = `${DESKTOP_WIDTH}px`;
    frame.style.height = `${height / scale}px`;
    frame.style.transform = `scale(${scale})`;
  };

  const refresh = async () => {
    request?.abort();
    request = new AbortController();
    show("busy", "Updating");
    try {
      const response = await fetch(pane.dataset.url, {
        method: "POST",
        body: typed(),
        credentials: "same-origin",
        signal: request.signal,
      });
      if (!response.ok) throw new Error(String(response.status));
      const { html } = await response.json();
      const top = frame.contentWindow?.scrollY ?? 0;
      frame.addEventListener(
        "load",
        () => frame.contentWindow.scrollTo(0, top),
        {
          once: true,
        },
      );
      frame.srcdoc = html;
      show("ready", "Up to date");
    } catch (error) {
      if (error.name !== "AbortError") show("failed", "Could not update");
    }
  };

  const schedule = () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, DELAY);
  };

  for (const button of pane.querySelectorAll("button[data-size]")) {
    button.addEventListener("click", () => {
      pane.dataset.size = button.dataset.size;
      for (const other of pane.querySelectorAll("button[data-size]")) {
        other.setAttribute("aria-pressed", String(other === button));
      }
      fit();
    });
  }

  form.addEventListener("input", schedule);
  form.addEventListener("change", schedule);
  document.addEventListener("formset:added", schedule);
  document.addEventListener("formset:removed", schedule);
  window.django?.jQuery(form).on("change", schedule);
  window.addEventListener("resize", fit);
  refresh();
})();

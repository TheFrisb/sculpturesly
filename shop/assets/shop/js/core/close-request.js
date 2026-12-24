export function onCloseRequest(handler, { signal }) {
  if (window.CloseWatcher) {
    const watcher = new CloseWatcher({ signal });
    watcher.addEventListener("close", handler);
    return () => watcher.destroy();
  }
  const closeOnEscape = ({ key }) => {
    if (key === "Escape" && !document.querySelector("dialog[open]")) handler();
  };
  document.addEventListener("keydown", closeOnEscape, { signal });
  return () => document.removeEventListener("keydown", closeOnEscape);
}

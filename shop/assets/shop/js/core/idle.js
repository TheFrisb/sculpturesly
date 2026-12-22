export function whenIdle(run) {
  const schedule = () =>
    window.requestIdleCallback
      ? requestIdleCallback(run, { timeout: 2000 })
      : setTimeout(run, 200);
  if (document.readyState === "complete") schedule();
  else window.addEventListener("load", schedule, { once: true });
}

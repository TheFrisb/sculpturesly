export function passwordToggle(toggle, { signal }) {
  const input = document.getElementById(toggle.getAttribute("aria-controls"));
  if (!input) return;

  toggle.addEventListener(
    "click",
    () => {
      const reveal = input.type === "password";

      input.type = reveal ? "text" : "password";
      toggle.setAttribute("aria-pressed", reveal);
      toggle.textContent = reveal ? "Hide" : "Show";
    },
    { signal },
  );
}

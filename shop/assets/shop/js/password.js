document.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-password-toggle]");
  if (!toggle) return;

  const input = document.getElementById(toggle.getAttribute("aria-controls"));
  const reveal = input.type === "password";

  input.type = reveal ? "text" : "password";
  toggle.setAttribute("aria-pressed", reveal);
  toggle.textContent = reveal ? "Hide" : "Show";
});

export function initMessages() {
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-message-dismiss]");
    button?.closest("[data-message]")?.remove();
  });
}

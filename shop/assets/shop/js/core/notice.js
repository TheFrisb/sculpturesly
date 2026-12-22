export function showNotice(notice, text) {
  const message = document.createElement("p");

  message.className = "font-medium";
  message.textContent = text;
  notice.replaceChildren(message);
  notice.hidden = false;
  notice.focus();
}

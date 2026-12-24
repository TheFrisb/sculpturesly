export function disclose(checkbox, { signal }) {
  const show = () => {
    const details = document.getElementById(
      checkbox.getAttribute("aria-controls"),
    );

    details.hidden = !checkbox.checked;
    details.disabled = !checkbox.checked;
  };

  checkbox.addEventListener("change", show, { signal });
}

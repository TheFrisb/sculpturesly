const DAYS = 14;
const SHARED_HOLIDAYS = new Set(["1-1", "12-25", "12-26"]);

const isFree = (day) =>
  day.getDay() % 6 === 0 ||
  SHARED_HOLIDAYS.has(`${day.getMonth() + 1}-${day.getDate()}`);

const isoDate = (day) =>
  [
    day.getFullYear(),
    String(day.getMonth() + 1).padStart(2, "0"),
    String(day.getDate()).padStart(2, "0"),
  ].join("-");

export function deadline(root, { signal }) {
  const input = root.querySelector("[data-deadline-date]");
  const output = root.querySelector("[data-deadline-day]");
  const untouched = output.textContent;

  const update = () => {
    if (!input.value || !input.validity.valid) {
      output.textContent = untouched;
      return;
    }
    const last = new Date(`${input.value}T23:59:59`);
    last.setDate(last.getDate() + DAYS);
    while (isFree(last)) last.setDate(last.getDate() + 1);
    const day = last
      .toLocaleDateString("en-GB", {
        weekday: "long",
        day: "numeric",
        month: "long",
      })
      .replace(/(\d+) /, "$1\u00a0");
    output.textContent = `by ${day}${last < new Date() ? ", which has passed" : ""}`;
  };

  input.max = isoDate(new Date());
  input.addEventListener("input", update, { signal });
  update();
}

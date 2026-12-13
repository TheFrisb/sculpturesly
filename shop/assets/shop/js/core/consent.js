import { emit } from "./events.js";

const COOKIE = "consent";
const REFUSED = "no-";
const YEAR_SECONDS = 31536000;

export function readConsent() {
  const cookie = document.cookie
    .split("; ")
    .find((entry) => entry.startsWith(`${COOKIE}=`));
  const answers = {};
  if (!cookie) return answers;
  for (const token of cookie.slice(COOKIE.length + 1).split(".")) {
    if (token.startsWith(REFUSED)) answers[token.slice(REFUSED.length)] = false;
    else if (token) answers[token] = true;
  }
  return answers;
}

export function allows(purpose) {
  return readConsent()[purpose] === true;
}

const family = (purpose) => purpose.split("-")[0];

export function writeConsent(answers) {
  const answered = new Set(Object.keys(answers).map(family));
  const kept = Object.entries(readConsent()).filter(
    ([purpose]) => !answered.has(family(purpose)),
  );
  const merged = { ...Object.fromEntries(kept), ...answers };
  const value = Object.entries(merged)
    .map(([purpose, allowed]) => (allowed ? purpose : `${REFUSED}${purpose}`))
    .join(".");
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${COOKIE}=${value}; Path=/; Max-Age=${YEAR_SECONDS}; SameSite=Lax${secure}`;
  emit(document, "consent:change", { answers: merged });
}

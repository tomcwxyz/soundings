import { connectionAddress } from "../lib/connect";
import type { ConsentLevel } from "../lib/types";

/** crypto.randomUUID() is missing on plain http, as when self-hosting. */
function randomId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/(.{8})(.{4})(.{4})(.{4})(.{12})/, "$1-$2-$3-$4-$5");
}

const form = document.querySelector<HTMLFormElement>("#connect-form");
const address = document.querySelector<HTMLInputElement>("#connect-address");
const copy = document.querySelector<HTMLButtonElement>("#connect-copy");
const status = document.querySelector<HTMLElement>("#connect-status");
const personal = document.querySelector<HTMLElement>("#connect-personal");

if (form && address && copy && status && personal) {
  const person = randomId();
  const origin = form.dataset.apiBase || window.location.origin;

  const update = () => {
    const level = new FormData(form).get("share") as ConsentLevel;
    address.value = connectionAddress(origin, level, person);
    personal.hidden = level === "none";
    status.textContent = "";
  };

  form.addEventListener("change", update);
  form.addEventListener("submit", (event) => event.preventDefault());
  copy.addEventListener("click", async () => {
    address.select();
    try {
      await navigator.clipboard.writeText(address.value);
      status.textContent = "Copied.";
    } catch {
      status.textContent = "Press Ctrl+C or Cmd+C to copy the selected address.";
    }
  });
  form.querySelectorAll<HTMLInputElement>("input[type=radio]").forEach((r) => (r.disabled = false));
  copy.hidden = false;
  update(); // A browser can restore an earlier choice on reload.
}

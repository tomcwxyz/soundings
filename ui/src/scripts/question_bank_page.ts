import { supportLabel } from "../lib/question_bank";

const status = document.querySelector<HTMLElement>("[data-support-status]");

for (const button of document.querySelectorAll<HTMLButtonElement>("[data-support]")) {
  button.addEventListener("click", async () => {
    const wasSupported = button.getAttribute("aria-pressed") === "true";
    button.disabled = true;
    if (status) status.textContent = "";
    try {
      const response = await fetch(
        `/v1/question-bank/${encodeURIComponent(button.dataset.support ?? "")}/support`,
        { method: wasSupported ? "DELETE" : "POST", credentials: "include" },
      );
      if (!response.ok) throw new Error(String(response.status));
      const count = Number(button.dataset.count) + (wasSupported ? -1 : 1);
      button.dataset.count = String(count);
      button.textContent = supportLabel(count);
      button.setAttribute("aria-pressed", String(!wasSupported));
    } catch {
      if (status) status.textContent = "Sorry, that wasn't saved. Please try again.";
    } finally {
      button.disabled = false;
    }
  });
}

// Client-side logic for /contribute:
//   1. Sign-in from an emailed link
//   2. Registered organisations: find yours, ask for a link
//   3. Other organisations: ask to join
//   4. Observation submission (signed in): form -> POST /v1/observations
//
// The API base is read from the `data-api-base` attribute on the page root.

import { errorDetail } from "../lib/contribute";
import { placeKind } from "../lib/place";
import type { PlaceMatch } from "../lib/types";

interface OrgMatch {
  id: string;
  name: string;
  registration_number: string | null;
  place_name: string | null;
}

const root = document.getElementById("contribute-root");
if (root) {
  const apiBase = root.dataset.apiBase ?? "";

  async function postJSON<T>(
    path: string,
    body: unknown,
  ): Promise<T> {
    const response = await fetch(apiBase + path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
      credentials: "include",
    });
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => null);
      throw new Error(errorDetail(body));
    }
    return (await response.json()) as T;
  }

  function show(el: HTMLElement | null) {
    if (el) el.hidden = false;
  }
  function hide(el: HTMLElement | null) {
    if (el) el.hidden = true;
  }
  function setError(containerId: string, message: string | null) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (message) {
      el.textContent = message;
      show(el);
    } else {
      el.textContent = "";
      hide(el);
    }
  }

  function makePlaceAutocomplete(
    inputId: string,
    hiddenId: string,
    resultsId: string,
    selectedLabelId?: string,
  ) {
    const input = document.getElementById(inputId) as HTMLInputElement | null;
    const hidden = document.getElementById(hiddenId) as HTMLInputElement | null;
    const results = document.getElementById(resultsId);
    const selectedLabel = selectedLabelId
      ? document.getElementById(selectedLabelId)
      : null;
    if (!input || !hidden || !results) return;
    // Non-null assertions: the guard above ensures these are non-null for
    // the closures below, but TS widens them back inside nested functions.
    const inputEl = input;
    const hiddenEl = hidden;
    const resultsEl = results;

    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    inputEl.addEventListener("input", () => {
      hiddenEl.value = "";
      if (selectedLabel) selectedLabel.textContent = "";
      const query = inputEl.value.trim();
      if (debounceTimer) clearTimeout(debounceTimer);
      if (query.length < 2) {
        resultsEl.innerHTML = "";
        hide(resultsEl);
        return;
      }
      debounceTimer = setTimeout(async () => {
        try {
          const out = await postJSON<{ matches: PlaceMatch[] }>(
            "/v1/tools/find_place",
            { query, limit: 8 },
          );
          renderResults(out.matches ?? []);
        } catch {
          resultsEl.innerHTML = "";
          hide(resultsEl);
        }
      }, 250);
    });

    function renderResults(matches: PlaceMatch[]) {
      resultsEl.innerHTML = "";
      if (matches.length === 0) {
        hide(resultsEl);
        return;
      }
      for (const m of matches) {
        const item = document.createElement("li");
        item.className = "autocomplete-item";
        item.textContent = `${m.name} (${placeKind(m)})`;
        if (m.note) item.textContent += `. ${m.note}`;
        item.addEventListener("click", () => {
          hiddenEl.value = m.id;
          inputEl.value = m.name;
          if (selectedLabel) selectedLabel.textContent = m.name;
          resultsEl.innerHTML = "";
          hide(resultsEl);
        });
        resultsEl.appendChild(item);
      }
      show(resultsEl);
    }

    document.addEventListener("click", (e) => {
      if (!resultsEl.contains(e.target as Node) && e.target !== inputEl) {
        hide(resultsEl);
      }
    });
  }

  function makeOrgAutocomplete(
    inputId: string,
    hiddenId: string,
    resultsId: string,
  ) {
    const input = document.getElementById(inputId) as HTMLInputElement | null;
    const hidden = document.getElementById(hiddenId) as HTMLInputElement | null;
    const results = document.getElementById(resultsId);
    if (!input || !hidden || !results) return;
    const inputEl = input;
    const hiddenEl = hidden;
    const resultsEl = results;

    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    inputEl.addEventListener("input", () => {
      hiddenEl.value = "";
      const query = inputEl.value.trim();
      if (debounceTimer) clearTimeout(debounceTimer);
      if (query.length < 3) {
        resultsEl.innerHTML = "";
        hide(resultsEl);
        return;
      }
      debounceTimer = setTimeout(async () => {
        try {
          const response = await fetch(
            `${apiBase}/v1/contribute/organisations?q=${encodeURIComponent(query)}`,
          );
          if (!response.ok) throw new Error("search failed");
          const matches = (await response.json()) as OrgMatch[];
          // Ignore an answer to something since typed over.
          if (inputEl.value.trim() === query) renderResults(matches);
        } catch {
          resultsEl.innerHTML = "";
          hide(resultsEl);
        }
      }, 250);
    });

    function renderResults(matches: OrgMatch[]) {
      resultsEl.innerHTML = "";
      if (matches.length === 0) {
        resultsEl.innerHTML =
          "<li class='autocomplete-hint'>No match. If yours isn't on a public register, use the other form.</li>";
        show(resultsEl);
        return;
      }
      for (const m of matches) {
        const item = document.createElement("li");
        item.className = "autocomplete-item";
        const details = [m.place_name, m.registration_number].filter(Boolean);
        item.textContent = details.length
          ? `${m.name} (${details.join(", ")})`
          : m.name;
        item.addEventListener("click", () => {
          hiddenEl.value = m.id;
          inputEl.value = m.name;
          resultsEl.innerHTML = "";
          hide(resultsEl);
        });
        resultsEl.appendChild(item);
      }
      show(resultsEl);
    }

    document.addEventListener("click", (e) => {
      if (!resultsEl.contains(e.target as Node) && e.target !== inputEl) {
        hide(resultsEl);
      }
    });
  }

  // --- Sign-in from an emailed link ---------------------------------------
  const token = new URLSearchParams(location.hash.slice(1)).get("token");
  if (token) {
    // Take it out of the address bar and history.
    history.replaceState(null, "", location.pathname + location.search);
    const section = document.getElementById("sign-in");
    const button = document.getElementById(
      "sign-in-button",
    ) as HTMLButtonElement;
    show(section);
    // A button, because mail scanners open links and would use this one up.
    button.addEventListener("click", async () => {
      setError("sign-in-error", null);
      button.disabled = true;
      try {
        await postJSON("/v1/contribute/verify-link", { token });
        location.reload();
      } catch (err) {
        hide(button);
        setError(
          "sign-in-error",
          `${err instanceof Error ? err.message : String(err)} You can ask for another below.`,
        );
      }
    });
  }

  // --- Registered organisations -------------------------------------------
  if (document.getElementById("existing-org-form")) {
    makeOrgAutocomplete(
      "existing-org-search",
      "existing-org-id",
      "existing-org-results",
    );

    const existingForm = document.getElementById(
      "existing-org-form",
    ) as HTMLFormElement | null;
    if (existingForm) {
      existingForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const orgId = (
          document.getElementById("existing-org-id") as HTMLInputElement
        ).value;
        const email = (
          document.getElementById("existing-org-email") as HTMLInputElement
        ).value;
        setError("existing-org-error", null);
        if (!orgId) {
          setError(
            "existing-org-error",
            "Please select an organisation from the list.",
          );
          return;
        }
        const submitBtn = existingForm.querySelector(
          "button[type=submit]",
        ) as HTMLButtonElement;
        submitBtn.disabled = true;
        submitBtn.textContent = "Sending…";
        try {
          await postJSON<{ status: string }>("/v1/contribute/request-link", {
            organisation_id: orgId,
            email,
          });
          hide(existingForm);
          const success = document.getElementById("existing-org-success");
          show(success);
        } catch (err) {
          setError(
            "existing-org-error",
            err instanceof Error ? err.message : String(err),
          );
          submitBtn.disabled = false;
          submitBtn.textContent = "Email me a link";
        }
      });
    }
  }

  // --- Other organisations ------------------------------------------------
  const signupForm = document.getElementById(
    "signup-form",
  ) as HTMLFormElement | null;
  if (signupForm) {
    makePlaceAutocomplete(
      "signup-place-search",
      "signup-place-id",
      "signup-place-results",
    );

    signupForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = (
        document.getElementById("signup-name") as HTMLInputElement
      ).value.trim();
      const email = (
        document.getElementById("signup-email") as HTMLInputElement
      ).value.trim();
      const placeId = (
        document.getElementById("signup-place-id") as HTMLInputElement
      ).value;
      setError("signup-error", null);
      if (!placeId) {
        setError(
          "signup-error",
          "Please choose a place from the suggestions.",
        );
        return;
      }
      const submitBtn = signupForm.querySelector(
        "button[type=submit]",
      ) as HTMLButtonElement;
      submitBtn.disabled = true;
      submitBtn.textContent = "Sending…";
      try {
        await postJSON("/v1/contribute/signup", {
          name,
          email,
          primary_place_id: placeId,
        });
        hide(signupForm);
        show(document.getElementById("signup-success"));
      } catch (err) {
        setError(
          "signup-error",
          err instanceof Error ? err.message : String(err),
        );
        submitBtn.disabled = false;
        submitBtn.textContent = "Ask to join";
      }
    });
  }

  // --- Observation submission (signed in) ---------------------------------
  const obsForm = document.getElementById(
    "observation-form",
  ) as HTMLFormElement | null;
  if (obsForm) {
    makePlaceAutocomplete(
      "obs-place-search",
      "obs-place-id",
      "obs-place-results",
    );

    // Show/hide quantitative vs qualitative fields based on evidence_type
    const form = obsForm;
    function updateEvidenceFields() {
      const checked = form.querySelector<HTMLInputElement>(
        "input[name='evidence_type']:checked",
      );
      const quant = document.getElementById("quant-fields");
      const qual = document.getElementById("qual-fields");
      if (!checked) return;
      if (checked.value === "quantitative") {
        show(quant);
        hide(qual);
      } else {
        hide(quant);
        show(qual);
      }
    }
    const evidenceRadios = obsForm.querySelectorAll<HTMLInputElement>(
      "input[name='evidence_type']",
    );
    evidenceRadios.forEach((r) =>
      r.addEventListener("change", updateEvidenceFields),
    );
    updateEvidenceFields();

    const statementInput = document.getElementById(
      "statement",
    ) as HTMLTextAreaElement | null;
    const charCount = document.getElementById("statement-charcount");
    if (statementInput && charCount) {
      statementInput.addEventListener("input", () => {
        const len = statementInput.value.length;
        charCount.textContent = `${len} / 1000`;
      });
    }

    obsForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      setError("observation-error", null);
      const fd = new FormData(obsForm);
      const organisationId = root.dataset.organisationId ?? "";
      const placeId = (fd.get("place_id") ?? "") as string;
      if (!placeId) {
        setError(
          "observation-error",
          "Please select a place from the suggestions.",
        );
        return;
      }
      const evidenceType = fd.get("evidence_type") as string;
      const payload: Record<string, unknown> = {
        organisation_id: organisationId,
        place_id: placeId,
        period_start: fd.get("period_start"),
        theme: fd.get("theme"),
        statement: fd.get("statement"),
        evidence_type: evidenceType,
        confidence: fd.get("confidence"),
      };
      const periodEnd = fd.get("period_end");
      if (periodEnd) payload.period_end = periodEnd;
      const indicatorKey = fd.get("indicator_key");
      if (indicatorKey) payload.indicator_key = indicatorKey;
      if (evidenceType === "quantitative") {
        const val = fd.get("value");
        if (val !== null && val !== "") payload.value = Number(val);
        const unit = fd.get("unit");
        if (unit) payload.unit = unit;
      } else {
        const methodology = fd.get("methodology_note");
        if (methodology) payload.methodology_note = methodology;
      }

      const submitBtn = obsForm.querySelector(
        "button[type=submit]",
      ) as HTMLButtonElement;
      submitBtn.disabled = true;
      submitBtn.textContent = "Submitting…";
      try {
        await postJSON<{ status: string; observation_id: string }>(
          "/v1/observations",
          payload,
        );
        hide(obsForm);
        show(document.getElementById("observation-success"));
      } catch (err) {
        setError(
          "observation-error",
          err instanceof Error ? err.message : String(err),
        );
        submitBtn.disabled = false;
        submitBtn.textContent = "Submit observation";
      }
    });
  }

  // "Submit another" link — reset the form
  const submitAnother = document.getElementById("submit-another");
  if (submitAnother) {
    submitAnother.addEventListener("click", (e) => {
      e.preventDefault();
      const obsForm = document.getElementById(
        "observation-form",
      ) as HTMLFormElement | null;
      const success = document.getElementById("observation-success");
      if (obsForm) {
        obsForm.reset();
        updateEvidenceStateAfterReset(obsForm);
        show(obsForm);
      }
      if (success) hide(success);
    });
  }

  function updateEvidenceStateAfterReset(form: HTMLFormElement) {
    const quant = document.getElementById("quant-fields");
    const qual = document.getElementById("qual-fields");
    const checked = form.querySelector<HTMLInputElement>(
      "input[name='evidence_type']:checked",
    );
    if (checked && checked.value === "quantitative") {
      show(quant);
      hide(qual);
    } else {
      hide(quant);
      show(qual);
    }
  }
}

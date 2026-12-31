import { describe, expect, it } from "vitest";
import { renderMarkdown } from "../src/lib/markdown";

function render(text: string): HTMLElement {
  const div = document.createElement("div");
  div.innerHTML = renderMarkdown(text);
  return div;
}

describe("renderMarkdown", () => {
  it("shows HTML as text, whether block or inline", () => {
    const out = render('<script>x()</script>\n\nhi <img src=x onerror="x()"> there');
    expect(out.querySelector("script, img")).toBeNull();
    expect(out.textContent).toContain("<img src=x");
  });

  it.each([
    "[click](javascript:alert(1))",
    "[click](JaVaScRiPt:alert(1))",
    "[click](data:text/html,x)",
    "[click](&#106;avascript:alert(1))",
    "[click](//evil.example)",
  ])("drops the unsafe link in %s", (text) => {
    const out = render(text);
    expect(out.querySelector("a")).toBeNull();
    expect(out.textContent?.trim()).toBe("click");
  });

  it("cannot break out of a link's address", () => {
    const out = render('[click](<https://ok.org/" onclick="x()>)');
    expect(out.querySelector("a")?.getAttribute("onclick")).toBeNull();
  });

  it("does not load remote images", () => {
    expect(render("![chart](https://evil.example/x.png)").querySelector("img")).toBeNull();
  });

  it("keeps ordinary formatting", () => {
    const out = render("**Bold** and [a link](https://ok.org/?a=1&b=2)\n\n| a | b |\n|---|---|\n| 1 | 2 |");
    expect(out.querySelector("strong")?.textContent).toBe("Bold");
    expect(out.querySelector("a")?.getAttribute("href")).toBe("https://ok.org/?a=1&b=2");
    expect(out.querySelectorAll("td")).toHaveLength(2);
  });
});

import { Marked } from "marked";

// Answers are written by a model that reads text supplied by other people, so
// treat the markdown as untrusted: show any HTML as text, allow only ordinary
// links, and don't load remote images.
const SAFE_LINK = /^(?:https?:\/\/|mailto:|\/(?!\/)|#)/i;

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

const markdown = new Marked({
  gfm: true,
  // Keep single newlines, matching how the model tends to write.
  breaks: true,
  renderer: {
    html({ text }) {
      return escapeHtml(text);
    },
    link({ href, tokens }) {
      const label = this.parser.parseInline(tokens);
      if (!SAFE_LINK.test(href)) return label;
      return `<a href="${escapeHtml(href)}" rel="noopener nofollow">${label}</a>`;
    },
    image({ text }) {
      return escapeHtml(text);
    },
  },
});

export function renderMarkdown(text: string): string {
  return markdown.parse(text, { async: false });
}

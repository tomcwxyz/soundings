import type { APIRoute } from "astro";

// The question bank was called the corpus until December 2026.
export const GET: APIRoute = ({ redirect }) => redirect("/question-bank", 301);

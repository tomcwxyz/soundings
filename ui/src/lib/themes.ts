/**
 * What an observation can be about. Must match server/soundings/seed/themes.py,
 * which tests/themes.test.ts checks. Kept here so forms and filters work even if
 * the API doesn't respond.
 */
export const THEMES: Record<string, string> = {
  children_families: "Children & Families",
  climate_environment: "Climate & Environment",
  crime: "Crime & Safety",
  debt: "Debt & Financial Exclusion",
  digital_exclusion: "Digital Exclusion",
  disability_care: "Disability & Care",
  education: "Education",
  employment: "Employment",
  food_insecurity: "Food Insecurity",
  health: "Health",
  housing: "Housing",
  immigration_asylum: "Immigration & Asylum",
  money: "Income & Poverty",
  local_support: "Local Organisations & Funding",
  mental_health: "Mental Health",
  population: "Population",
  social_isolation: "Social Isolation",
  transport: "Transport",
};

export function themeLabel(key: string): string {
  return THEMES[key] ?? key.replaceAll("_", " ");
}

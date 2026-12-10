// Example requests in the JSON format Component 4 sends to POST /recommendations.
// Dates are counted from today, so the examples keep working.

function day(offset) {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function examples() {
  return [
    ["Family in Ella, knee pain", {
      destination: "Ella", check_in: day(20), check_out: day(23), dates_fixed: false, adults: 2, children: 1,
      travel_purpose: "family", budget_lkr: { max: 15000 }, budget_total_lkr: 100000,
      wishes: { quiet: "high", pool: "low" }, health: ["mobility"], health_consent: false,
      interests: ["nature", "wildlife"], want_to_visit: ["Yala"], top_k: 5 }],
    ["Heart patient in Galle", {
      destination: "Galle", check_in: day(4), check_out: day(7), adults: 3, health: ["heart"], top_k: 5 }],
    ["4 friends, hiking", {
      destination: "Ella", check_in: day(14), check_out: day(16), adults: 4, travel_purpose: "friends",
      budget_lkr: { max: 18000 }, interests: ["hiking"], top_k: 5 }],
    ["6 friends, no breakfast", {
      destination: "Mirissa", check_in: day(35), check_out: day(37), adults: 6, travel_purpose: "friends",
      budget_total_lkr: 300000, must: ["ac"], not_needed: ["breakfast"], top_k: 5 }],
    ["Tonight in Negombo", {
      destination: "Negombo", check_in: day(0), check_out: day(1), adults: 1, budget_lkr: { max: 15000 }, top_k: 5 }],
    ["SLTDA registered only", {
      destination: "Kandy", check_in: day(10), check_out: day(12), adults: 2, must: ["registered"],
      wishes: { pool: "medium" }, top_k: 5 }],
    ["Tangalle, searched live", {
      destination: "Tangalle", check_in: day(50), check_out: day(53), adults: 2, travel_purpose: "couple",
      wishes: { breakfast: "high" }, top_k: 5 }],
    ["Overpriced hotels", {
      destination: "Galle", check_in: day(45), check_out: day(47), adults: 2, travel_purpose: "couple",
      wishes: { beach: "high", spa: "medium" }, top_k: 5 }],
    ["Overpriced only for you", {
      destination: "Trincomalee", check_in: day(45), check_out: day(47), adults: 2, travel_purpose: "couple",
      wishes: { spa: "high", view: "medium" }, not_needed: ["pool", "bar", "breakfast"], top_k: 5 }],
  ];
}

export const pretty = (obj) => JSON.stringify(obj, null, 2);

// The fields, in plain words (shown under the box).
export const FIELDS = [
  ["destination", "the town to stay in (required), e.g. \"Kandy\""],
  ["check_in, check_out", "dates as YYYY-MM-DD (or \"nights\" without dates); \"dates_fixed\": false if they may move"],
  ["adults, children", "who is coming"],
  ["budget_lkr", "{\"max\": 15000} = at most Rs 15,000 a night (a must-have); \"budget_total_lkr\" = for the whole trip"],
  ["must", "must-haves: quiet, beach, pool, wifi, breakfast, parking, view, ac, family_room, spa, nature, near_hospital, low_steps, wheelchair_access, flat_ground, registered"],
  ["wishes", "nice to have, with how much: {\"pool\": \"high\" | \"medium\" | \"low\"}"],
  ["not_needed", "things the tourist doesn't want to pay for: pool, bar, breakfast, beachfront"],
  ["health", "heart, breathing, mobility, elderly, wheelchair - each becomes a must-have; \"health_consent\": true to share it with Component 3"],
  ["interests, travel_purpose, want_to_visit", "e.g. [\"hiking\"], \"family\", [\"Yala\"] (for Component 3 and the score)"],
  ["top_k", "how many hotels to show (default 5)"],
];

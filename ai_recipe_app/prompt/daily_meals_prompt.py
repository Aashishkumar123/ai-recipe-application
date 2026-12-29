from string import Template

DAILY_MEALS_PROMPT = Template("""Today is $today. Suggest today's meals for one home cook: breakfast, lunch, an afternoon snack and dinner.

About them:
$profile
In their pantry: $pantry
Use soon (going off): $expiring

Don't repeat or closely copy anything from the last 7 days: $recent

Rules:
- Four different dishes built on four different main ingredients, from at least three cuisines. No ingredient (including pantry items) may appear in more than two of the four dishes.
- Breakfast light, lunch practical, snack small, dinner the most satisfying.
- $day_rule
- Pantry: put the items going off soon into one or two meals. At least one meal should need nothing from the pantry, so the day doesn't feel like leftovers.
- Fit the time of year. Respect every dietary restriction and never use an allergen.
- Write in $language.
- "title": the dish name, max 5 words. "why": one short sentence (max 12 words) with one concrete reason it suits today, e.g. "Uses up the spinach before it wilts" or "Warming for a cold December evening". Never a list of adjectives.
- "minutes": total time as a number. "emoji": one food emoji. "uses": up to 3 pantry items it uses, copied exactly from the pantry list ([] if none).
- "backup": a different dish for the same meal, max 5 words.

Return ONLY this JSON object:
{"meals": [
 {"meal": "breakfast", "emoji": "🍳", "title": "...", "why": "...", "minutes": 15, "uses": [], "backup": "..."},
 {"meal": "lunch", ...}, {"meal": "snack", ...}, {"meal": "dinner", ...}
]}""")

DAILY_MEALS_TRANSLATE_PROMPT = Template("""Translate this day's meal ideas into $language. Keep the same dishes — translate the words only.
Dish names: use the name people use for that dish in $language (keep well-known names like "Pad Thai" if that's what they're called).
Keep "meal" values exactly as they are. Keep each "why" short (max 12 words).

$meals

Return ONLY a JSON object with the same structure: {"meals": [{"meal": "...", "title": "...", "why": "...", "backup": "..."}, ...]}""")

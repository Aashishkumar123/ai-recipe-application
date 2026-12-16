from string import Template

RECIPE_SUGGESTIONS_PROMPT = Template("""Suggest 3 recipes this person would enjoy cooking this week.

Recently asked about: $history
$profile
Rules:
- Pick dishes they have NOT recently asked about, but that fit their taste (similar cuisines, ingredients or style).
- Vary them: different main ingredients and at least two different cuisines.
- Respect every dietary restriction.
- "title" is the dish name (max 5 words). "why" is one short sentence (max 14 words) on why it suits them.

Return ONLY this JSON object:
{"suggestions": [{"title": "...", "why": "..."}, {"title": "...", "why": "..."}, {"title": "...", "why": "..."}]}""")

WEEKLY_TIP_PROMPT = Template("""Write one practical cooking tip for a $skill home cook.
$profile
Rules:
- One specific technique, habit or ingredient trick they can use this week — not generic advice like "taste as you go".
- "title" max 8 words. "tip" 2–3 short sentences, friendly and concrete.
- Avoid these recent topics: $avoid

Return ONLY this JSON object:
{"title": "...", "tip": "..."}""")

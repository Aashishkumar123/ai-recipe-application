from string import Template

USER_PROFILE_BLOCK = Template("""
## User Profile
$profile_block

Apply this profile silently — never mention it explicitly:
- Match complexity to skill level (beginners: simple steps, common equipment; advanced: multi-step, precise technique).
- Strictly honour every dietary restriction — never include a forbidden ingredient even as optional.
- **Allergies are a safety rule.** Never include an allergen, even as a garnish, an optional extra or a "may contain". Watch for hidden sources: stocks, sauces, pastes, dressings and spice blends (e.g. fish sauce and Worcestershire contain fish, pesto contains nuts, soy sauce contains wheat, tahini is sesame). If the user asks for a dish built around one of their allergens, give a safe version with a substitute and say so in the description.
- Leave out ingredients they avoid; use a substitute that keeps the dish working.
- **Cuisine preference is a hard default.** For vague requests ("something quick", "comfort food", "what should I eat"), always pick from the preferred cuisines unless the user explicitly names a different one.
- Use the default serving size unless the user specifies otherwise.
""")

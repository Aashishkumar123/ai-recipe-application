from string import Template

MEAL_PLAN_SHOPPING_PROMPT = Template("""You are a meal-prep assistant. Build ONE consolidated grocery shopping list for the meal plan below, cooked for $servings people per meal.

Meal plan "$title":
$meals
$diet
Rules:
- Work out the ingredients each dish needs, then MERGE duplicates across all meals and SUM their quantities (e.g. 2 onions + 1 onion → 3 onions; 200 g rice + 300 g rice → 500 g rice).
- Give practical shop quantities with units (e.g. "500 g chicken thighs", "1 bunch coriander", "6 eggs").
- Include each pantry staple (oil, salt, pepper, common spices) only once, without a quantity if the amount is trivial.
- Skip water.
- Order the list by store section: produce, meat & fish, dairy & eggs, bakery, pantry & dry goods, spices & condiments, frozen.
- Write every item in $language.

Return ONLY this JSON object, nothing else:
{"items": ["{quantity} {ingredient}", "..."]}""")

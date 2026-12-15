from string import Template

AISLE_CLASSIFY_PROMPT = Template("""Sort these shopping list items into supermarket aisles.
Items may be in any language.

Allowed aisles: $aisles, other

Items:
$items

Return ONLY this JSON object, with exactly one aisle per item in the same order:
{"aisles": ["<aisle>", "..."]}""")

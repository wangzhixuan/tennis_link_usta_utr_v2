"""Shared ranking-list and division helpers."""


def is_mixed_team_division(division):
    if not division:
        return False
    lower = division.lower()
    return "mixed" in lower and "team" in lower


def build_ranking_list_name(division, gender=None):
    """Convert 'Girls U12' -> "Girls' 12 National Standings List (combined)"."""
    if not division:
        return None
    parts = division.split()
    gender_word = next(
        (p.capitalize() for p in parts if p.lower() in ("girls", "boys")), None)
    age = next(
        (p for p in parts
         if p.isdigit() or (p.lower().startswith("u") and p[1:].isdigit())), None)
    if age and age.lower().startswith("u"):
        age = age[1:]
    if gender_word is None and gender:
        g = (gender or "").upper()
        if g in ("F", "FEMALE"):
            gender_word = "Girls"
        elif g in ("M", "MALE"):
            gender_word = "Boys"
    if gender_word and age:
        return f"{gender_word}' {age} National Standings List (combined)"
    return None


def get_points_for_list(rankings, list_name):
    if not list_name:
        return None
    lower = list_name.lower()
    for r in rankings or []:
        if (r.get("display_label") or "").lower() == lower:
            return r.get("points")
    return None

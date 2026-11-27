import json
import math
import re
from pathlib import Path

from .text import norm

# Rhône commune centres from the French administrative boundaries API (see docs/sources.md).
CENTRES = {
    norm(k): v for k, v in json.loads(Path(__file__).with_name("communes.json").read_text()).items()
}
ALIASES = {
    "oullins": "oullins pierre benite",
    "pierre benite": "oullins pierre benite",
    "eurexpo": "chassieu",
    "eurexpo lyon": "chassieu",
    "lyon part dieu": "lyon",
    "lyon confluence": "lyon",
}
POSTCODES = {}
for name, (_, _, codes) in CENTRES.items():
    for code in codes:
        POSTCODES.setdefault(code, set()).add(name)
POSTCODES["69000"] = {"lyon"}


def distance_km(a, b):
    y1, x1, y2, x2 = map(math.radians, (*a, *b))
    h = math.sin((y2 - y1) / 2) ** 2 + math.cos(y1) * math.cos(y2) * math.sin((x2 - x1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def commune(location, postal_code):
    for label in re.split(r"[,;/]|\s+-\s+", location or ""):
        name = norm(re.sub(r"\b\d{5}\b", "", label))
        if re.fullmatch(r"lyon(?: \d{1,2}(?:e|er|eme)?(?: arrondissement)?)?", name):
            return "lyon"
        if (name := ALIASES.get(name, name)) in CENTRES:
            return name
    candidates = POSTCODES.get(postal_code, set())
    return next(iter(candidates)) if len(candidates) == 1 else None


def area(job, cfg):
    city = commune(job.location, job.postal_code)
    preferred = {ALIASES.get(norm(c), norm(c)) for c in cfg.cities}
    point = (job.latitude, job.longitude)
    approximate = None in point
    if city and approximate:
        point = tuple(CENTRES[city][:2])
    if None in point:
        return False, "Localisation à vérifier", 0
    km = distance_km(cfg.centre, point)
    if city and city not in preferred and not cfg.include_nearby:
        return False, "Commune hors de la liste ciblée", 0
    if km > cfg.radius_km:
        return False, f"Hors rayon ({km:.1f} km à vol d’oiseau)", 0
    detail = "centre de commune" if approximate else "coordonnées de l’offre"
    points = max(5, (12 if approximate else 14) - int(km / cfg.radius_km * 5))
    return True, f"{km:.1f} km à vol d’oiseau ({detail})", points

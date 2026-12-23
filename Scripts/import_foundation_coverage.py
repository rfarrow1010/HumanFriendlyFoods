#!/usr/bin/env python3
"""Reproduce Foundation Foods ingredient coverage and Foundation record clean-up.

Foundation Foods is preferred over SR Legacy wherever USDA publishes a complete
Foundation record (energy, protein, fat and carbohydrate) for the same identity.

Inputs:
- An FDC API snapshot written by the `fetch` subcommand. USDA's 2026-10-29 Foundation CSV
  archive no longer ships its food or nutrient tables, and its JSON archive rounds amounts
  to three significant figures, so full-precision amounts come from the batch
  `/v1/foods` endpoint.
- The official Foundation JSON archive, which cross-checks every snapshot description and
  amount used, so the snapshot cannot silently drift from USDA's published release.
- The official SR Legacy CSV archive, which supplies reviewed household portions; Foundation
  records rarely publish any. Each such portion cites its SR Legacy record.

Clean-up of existing records:
- Older Foundation imports stored 0.0 for nutrients USDA does not report. Consumers treat
  an absent nutrient as unmeasured, so these placeholders are removed (required macros are
  kept, because every food must state them).
- Records whose primary source is SR Legacy but whose annotation said `foundation` are
  re-annotated `srLegacy`; their data is unchanged.
"""

import argparse
import json
import math
import re
import urllib.request
import zipfile
from pathlib import Path

from import_ingredient_coverage import (
    FISH, LAND_MEAT, NOT_KOSHER_SEAFOOD, PLANT, PORK, SR_LEGACY_URL, table, write_foods,
)
from import_meat_variants import REQUIRED


ROOT = Path(__file__).resolve().parent.parent
FOUNDATION_JSON_URL = ("https://fdc.nal.usda.gov/fdc-datasets/"
                       "FoodData_Central_foundation_food_json_2026-10-29.zip")
API_URL = "https://api.nal.usda.gov/fdc/v1/foods"
ACCESS_DATE = "2026-12-22"

# Ordered USDA nutrient numbers; the first reported value is used. Energy prefers Atwater
# specific factors (958), then general factors (957), then older analytical energy (208),
# matching the repository's existing Foundation records.
NUTRIENTS = {
    "calories": ("958", "957", "208"), "water": ("255",), "protein": ("203",), "fat": ("204",),
    "carbohydrates": ("205", "205.2"), "fiber": ("291", "293"), "sugar": ("269.3", "269"),
    "calcium": ("301",), "iron": ("303",), "magnesium": ("304",), "phosphorus": ("305",),
    "potassium": ("306",), "sodium": ("307",), "zinc": ("309",), "copper": ("312",),
    "selenium": ("317",), "fluoride": ("313",), "vitaminC": ("401",), "thiamin": ("404",),
    "riboflavin": ("405",), "niacin": ("406",), "pantothenicAcid": ("410",),
    "vitaminB6": ("415",), "folate": ("417",), "choline": ("421",), "vitaminB12": ("418",),
    "vitaminA": ("320",), "vitaminE": ("323",), "vitaminD": ("328",), "vitaminK": ("430",),
    "saturatedFat": ("606",), "transFat": ("605",), "alphaLinolenicAcid": ("851",),
}
UNITS = {"g": "g", "mg": "mg", "µg": "µg", "ug": "µg", "kcal": "kcal"}

DAIRY = ["vegetarian", "glutenFree", "nutFree", "soyFree", "eggFree", "halal", "kosher", "dairy"]
VEGETABLE = PLANT + ["vegetables"]
GLUTEN_GRAIN = [a for a in PLANT if a != "glutenFree"] + ["grains"]
EGG_WHITE = ["vegetarian", "glutenFree", "lactoseIntolerant", "nutFree", "soyFree", "halal",
             "kosher", "protein"]


def sr(fdc_id, description, reviewed):
    return ("sr", fdc_id, description, reviewed)


# Foundation FDC ID: (exact USDA description, friendly name, filename, attributes, portions).
# Portions are reviewed like the SR Legacy importers: unlisted labels fail, None excludes a
# label, and ounces/pounds are exact mass units already supplied by consumers. A tuple value
# (name, units) scales the USDA amount, e.g. USDA's 0.5 breast is one "half breast".
FOODS = {
    "2727574": ("Beef, top sirloin steak, raw", "Top sirloin steak", "TopSirloinSteak.json",
                LAND_MEAT, [sr("168726", 'Beef, top sirloin, steak, separable lean and fat, trimmed to 1/8" fat, all grades, raw', {"steak": "steak"})]),
    "2727573": ("Beef, tenderloin steak, raw", "Beef tenderloin steak", "BeefTenderloinSteak.json",
                LAND_MEAT, [sr("169542", 'Beef, tenderloin, steak, separable lean and fat, trimmed to 1/8" fat, all grades, raw', {"steak": "steak"})]),
    "2646174": ("Beef, chuck, roast, boneless, choice, raw", "Chuck roast", "ChuckRoast.json",
                LAND_MEAT, []),
    "746760": ('Beef, round, eye of round roast, boneless, separable lean only, trimmed to 0" fat, select, raw',
               "Eye of round roast", "EyeOfRoundRoast.json", LAND_MEAT,
               [sr("171745", 'Beef, round, eye of round roast, boneless, separable lean and fat, trimmed to 0" fat, all grades, raw', {"roast": "roast"})]),
    "2646173": ("Beef, round, top round, boneless, choice, raw", "Top round", "TopRound.json",
                LAND_MEAT, []),
    "2727570": ("Lamb, ground, raw", "Ground lamb", "GroundLamb.json", LAND_MEAT, []),
    "2727571": ("Bison, ground, raw", "Ground bison", "GroundBison.json", LAND_MEAT, []),
    "2727576": ("Pork, belly, with skin, raw", "Pork belly", "PorkBelly.json", PORK, []),
    "2727569": ("Chicken, breast, meat and skin, raw", "Chicken breast, with skin",
                "ChickenBreastWithSkin.json", LAND_MEAT,
                [sr("171474", "Chicken, broilers or fryers, breast, meat and skin, raw",
                    {"breast, bone removed": ("half breast", 0.5),
                     "breast, bone removed (yield from 1 lb ready-to-cook chicken)": None})]),
    "2727567": ("Chicken, thigh, meat and skin, raw", "Chicken thigh, with skin",
                "ChickenThighWithSkin.json", LAND_MEAT,
                [sr("172385", "Chicken, broilers or fryers, thigh, meat and skin, raw", {"thigh with skin": "thigh"})]),
    "2727566": ("Chicken, drumstick, meat and skin, raw", "Chicken drumstick, with skin",
                "ChickenDrumstickWithSkin.json", LAND_MEAT,
                [sr("172373", "Chicken, broilers or fryers, drumstick, meat and skin, raw",
                    {"drumstick with skin": "drumstick", "drumstick": None})]),
    "2727568": ("Chicken, wing, meat and skin, raw", "Chicken wing, with skin",
                "ChickenWingWithSkin.json", LAND_MEAT,
                [sr("172390", "Chicken, broilers or fryers, wing, meat and skin, raw", {"piece": "wing", "package": None})]),
    "2684442": ("Fish, tilapia, farm raised, raw", "Tilapia", "Tilapia.json", FISH,
                [sr("175176", "Fish, tilapia, raw", {"fillet": "fillet"})]),
    "2747656": ("Halibut, frozen, wild caught", "Halibut", "Halibut.json", FISH,
                [sr("174200", "Fish, halibut, Atlantic and Pacific, raw", {"fillet": "fillet"})]),
    "2747673": ("Tuna, ahi or yellowfin, frozen, wild caught", "Yellowfin tuna",
                "YellowfinTuna.json", FISH, []),
    "2684445": ("Fish, catfish, farm raised, raw", "Catfish", "Catfish.json", NOT_KOSHER_SEAFOOD,
                [sr("175165", "Fish, catfish, channel, farmed, raw", {"fillet": "fillet"})]),
    "333374": ("Fish, haddock, raw", "Haddock", "Haddock.json", FISH,
               [sr("171964", "Fish, haddock, raw", {"fillet": "fillet"})]),
    "2747658": ("Mahi mahi, frozen, wild caught", "Mahi mahi", "MahiMahi.json", FISH,
                [sr("171959", "Fish, mahimahi, raw", {"fillet": "fillet"})]),
    "2747672": ("Swordfish, frozen, wild caught", "Swordfish", "Swordfish.json", NOT_KOSHER_SEAFOOD,
                [sr("173703", "Fish, swordfish, raw",
                    {'piece (4-1/2" x 2-1/8" x 7/8")': 'piece (4-1/2" x 2-1/8" x 7/8")'})]),
    "2768188": ("Alaska Pollock, raw", "Alaska pollock", "AlaskaPollock.json", FISH,
                [sr("175130", "Fish, pollock, Alaska, raw (may contain additives to retain moisture)",
                    {"fillet": "fillet"})]),
    "2747668": ("Sea bass, Chilean, frozen, wild caught", "Chilean sea bass", "ChileanSeaBass.json",
                FISH, []),
    "2747669": ("Snapper, frozen, wild caught", "Snapper", "Snapper.json", FISH,
                [sr("173698", "Fish, snapper, mixed species, raw", {"fillet": "fillet"})]),
    "2747667": ("Scallops, sea, frozen, wild caught", "Scallops", "Scallops.json",
                NOT_KOSHER_SEAFOOD, []),
    "2747666": ("Scallops, bay, Patagonian, frozen, wild caught", "Bay scallops",
                "BayScallops.json", NOT_KOSHER_SEAFOOD, []),
    "2747657": ("Lobster, tail only, frozen, wild caught", "Lobster tail", "LobsterTail.json",
                NOT_KOSHER_SEAFOOD, []),
    "2684446": ("Crustaceans, crab, blue swimming, lump, pasteurized, refrigerated",
                "Lump crab meat", "LumpCrabMeat.json", NOT_KOSHER_SEAFOOD, []),
    "2747671": ("Squid (calamari), frozen, tubes only", "Squid", "Squid.json",
                NOT_KOSHER_SEAFOOD, []),
    "747997": ("Eggs, Grade A, Large, egg white", "Egg white", "EggWhite.json", EGG_WHITE,
               [sr("172183", "Egg, white, raw, fresh", {"large": "large", "cup": "cup"})]),
    "2685577": ("Eggplant, raw", "Eggplant", "Eggplant.json", VEGETABLE,
                [sr("169228", "Eggplant, raw",
                    {"cup, cubes": "cup, cubes",
                     "eggplant, unpeeled (approx 1-1/4 lb)": "eggplant, unpeeled (approx 1-1/4 lb)",
                     "eggplant, peeled (yield from 1-1/4 lb)": None})]),
    "2003601": ("Mushroom, crimini", "Cremini mushroom", "CreminiMushroom.json", VEGETABLE,
                [sr("168434", "Mushrooms, brown, italian, or crimini, raw",
                    {"cup whole": "cup whole", "cup sliced": "cup sliced", "piece whole": "piece"})]),
    "1999628": ("Mushrooms, shiitake", "Shiitake mushroom", "ShiitakeMushroom.json", VEGETABLE,
                [sr("169242", "Mushrooms, shiitake, raw", {"piece whole": "piece"})]),
    "2003598": ("Mushroom, portabella", "Portobello mushroom", "PortobelloMushroom.json", VEGETABLE,
                [sr("169255", "Mushrooms, portabella, raw", {"cup diced": "cup diced", "piece whole": "piece"})]),
    "1999627": ("Mushroom, oyster", "Oyster mushroom", "OysterMushroom.json", VEGETABLE,
                [sr("168580", "Mushrooms, oyster, raw",
                    {"large": "large", "small": "small", "cup sliced": "cup sliced"})]),
    "2003600": ("Mushroom, enoki", "Enoki mushroom", "EnokiMushroom.json", VEGETABLE,
                [sr("169382", "Mushrooms, enoki, raw",
                    {"large": None, "medium": None, "cup whole": "cup whole", "cup sliced": "cup sliced"})]),
    "2346404": ("Sweet potatoes, orange flesh, without skin, raw", "Raw sweet potato",
                "RawSweetPotato.json", VEGETABLE,
                [sr("168482", "Sweet potato, raw, unprepared (Includes foods for USDA's Food Distribution Program)",
                    {"cup, cubes": "cup, cubes", 'sweetpotato, 5" long': 'sweet potato, 5" long'})]),
    "2710826": ("Corn, sweet, yellow and white kernels, fresh, raw", "Sweet corn", "SweetCorn.json",
                VEGETABLE,
                [sr("169998", "Corn, sweet, yellow, raw",
                    {"cup": "cup", 'ear, large (7-3/4" to 9" long) yields': "ear, large",
                     'ear, medium (6-3/4" to 7-1/2" long) yields': "ear, medium",
                     'ear, small (5-1/2" to 6-1/2" long)': "ear, small"})]),
    "2747661": ("Peppers, jalapeno, seeded, raw", "Jalapeno pepper", "JalapenoPepper.json", VEGETABLE,
                [sr("168576", "Peppers, jalapeno, raw", {"cup, sliced": "cup, sliced", "pepper": "pepper"})]),
    "2747662": ("Peppers, poblano, seeded, raw", "Poblano pepper", "PoblanoPepper.json", VEGETABLE, []),
    "2685570": ("Squash, winter, butternut, raw", "Butternut squash", "ButternutSquash.json", VEGETABLE,
                [sr("169295", "Squash, winter, butternut, raw", {"cup, cubes": "cup, cubes"})]),
    "2685571": ("Squash, winter, acorn, raw", "Acorn squash", "AcornSquash.json", VEGETABLE,
                [sr("168472", "Squash, winter, acorn, raw",
                    {"cup, cubes": "cup, cubes", "squash (4 inch dia)": "squash"})]),
    "2710822": ("Arugula, baby, raw", "Arugula", "Arugula.json", VEGETABLE,
                [sr("169387", "Arugula, raw", {"leaf": "leaf", "cup": "cup"})]),
    "2685576": ("Beets, raw", "Beets", "Beets.json", VEGETABLE,
                [sr("169145", "Beets, raw", {"cup": "cup", 'beet (2" dia)': "beet"})]),
    "2747659": ("Parsnips, raw", "Parsnips", "Parsnips.json", VEGETABLE,
                [sr("170417", "Parsnips, raw", {"cup slices": "cup slices"})]),
    "2685574": ("Collards, raw", "Collard greens", "CollardGreens.json", VEGETABLE,
                [sr("170406", "Collards, raw", {"cup, chopped": "cup, chopped"})]),
    "2747655": ("Fennel, bulb, raw", "Fennel bulb", "FennelBulb.json", VEGETABLE,
                [sr("169385", "Fennel, bulb, raw", {"cup, sliced": "cup, sliced", "bulb": "bulb"})]),
    "2710828": ("Farro, pearled, dry, raw", "Farro", "Farro.json", GLUTEN_GRAIN, []),
    "2710820": ("Bulgur, dry, raw", "Bulgur", "Bulgur.json", GLUTEN_GRAIN,
                [sr("170688", "Bulgur, dry", {"cup": "cup"})]),
    "2512378": ("Buckwheat, whole grain", "Buckwheat", "Buckwheat.json", PLANT + ["grains"],
                [sr("170286", "Buckwheat", {"cup": "cup"})]),
    "2710821": ("Wild rice, dry, raw", "Wild rice", "WildRice.json", PLANT + ["grains"],
                [sr("169726", "Wild rice, raw", {"cup": "cup"})]),
    "2512379": ("Millet, whole grain", "Millet", "Millet.json", PLANT + ["grains"],
                [sr("169702", "Millet, raw", {"cup": "cup"})]),
    "2257046": ("Oat milk, unsweetened, plain, refrigerated", "Oat milk", "OatMilk.json", PLANT, []),
    "2257045": ("Almond milk, unsweetened, plain, refrigerated", "Almond milk", "AlmondMilk.json",
                [a for a in PLANT if a != "nutFree"],
                [sr("174832", "Beverages, almond milk, unsweetened, shelf stable", {"cup": "cup"})]),
    "1999630": ("Soy milk, unsweetened, plain, shelf stable", "Soy milk", "SoyMilk.json",
                [a for a in PLANT if a != "soyFree"],
                [sr("175215", "Soymilk (all flavors), unsweetened, with added calcium, vitamins A and D",
                    {"cup": "cup"})]),
    "746766": ("Cheese, ricotta, whole milk", "Ricotta cheese", "RicottaCheese.json", DAIRY,
               [("foundation", {"1 cup": "cup", "0.2 cup": None, "0.5 cup": None})]),
    "746767": ("Cheese, swiss", "Swiss cheese", "SwissCheese.json", DAIRY,
               [("foundation", {"1 slice, regular": "slice", "1 slice, thin": "thin slice"}),
                sr("171251", "Cheese, swiss",
                   {"cup, diced": "cup, diced", "cup, shredded": "cup, shredded", "cup, melted": None,
                    "cubic inch": None, "slice (1 oz)": None})]),
    "2647438": ("Cheese, monterey jack, solid", "Monterey Jack cheese", "MontereyJackCheese.json", DAIRY,
                [sr("170844", "Cheese, monterey",
                    {"cup, diced": "cup, diced", "cup, shredded": "cup, shredded", "cubic inch": None,
                     "slice (1 oz)": "slice", "package (6 oz)": None})]),
    "2647440": ("Cheese, provolone, sliced", "Provolone cheese", "ProvoloneCheese.json", DAIRY,
                [sr("170850", "Cheese, provolone",
                    {"cup, diced": "cup, diced", "cubic inch": None, "slice (1 oz)": "slice",
                     "package (6 oz)": None})]),
    "2647442": ("Cheese, queso fresco, solid", "Queso fresco", "QuesoFresco.json", DAIRY, []),
    "2647443": ("Cheese, cotija, solid", "Cotija cheese", "CotijaCheese.json", DAIRY,
                [sr("170898", "Cheese, mexican, queso cotija", {"tsp": "tsp"})]),
}

OUNCE_OR_POUND = {"oz", "lb", "oz, boneless"}


def fetch(ids, path, api_key):
    foods = []
    ids = sorted(set(ids))
    for start in range(0, len(ids), 20):
        body = json.dumps({"fdcIds": ids[start:start + 20], "format": "full"}).encode()
        request = urllib.request.Request(f"{API_URL}?api_key={api_key}", data=body,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            foods.extend(json.load(response))
    missing = set(ids) - {food["fdcId"] for food in foods}
    if missing:
        raise ValueError(f"FDC API omitted {sorted(missing)}")
    path.write_text(json.dumps(sorted(foods, key=lambda f: f["fdcId"]), indent=1), encoding="utf-8")


def normalized(text):
    """USDA descriptions can contain non-breaking or doubled spaces."""
    return " ".join(text.split())


def reported(food):
    return {item["nutrient"]["number"]: item for item in food["foodNutrients"]
            if item.get("amount") is not None and item["nutrient"].get("number")}


def load_sources(snapshot, foundation_archive):
    foods = {str(f["fdcId"]): f for f in json.loads(Path(snapshot).read_text(encoding="utf-8"))}
    with zipfile.ZipFile(foundation_archive) as archive:
        [member] = [name for name in archive.namelist() if name.endswith(".json")]
        release = {str(f["fdcId"]): f for f in json.load(archive.open(member))["FoundationFoods"]}
    for fdc_id, food in foods.items():
        published = release.get(fdc_id)
        if published is None or normalized(published["description"]) != normalized(food["description"]):
            raise ValueError(f"Snapshot food {fdc_id} is not in the Foundation release as described")
        published_values = reported(published)
        for number, item in reported(food).items():
            if number not in published_values:
                continue
            expected = published_values[number]["amount"]
            # The release rounds to three significant figures.
            if not math.isclose(item["amount"], expected, rel_tol=0.006, abs_tol=0.0006):
                raise ValueError(f"Snapshot {fdc_id} nutrient {number} {item['amount']} != {expected}")
    return foods


def nutrients(food):
    values = reported(food)
    result = []
    for name, numbers in NUTRIENTS.items():
        number = next((n for n in numbers if n in values), None)
        if number is None:
            continue
        item = values[number]
        unit = item["nutrient"]["unitName"]
        if unit not in UNITS:
            raise ValueError(f"Unknown unit {unit} for {food['fdcId']} {name}")
        # Carbohydrate by difference can fall slightly below zero for meats and fish
        # through measurement error; no food has negative carbohydrate.
        amount = max(float(item["amount"]), 0.0)
        result.append({"name": name, "unit": UNITS[unit], "amountPer100g": amount})
    missing = REQUIRED - {n["name"] for n in result}
    if missing:
        raise ValueError(f"Foundation {food['fdcId']} lacks required {sorted(missing)}")
    return result


def sr_portions(sr_archive, wanted):
    with zipfile.ZipFile(sr_archive) as archive:
        descriptions = {row["fdc_id"]: row["description"] for row in table(archive, "food")
                        if row["fdc_id"] in wanted}
        portions = {fdc_id: [] for fdc_id in wanted}
        for row in table(archive, "food_portion"):
            if row["fdc_id"] in portions:
                portions[row["fdc_id"]].append(row)
    return descriptions, portions


def add_unit(units, label, value, grams_per_usda_amount, fdc_id):
    if value is None:
        return
    if isinstance(value, tuple):
        value, count = value
        grams = grams_per_usda_amount * count
    else:
        grams = grams_per_usda_amount
    if grams <= 0:
        raise ValueError(f"Non-positive portion {label!r} for {fdc_id}")
    if value not in {unit["unitFullName"] for unit in units}:
        units.append({"unitFullName": value, "unitAbbreviation": "", "portionInGrams": grams})


def citation(description, dataset, fdc_id, note=""):
    return ("U.S. Department of Agriculture, Agricultural Research Service. "
            f"({ACCESS_DATE}). {description} via {dataset}{note}. USDA FoodData Central. "
            f"https://api.nal.usda.gov/fdc/v1/food/{fdc_id}")


def generate(snapshot, foundation_archive, sr_archive, foods_dir):
    foods = load_sources(snapshot, foundation_archive)
    wanted = {source[1] for spec in FOODS.values() for source in spec[4] if source[0] == "sr"}
    sr_descriptions, sr_rows = sr_portions(sr_archive, wanted)
    generated_files = {spec[2] for spec in FOODS.values()}
    existing = {json.loads(path.read_text(encoding="utf-8"))["name"].casefold()
                for path in foods_dir.glob("*.json") if path.name not in generated_files}
    generated = {}
    for fdc_id, (description, name, filename, attributes, portion_sources) in FOODS.items():
        food = foods.get(fdc_id)
        if food is None or normalized(food["description"]) != description or food["dataType"] != "Foundation":
            raise ValueError(f"Unexpected USDA identity/description/type for {fdc_id}")
        if name.casefold() in existing:
            raise ValueError(f"Food name already exists: {name}")
        units = [{"unitFullName": "gram", "unitAbbreviation": "g", "portionInGrams": 1.0}]
        sources = [citation(description, "Foundation Foods", fdc_id)]
        for source in portion_sources:
            if source[0] == "foundation":
                reviewed = source[1]
                for portion in food.get("foodPortions", []):
                    unit = portion.get("measureUnit", {}).get("name", "")
                    if unit == "RACC":
                        continue
                    label = f"{portion['amount']:g} {unit}" + (f", {portion['modifier']}" if portion.get("modifier") else "")
                    if label not in reviewed:
                        raise ValueError(f"Unreviewed Foundation portion {label!r} for {fdc_id}")
                    add_unit(units, label, reviewed[label], portion["gramWeight"] / portion["amount"], fdc_id)
                continue
            _, sr_id, sr_description, reviewed = source
            if sr_descriptions.get(sr_id) != sr_description:
                raise ValueError(f"Unexpected SR Legacy description for {sr_id}")
            before = len(units)
            for row in sorted(sr_rows[sr_id], key=lambda row: int(row["seq_num"] or 0)):
                label = row["modifier"].strip()
                if label in OUNCE_OR_POUND:
                    continue
                if label not in reviewed:
                    raise ValueError(f"Unreviewed SR Legacy portion {label!r} for {sr_id}")
                add_unit(units, label, reviewed[label], float(row["gram_weight"]) / float(row["amount"]), sr_id)
            if len(units) == before:
                raise ValueError(f"SR Legacy {sr_id} contributes no portions to {name}")
            sources.append(citation(sr_description, "SR Legacy", sr_id, " (household portion weights)"))
        generated[filename] = {
            "name": name,
            "nutrients": nutrients(food),
            "unitOptions": units,
            "attributes": attributes,
            "annotations": ["foundation"],
            "sources": sources,
        }
    return generated


def primary_fdc_id(food):
    ids = re.findall(r"/food/(\d+)", food["sources"][0]) if food["sources"] else []
    return ids[0] if ids else None


def cleaned_existing(snapshot, foundation_archive, sr_archive, foods_dir):
    """Remove unreported placeholder zeros and correct mislabeled annotations."""
    foods = load_sources(snapshot, foundation_archive)
    generated_files = {spec[2] for spec in FOODS.values()}
    records = {path.name: json.loads(path.read_text(encoding="utf-8"))
               for path in sorted(foods_dir.glob("*.json")) if path.name not in generated_files}
    relabel = {name: primary_fdc_id(food) for name, food in records.items()
               if "foundation" in food.get("annotations", []) and " via SR Legacy" in food["sources"][0]}
    with zipfile.ZipFile(sr_archive) as archive:
        sr_descriptions = {row["fdc_id"]: row["description"] for row in table(archive, "food")
                           if row["fdc_id"] in set(relabel.values())}
    changed = {}
    for filename, food in records.items():
        if filename in relabel:
            fdc_id = relabel[filename]
            if f"{sr_descriptions.get(fdc_id)} via SR Legacy" not in food["sources"][0]:
                raise ValueError(f"{filename} does not cite SR Legacy {fdc_id} as described")
            food["annotations"] = ["srLegacy" if a == "foundation" else a for a in food["annotations"]]
            changed[filename] = food
        elif " via Foundation Foods" in food["sources"][0]:
            fdc_id = primary_fdc_id(food)
            if fdc_id not in foods:
                raise ValueError(f"{filename} Foundation record {fdc_id} missing from snapshot")
            values = reported(foods[fdc_id])
            kept = [n for n in food["nutrients"]
                    if n["name"] in REQUIRED or n["amountPer100g"] != 0.0
                    or any(number in values for number in NUTRIENTS[n["name"]])]
            if kept != food["nutrients"]:
                food["nutrients"] = kept
                changed[filename] = food
    return changed


def fetch_ids(foods_dir):
    from import_ingredient_coverage import FOUNDATION_ENERGY
    ids = {int(fdc_id) for fdc_id in FOODS} | {int(i) for i in FOUNDATION_ENERGY.values()}
    for path in foods_dir.glob("*.json"):
        food = json.loads(path.read_text(encoding="utf-8"))
        if food["sources"] and " via Foundation Foods" in food["sources"][0]:
            ids.add(int(primary_fdc_id(food)))
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_parser = commands.add_parser("fetch", help="Write the FDC API snapshot")
    fetch_parser.add_argument("snapshot", type=Path)
    fetch_parser.add_argument("--api-key", default="DEMO_KEY")
    generate_parser = commands.add_parser("generate", help="Write Foods/ records")
    generate_parser.add_argument("snapshot", type=Path)
    generate_parser.add_argument("foundation", type=Path,
                                 help=f"Official Foundation JSON ZIP: {FOUNDATION_JSON_URL}")
    generate_parser.add_argument("sr_legacy", type=Path, help=f"Official SR Legacy CSV ZIP: {SR_LEGACY_URL}")
    args = parser.parse_args()
    foods_dir = ROOT / "Foods"
    if args.command == "fetch":
        fetch(fetch_ids(foods_dir), args.snapshot, args.api_key)
    else:
        changed = cleaned_existing(args.snapshot, args.foundation, args.sr_legacy, foods_dir)
        changed.update(generate(args.snapshot, args.foundation, args.sr_legacy, foods_dir))
        write_foods(foods_dir, changed)

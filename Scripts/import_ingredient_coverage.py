#!/usr/bin/env python3
"""Reproduce the SR Legacy ingredient-coverage foods and Foundation energy corrections.

These foods have no complete Foundation Foods record; Foundation-backed coverage lives in
import_foundation_coverage.py. New foods come from the official SR Legacy CSV archive.
Foundation energy values use nutrient 2048 (Atwater specific factors), the energy value
already used by the repository's other Foundation records, read from the FDC API snapshot
written by `import_foundation_coverage.py fetch` (USDA's 2026-10-29 Foundation CSV archive
no longer ships its food or nutrient tables).
"""

import argparse
import csv
import io
import json
import re
import zipfile
from pathlib import Path

from import_meat_variants import NUTRIENTS, REQUIRED, UNITS


ROOT = Path(__file__).resolve().parent.parent
SR_LEGACY_URL = "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip"
ACCESS_DATE = "2026-12-21"

PLANT = ["vegetarian", "vegan", "glutenFree", "lactoseIntolerant", "nutFree", "soyFree",
         "eggFree", "halal", "kosher"]
LAND_MEAT = ["glutenFree", "lactoseIntolerant", "nutFree", "soyFree", "eggFree", "halal",
             "kosher", "protein"]
PORK = ["glutenFree", "lactoseIntolerant", "nutFree", "soyFree", "eggFree", "protein"]
FISH = LAND_MEAT
# Catfish and swordfish are not kosher; scallops are shellfish. Halal follows the
# repository's existing shrimp record.
NOT_KOSHER_SEAFOOD = ["glutenFree", "lactoseIntolerant", "nutFree", "soyFree", "eggFree",
                      "halal", "protein"]

# Every published portion is reviewed. A value of None deliberately excludes it:
# ounces and pounds are exact mass units supplied by consumers, and yields/patties
# cooked from raw weights are not portions of the raw edible food.
OUNCE_OR_POUND = {"oz", "lb", "oz crumbled", "serving (3 oz)", "oz, boneless"}

FOODS = {
    "168652": ("Beef, ground, 70% lean meat / 30% fat, raw", "70% lean ground beef",
               "SeventyPercentLeanGroundBeef.json", LAND_MEAT, {}),
    "174037": ("Beef, ground, 75% lean meat / 25% fat, raw", "75% lean ground beef",
               "SeventyFivePercentLeanGroundBeef.json", LAND_MEAT, {}),
    "171796": ("Beef, ground, 85% lean meat / 15% fat, raw (Includes foods for USDA's Food Distribution Program)",
               "85% lean ground beef", "EightyFivePercentLeanGroundBeef.json", LAND_MEAT, {}),
    "171790": ("Beef, ground, 95% lean meat / 5% fat, raw", "95% lean ground beef",
               "NinetyFivePercentLeanGroundBeef.json", LAND_MEAT, {}),
    "173111": ("Beef, ground, 97% lean meat / 3% fat, raw", "97% lean ground beef",
               "NinetySevenPercentLeanGroundBeef.json", LAND_MEAT, {}),
    "171206": ("Beef, chuck for stew, separable lean and fat, all grades, raw",
               "Beef stew meat", "BeefStewMeat.json", LAND_MEAT, {}),
    "168664": ('Beef, brisket, whole, separable lean and fat, trimmed to 1/8" fat, all grades, raw',
               "Beef brisket", "BeefBrisket.json", LAND_MEAT, {}),
    "175290": ("Veal, ground, raw", "Ground veal", "GroundVeal.json", LAND_MEAT, {}),
    "167839": ("Pork, fresh, loin, top loin (chops), boneless, separable lean and fat, raw",
               "Boneless pork chop", "BonelessPorkChop.json", PORK, {"chop": "chop"}),
    "173864": ("Ham, sliced, regular (approximately 11% fat)", "Sliced ham", "SlicedHam.json",
               PORK, {"slice": "slice", "grams 1 serving": None}),
    "171116": ("Chicken, ground, raw", "Ground chicken", "GroundChicken.json", LAND_MEAT, {}),
    "174493": ("Turkey, ground, 85% lean, 15% fat, raw", "85% lean ground turkey",
               "EightyFivePercentLeanGroundTurkey.json", LAND_MEAT,
               {"patty (cooked from 4 oz raw)": None}),
    "172410": ("Duck, domesticated, meat only, raw", "Duck meat", "DuckMeat.json", LAND_MEAT,
               {"unit (yield from 1 lb ready-to-cook duck)": None, "duck": None}),
    "173717": ("Fish, trout, rainbow, farmed, raw", "Rainbow trout", "RainbowTrout.json", FISH,
               {"fillet": "fillet"}),
    "167746": ("Lemons, raw, without peel", "Lemon", "Lemon.json", PLANT + ["fruits"],
               {"cup, sections": "cup, sections", 'fruit (2-1/8" dia)': 'fruit (2-1/8" dia)',
                'fruit (2-3/8" dia)': 'fruit (2-3/8" dia)',
                'wedge or slice (1/8 of one 2-1/8" dia lemon)': "wedge", "NLEA serving": None}),
    "167749": ("Lemon peel, raw", "Lemon peel", "LemonPeel.json", PLANT + ["fruits"],
               {"tbsp": "tbsp", "tsp": "tsp"}),
    "170685": ("Buckwheat groats, roasted, dry", "Buckwheat groats", "BuckwheatGroats.json",
               PLANT + ["grains"], {"cup": "cup"}),
    "170931": ("Spices, pepper, black", "Black pepper", "BlackPepper.json", PLANT,
               {"tsp, ground": "tsp", "tbsp, ground": "tbsp", "tsp, whole": None, "dash": "dash"}),
    "170932": ("Spices, pepper, red or cayenne", "Cayenne pepper", "CayennePepper.json", PLANT,
               {"tsp": "tsp", "tbsp": "tbsp"}),
    "169997": ("Coriander (cilantro) leaves, raw", "Cilantro", "Cilantro.json",
               PLANT + ["vegetables"], {"cup": "cup", "sprigs": "sprig"}),
    "174700": ('Beef, ribeye cap steak, boneless, separable lean only, trimmed to 0" fat, select, raw',
               "Ribeye cap steak, select, lean only", "RibeyeCapSteakSelectLeanOnly.json", LAND_MEAT,
               {"steak": "steak"}),
    "169298": ("Squash, winter, spaghetti, raw", "Spaghetti squash", "SpaghettiSquash.json",
               PLANT + ["vegetables"], {"cup, cubes": "cup, cubes"}),
    "170499": ("Shallots, raw", "Shallots", "Shallots.json", PLANT + ["vegetables"],
               {"tbsp chopped": "tbsp chopped"}),
    "169979": ("Cabbage, chinese (pe-tsai), raw", "Napa cabbage", "NapaCabbage.json",
               PLANT + ["vegetables"], {"cup, shredded": "cup, shredded"}),
}

FOUNDATION_ENERGY = {
    "GreenBellPepper.json": "2258588",
    "YellowBellPepper.json": "2258589",
    "RedBellPepper.json": "2258590",
    "OrangeBellPepper.json": "2258591",
    "RedGrapes.json": "2346412",
    "GreenGrapes.json": "2346413",
    "Tomato.json": "1999634",
}

# These source portions were mislabeled as one ounce. Consumers already use exact
# ounce mass, so the duplicate labels are removed rather than renamed.
MISLABELED_OUNCES = {
    "CannedTuna.json", "Cod.json", "CottageCheese.json", "DryRiceNoodles.json",
    "PanFriedBacon.json", "Pasta.json", "PolishPorkSausage.json", "PorkBacon.json",
    "PorterhouseSteak.json", "Shrimp.json", "TBoneSteak.json", "TopLoinSteak.json",
}


def table(archive, filename):
    matches = [name for name in archive.namelist() if name.endswith("/" + filename + ".csv")]
    if len(matches) != 1:
        raise ValueError(f"Expected one {filename}.csv in USDA archive, found {len(matches)}")
    with archive.open(matches[0]) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def portion_unit(fdc_id, row, reviewed):
    label = row["modifier"].strip()
    amount = float(row["amount"])
    if label in OUNCE_OR_POUND:
        return None
    if label not in reviewed:
        raise ValueError(f"Unreviewed portion {label!r} for {fdc_id}")
    name = reviewed[label]
    if name is None:
        return None
    return {"unitFullName": name, "unitAbbreviation": "",
            "portionInGrams": float(row["gram_weight"]) / amount}


def generate(sr_legacy_archive, foods_dir):
    with zipfile.ZipFile(sr_legacy_archive) as archive:
        descriptions = {row["fdc_id"]: row for row in table(archive, "food") if row["fdc_id"] in FOODS}
        nutrient_numbers = {row["id"]: row for row in table(archive, "nutrient")}
        values = {fdc_id: {} for fdc_id in FOODS}
        for row in table(archive, "food_nutrient"):
            fdc_id = row["fdc_id"]
            if fdc_id not in values:
                continue
            source = nutrient_numbers[row["nutrient_id"]]
            number = source["nutrient_nbr"]
            if number not in NUTRIENTS:
                continue
            name = NUTRIENTS[number]
            if name in values[fdc_id]:
                raise ValueError(f"Duplicate {name} nutrient for {fdc_id}")
            if source["unit_name"] not in UNITS:
                raise ValueError(f"Unknown nutrient unit {source['unit_name']} for {fdc_id}")
            values[fdc_id][name] = {"name": name, "unit": UNITS[source["unit_name"]],
                                    "amountPer100g": float(row["amount"])}
        portions = {fdc_id: [] for fdc_id in FOODS}
        for row in table(archive, "food_portion"):
            if row["fdc_id"] in portions:
                portions[row["fdc_id"]].append(row)

    existing = {json.loads(path.read_text(encoding="utf-8"))["name"].casefold()
                for path in foods_dir.glob("*.json")
                if path.name not in {spec[2] for spec in FOODS.values()}}
    generated = {}
    for fdc_id, (description, name, filename, attributes, reviewed) in FOODS.items():
        record = descriptions.get(fdc_id)
        if record is None or record["description"] != description or record["data_type"] != "sr_legacy_food":
            raise ValueError(f"Unexpected USDA identity/description/type for {fdc_id}: {record}")
        if not REQUIRED <= values[fdc_id].keys():
            raise ValueError(f"Incomplete required nutrients for {fdc_id}")
        if name.casefold() in existing:
            raise ValueError(f"Food name already exists: {name}")
        units = [{"unitFullName": "gram", "unitAbbreviation": "g", "portionInGrams": 1.0}]
        for row in sorted(portions[fdc_id], key=lambda row: int(row["seq_num"] or 0)):
            unit = portion_unit(fdc_id, row, reviewed)
            if unit and unit["unitFullName"] not in {u["unitFullName"] for u in units}:
                units.append(unit)
        generated[filename] = {
            "name": name,
            "nutrients": [values[fdc_id][key] for key in NUTRIENTS.values() if key in values[fdc_id]],
            "unitOptions": units,
            "attributes": attributes,
            "annotations": ["srLegacy"],
            "sources": [
                "U.S. Department of Agriculture, Agricultural Research Service. "
                f"({ACCESS_DATE}). {description} via SR Legacy. USDA FoodData Central. "
                f"https://api.nal.usda.gov/fdc/v1/food/{fdc_id}"
            ],
        }
    return generated


def foundation_energy(snapshot):
    """Atwater-specific energy (nutrient number 958, id 2048) from an FDC API snapshot."""
    wanted = {int(fdc_id) for fdc_id in FOUNDATION_ENERGY.values()}
    foods = json.loads(Path(snapshot).read_text(encoding="utf-8"))
    energy = {}
    for food in foods:
        if food["fdcId"] in wanted:
            for item in food["foodNutrients"]:
                if item["nutrient"]["number"] == "958" and item.get("amount") is not None:
                    energy[str(food["fdcId"])] = float(item["amount"])
    missing = {str(fdc_id) for fdc_id in wanted} - energy.keys()
    if missing:
        raise ValueError(f"Snapshot lacks Atwater-specific energy for {sorted(missing)}")
    return energy


def corrected_existing(foods_dir, energy):
    corrected = {}
    for filename, fdc_id in FOUNDATION_ENERGY.items():
        food = json.loads((foods_dir / filename).read_text(encoding="utf-8"))
        if fdc_id not in re.findall(r"/food/(\d+)", food["sources"][0]):
            raise ValueError(f"{filename} primary source is not FDC {fdc_id}")
        calories = next(n for n in food["nutrients"] if n["name"] == "calories")
        if calories["amountPer100g"] not in (0.0, energy[fdc_id]):
            raise ValueError(f"{filename} already has a different nonzero energy value")
        calories["amountPer100g"] = energy[fdc_id]
        corrected[filename] = food
    for filename in MISLABELED_OUNCES:
        food = corrected.get(filename) or json.loads((foods_dir / filename).read_text(encoding="utf-8"))
        food["unitOptions"] = [unit for unit in food["unitOptions"]
                               if not (unit["unitFullName"] == "oz"
                                       and abs(unit["portionInGrams"] - 28.349523125) > 0.5)]
        corrected[filename] = food
    return corrected


def write_foods(foods_dir, changed):
    for filename, food in sorted(changed.items()):
        path = foods_dir / filename
        # Preserve the historical files' lack of a trailing newline.
        original = path.read_bytes() if path.exists() else b"\n"
        newline = "\n" if original.endswith(b"\n") else ""
        escaped = b"\\u00b5" in original
        path.write_text(json.dumps(food, ensure_ascii=escaped, indent=4) + newline, encoding="utf-8")
        print(f"Foods/{filename}: {food['name']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sr_legacy", type=Path, help=f"Official SR Legacy CSV ZIP: {SR_LEGACY_URL}")
    parser.add_argument("snapshot", type=Path,
                        help="FDC API snapshot written by `import_foundation_coverage.py fetch`")
    args = parser.parse_args()
    foods_dir = ROOT / "Foods"
    changed = generate(args.sr_legacy, foods_dir)
    changed.update(corrected_existing(foods_dir, foundation_energy(args.snapshot)))
    write_foods(foods_dir, changed)

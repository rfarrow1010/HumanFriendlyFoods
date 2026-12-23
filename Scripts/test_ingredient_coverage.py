"""Scoped regression gates for SR Legacy ingredient coverage and Foundation energy corrections."""

import json
import re
import sys
import unittest
from pathlib import Path

from import_ingredient_coverage import (
    FOODS, FOUNDATION_ENERGY, MISLABELED_OUNCES, corrected_existing, foundation_energy, generate,
)


FOODS_DIR = Path(__file__).resolve().parent.parent / "Foods"
EXPECTED_MACROS = {
    "168652": (332, 14.35, 30.0),
    "174037": (293, 15.76, 25.0),
    "171796": (215, 18.59, 15.0),
    "171790": (137, 21.41, 5.0),
    "173111": (121, 21.98, 3.0),
    "174493": (180, 16.9, 12.54),
    "167746": (29, 1.1, 0.3),
    "170931": (251, 10.39, 3.26),
}
FOUNDATION_KCAL = {
    "GreenBellPepper.json": 19.692148,
    "YellowBellPepper.json": 26.58104025,
    "RedBellPepper.json": 26.98843175,
    "OrangeBellPepper.json": 27.38430325,
    "RedGrapes.json": 77.151876,
    "GreenGrapes.json": 71.939325,
    "Tomato.json": 18.95436075,
}


def nutrient(food, name):
    return next(n["amountPer100g"] for n in food["nutrients"] if n["name"] == name)


class IngredientCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.foods = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in FOODS_DIR.glob("*.json")}

    def test_new_foods_have_unique_names_sources_and_macros(self):
        names = [food["name"].casefold() for food in self.foods.values()]
        self.assertEqual(len(names), len(set(names)))
        ids = {}
        for filename, food in self.foods.items():
            for citation in food["sources"]:
                for fdc_id in re.findall(r"/food/(\d+)\b", citation):
                    ids.setdefault(fdc_id, set()).add(filename)
        for fdc_id, (description, name, filename, attributes, _) in FOODS.items():
            with self.subTest(name=name):
                food = self.foods[filename]
                self.assertEqual(food["name"], name)
                self.assertEqual(ids[fdc_id], {filename})
                self.assertEqual(food["annotations"], ["srLegacy"])
                self.assertIn(description + " via SR Legacy", food["sources"][0])
                self.assertEqual(food["attributes"], attributes)
                self.assertEqual(food["unitOptions"][0]["unitFullName"], "gram")
                self.assertTrue(all(unit["portionInGrams"] > 0 for unit in food["unitOptions"]))
                self.assertGreater(nutrient(food, "calories"), 0)
                if fdc_id in EXPECTED_MACROS:
                    self.assertEqual(
                        tuple(nutrient(food, n) for n in ("calories", "protein", "fat")),
                        EXPECTED_MACROS[fdc_id],
                    )

    def test_ground_beef_fat_levels_remain_separate_and_ordered(self):
        names = ["70% lean ground beef", "75% lean ground beef", "80% lean ground beef",
                 "85% lean ground beef", "Ninety percent ground beef", "93% lean ground beef",
                 "95% lean ground beef", "97% lean ground beef"]
        by_name = {food["name"]: food for food in self.foods.values()}
        fats = [nutrient(by_name[name], "fat") for name in names]
        self.assertEqual(fats, sorted(fats, reverse=True))
        self.assertEqual(len(set(fats)), len(fats))

    def test_foundation_energy_uses_atwater_specific_values(self):
        for filename, kcal in FOUNDATION_KCAL.items():
            with self.subTest(filename=filename):
                self.assertEqual(nutrient(self.foods[filename], "calories"), kcal)
                self.assertIn(f"/food/{FOUNDATION_ENERGY[filename]}", self.foods[filename]["sources"][0])

    def test_ounce_labels_are_exact_mass_or_absent(self):
        for filename in MISLABELED_OUNCES:
            for unit in self.foods[filename]["unitOptions"]:
                if unit["unitFullName"] == "oz":
                    self.assertAlmostEqual(unit["portionInGrams"], 28.349523125, places=1)

    def test_import_matches_archives_when_supplied(self):
        if not hasattr(self, "archives"):
            self.skipTest("USDA SR Legacy archive and FDC API snapshot not supplied")
        sr_legacy, snapshot = self.archives
        for filename, food in generate(sr_legacy, FOODS_DIR).items():
            self.assertEqual(food, self.foods[filename])
        for filename, food in corrected_existing(FOODS_DIR, foundation_energy(snapshot)).items():
            self.assertEqual(food, self.foods[filename])


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1].endswith(".zip") and sys.argv[2].endswith(".json"):
        IngredientCoverageTests.archives = (Path(sys.argv.pop(1)), Path(sys.argv.pop(1)))
    unittest.main()

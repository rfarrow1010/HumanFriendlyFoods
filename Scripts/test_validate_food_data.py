"""Regression tests for the food database validator's blocking rules."""

import json
import tempfile
import unittest
from pathlib import Path

from validate_food_data import blocking_count, validate_all_foods


def food(name, calories, protein, fat, carbohydrates, units=None):
    return {
        "name": name,
        "nutrients": [
            {"name": "calories", "unit": "kcal", "amountPer100g": calories},
            {"name": "protein", "unit": "g", "amountPer100g": protein},
            {"name": "fat", "unit": "g", "amountPer100g": fat},
            {"name": "carbohydrates", "unit": "g", "amountPer100g": carbohydrates},
        ],
        "unitOptions": units or [{"unitFullName": "gram", "unitAbbreviation": "g", "portionInGrams": 1.0}],
    }


class ValidatorTests(unittest.TestCase):
    def validate(self, **foods):
        with tempfile.TemporaryDirectory() as directory:
            for filename, data in foods.items():
                (Path(directory) / f"{filename}.json").write_text(json.dumps(data), encoding="utf-8")
            return validate_all_foods(Path(directory))

    def test_legitimate_zero_macros_only_warn(self):
        results = self.validate(Meat=food("Meat", 143, 26, 3.5, 0), Oil=food("Oil", 884, 0, 100, 0))
        self.assertEqual(blocking_count(results), 0)
        self.assertEqual(len(results["zero_macros"]), 2)

    def test_blocking_rules(self):
        results = self.validate(
            ZeroEnergy=food("Zero energy", 0, 1, 0.2, 5),
            LowEnergy=food("Low energy", 5, 1, 0.2, 5),
            Negative=food("Negative", 190, 17, 13, -0.17),
            BadUnit=food("Bad unit", 100, 5, 5, 10, [{"unitFullName": "cup", "unitAbbreviation": "",
                                                       "portionInGrams": 0}]),
        )
        self.assertEqual([i["file"] for i in results["missing_required_macros"]], ["ZeroEnergy.json"])
        self.assertEqual([i["file"] for i in results["energy_inconsistency"]], ["LowEnergy.json"])
        self.assertEqual([i["file"] for i in results["negative_values"]], ["Negative.json"])
        self.assertEqual([i["file"] for i in results["invalid_units"]], ["BadUnit.json"])
        self.assertEqual(blocking_count(results), 4)

    def test_alcohol_and_acid_energy_above_macros_is_allowed(self):
        results = self.validate(Vinegar=food("Vinegar", 18, 0, 0, 0.04), Sake=food("Sake", 134, 0.5, 0, 5))
        self.assertEqual(blocking_count(results), 0)


if __name__ == "__main__":
    unittest.main()

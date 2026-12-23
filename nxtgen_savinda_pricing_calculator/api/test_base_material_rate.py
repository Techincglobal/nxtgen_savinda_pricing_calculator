import json
import unittest
from unittest.mock import Mock, patch

import frappe

from nxtgen_savinda_pricing_calculator.api import offset_calculator
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.calculation_breakdown import (
    calculation_breakdown as breakdown,
)


class TestBaseMaterialRate(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.get_value.return_value = 12.34567
        for target in (
            patch.object(frappe.local, "flags", frappe._dict(in_test=True), create=True),
            patch.object(frappe, "db", self.db, create=True),
            patch.object(frappe, "_", lambda text: text),
            patch.object(frappe, "throw", side_effect=frappe.ValidationError),
        ):
            target.start()
            self.addCleanup(target.stop)

    def test_selling_rate_then_valuation_fallback(self):
        self.assertEqual(breakdown.get_item_rate("BOARD", "Standard Selling"),
                         {"rate": 12.34567, "source": "price_list"})
        self.db.get_value.assert_called_once_with(
            "Item Price", {"item_code": "BOARD", "price_list": "Standard Selling", "selling": 1},
            "price_list_rate", order_by="valid_from desc",
        )
        self.db.get_value.side_effect = [None, 7.5, 0]
        self.assertEqual(breakdown.get_item_rate("BOARD", "Other"),
                         {"rate": 7.5, "source": "valuation_rate"})
        self.assertEqual(breakdown.get_item_rate("BOARD"), {"rate": 0, "source": "zero"})

    def test_save_ignores_client_minimum_and_checks_latest_rate(self):
        with patch.object(frappe, "new_doc") as new_doc:
            for kind in ("Flexo", "Offset"):
                for rate in (0, 12.34566, "NaN", "Infinity"):
                    with self.subTest(kind=kind, rate=rate), self.assertRaises(frappe.ValidationError):
                        offset_calculator.save_costing({"form": {
                            "pricing_type": kind, "base_material": "MAT", "material_rate": rate,
                            "system_rate": 0,
                        }})
            new_doc.assert_not_called()
            self.db.commit.assert_not_called()

    def test_equal_and_higher_rates_are_preserved(self):
        for rate in (12.34567, 14):
            doc = Mock()
            form = {"base_material": "BOARD", "material_rate": rate}
            row = {"is_auto": True, "spec_name": "Base Material", "selected_item": "BOARD", "rate": rate}
            with patch.object(frappe, "new_doc", return_value=doc):
                offset_calculator.save_costing({"form": form, "calc_result": {"cost_rows": [row]}})
            doc.insert.assert_called_once()
            self.assertEqual(doc.material_rate, rate)
            self.assertEqual(json.loads(doc.ui_state)["form"]["material_rate"], rate)

    def test_stale_preview_row_is_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            offset_calculator.save_costing({
                "form": {"base_material": "BOARD", "material_rate": 15},
                "calc_result": {"cost_rows": [{
                    "spec_name": "Base Material", "is_auto": True, "selected_item": "BOARD", "rate": 10,
                }]},
            })

    def test_direct_edits_checked_but_initial_draft_and_unchanged_history_allowed(self):
        doc = frappe._dict(base_material="BOARD", material_rate=0, cost_facts=[], docstatus=0,
                           is_new=lambda: True, has_value_changed=lambda field: field == "material_rate")
        validate = breakdown.CalculationBreakdown._validate_material_rate_change
        validate(doc)
        doc.is_new = lambda: False
        with self.assertRaises(frappe.ValidationError):
            validate(doc)
        doc.has_value_changed = lambda field: False
        validate(doc)
        self.db.get_value.assert_called_once()

    def test_custom_and_unselected_materials_do_not_use_an_item_minimum(self):
        breakdown.validate_material_rate({"material_type": "Custom", "base_material": "OLD", "material_rate": 1})
        breakdown.validate_material_rate({"base_material": ""})
        self.db.get_value.assert_not_called()

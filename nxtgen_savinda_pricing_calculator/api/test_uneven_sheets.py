"""Two cut sizes opt into full-sheet-first quantities; single sizes stay unchanged."""
import unittest
from unittest.mock import patch

import frappe
from nxtgen_savinda_pricing_calculator.api import offset_calculator as api


class TestUnevenSheets(unittest.TestCase):
    def setUp(self):
        self.form = dict(pricing_type="Offset", item_qty=20000, no_of_ups=21,
            no_of_cuts=2, cut_sheet_l=31, cut_sheet_w=20,
            cut_sheet_l_2=31, cut_sheet_w_2=20)
        config = patch.object(api, "_get_config", return_value={
            "offset_wastage_pct": .05, "offset_wastage_min": 500})
        config.start()
        self.addCleanup(config.stop)

    def test_full_sheet_first_example(self):
        result = api._calc_sheet(self.form)
        self.assertEqual(result["full_sheet_qty"], 1203)
        self.assertEqual(result["cut_sheet_qty"], 1906)
        self.assertEqual(result["req_cut_sheets"], 2406)
        self.assertEqual(result["wastage"], 500)

    def test_one_size_preserves_existing_result(self):
        self.form.update(cut_sheet_l_2=0, cut_sheet_w_2=0)
        result = api._calc_sheet(self.form)
        self.assertEqual(result["full_sheet_qty"], 1250)
        self.assertEqual(result["req_cut_sheets"], 2500)
        self.assertEqual(result["cut_sheet_ups"], 10)

    def test_rounding_keeps_whole_full_sheets_and_no_lost_allowance(self):
        self.form["no_of_cuts"] = 3
        result = api._calc_sheet(self.form)
        self.assertEqual(result["full_sheet_qty"], 1120)
        self.assertEqual(result["req_cut_sheets"], 3360)
        self.assertEqual(result["wastage"], 501)
        self.assertEqual(result["req_cut_sheets"], result["cut_sheet_qty"] + result["wastage"])

    def test_splits_each_receive_their_own_allowance(self):
        result = api._calc_sheet(self.form, [10000, 10000])
        self.assertEqual(result["full_sheet_qty"], 1454)

    def test_partial_size_and_invalid_cuts_rejected(self):
        with patch.object(frappe, "throw", side_effect=frappe.ValidationError), patch.object(frappe, "_", side_effect=lambda s: s):
            for changes in ({"cut_sheet_w_2": 0}, {"no_of_cuts": 1}, {"no_of_ups": 0}, {"cut_sheet_w_2": -2}):
                with self.subTest(changes=changes), self.assertRaises(frappe.ValidationError):
                    api._calc_sheet(dict(self.form, **changes))

    def test_flexo_does_not_opt_in(self):
        self.assertFalse(api._full_sheet_first(dict(self.form, pricing_type="Flexo")))

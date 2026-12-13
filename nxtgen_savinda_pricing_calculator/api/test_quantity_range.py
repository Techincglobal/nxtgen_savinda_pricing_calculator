import unittest
from unittest.mock import patch
import frappe
from nxtgen_savinda_pricing_calculator.api import quantity_range as api

class TestQuantityRange(unittest.TestCase):
    def setUp(self):
        self.row = frappe._dict(custom_quantity_type='Range',custom_min_qty=10000,custom_max_qty=15000)

    def test_exact_quantities_inside_range(self):
        for qty in (10000,12500,13000,15000):
            api.validate_range(self.row,qty)

    def test_invalid_ranges_and_costing_quantities(self):
        with patch.object(frappe,'throw',side_effect=ValueError),patch.object(api,'_',side_effect=lambda s:s):
            for qty in (0,9999,15001,float('nan')):
                with self.assertRaises(ValueError):api.validate_range(self.row,qty)
            self.row.custom_max_qty=9000
            with self.assertRaises(ValueError):api.validate_range(self.row)

    def test_exact_mode_unchanged(self):
        api.validate_range(frappe._dict(custom_quantity_type='Exact'),13000)

    def test_snapshot_does_not_replace_reviewed_range(self):
        target=frappe._dict(custom_quantity_type='Exact')
        api.snapshot(target,self.row)
        self.assertEqual(target.custom_quantity_type,'Exact')

    def test_quote_preserves_numeric_quantity_and_snapshots_range(self):
        class Doc(frappe._dict):
            def set(self, key, value): self[key] = value
        source = Doc(item='CI',qty=13000,**self.row)
        cs = Doc(name='CS',pricing_list=[source])
        line = Doc(cost_item='CI',qty=13000,idx=1)
        quote = Doc(cost_sheet='CS')
        quote['items'] = [line]
        with patch.object(frappe,'get_doc',return_value=cs), patch.object(api,'_',side_effect=lambda s:s):
            api.quotation_validate(quote)
        self.assertEqual(line.qty,13000)
        self.assertEqual(line.custom_min_qty,10000)
        self.assertEqual(line.custom_max_qty,15000)
        self.assertEqual(quote.custom_range_price_basis,'Indicative')

    def test_range_print_shows_requested_range_and_costing_basis(self):
        import jinja2
        from pathlib import Path
        path=Path(__file__).parents[1]/'templates/prints/combined_item_quotation.html'
        line=next(l for l in path.read_text().splitlines() if "row.custom_quantity_type == 'Range'" in l)
        rendered=jinja2.Environment().from_string(line).render(row=dict(self.row,qty=13000))
        self.assertIn('10,000–15,000',rendered)
        self.assertIn('13,000',rendered)
        self.assertIn('Indicative',rendered)

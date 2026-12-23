import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe
from jinja2 import Environment

from nxtgen_savinda_pricing_calculator import install
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.utils.jinja import get_gang_quotation_print_rows
from nxtgen_savinda_pricing_calculator.api import gang_printing as gang
from nxtgen_savinda_pricing_calculator.api import manufacturing, pricing_rule, quantity_range
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.savinda_quotation.savinda_quotation import SavindaQuotation


class Quote(SimpleNamespace):
	def get(self, field):
		return getattr(self, field, None)


def tier(key, total):
	rows = []
	for name, qty, cost, rate in (
		("Together", total, 4.1221, 4.76),
		("Front", total // 2, 6.0085, 7.14),
		("Back", total // 2, 3.1764, 2.36),
	):
		base = name == "Together"
		rows.append(frappe._dict(
			name=key + name, idx=len(rows) + 1, item_name=name, qty=qty, cost_item="CI-" + name,
			calculation_breakdown="CB-" + name, finish_good=None if base else "FG-" + name,
			item_purpose=gang.BASE_ITEM if base else gang.COSTING_ITEM, unit_cost=cost,
			base_selling_price=rate, selling_price=rate, gang_id="Run-" + key if base else "",
			gang_key=key if base else "", linked_base_item="" if base else key,
		))
	return rows


class TestGangQuotation(unittest.TestCase):
	def setUp(self):
		self.quote = Quote(name="SQ", items=tier("A", 60000), cost_sheet="CS", docstatus=0,
			is_gang_printing=1, currency="LKR", conversion_rate=1, meta=Mock(), check_permission=Mock())
		stack = ExitStack()
		self.addCleanup(stack.close)
		self.db = stack.enter_context(patch.object(frappe, "db", Mock()))
		self.db.get_value.return_value = "Flexo"
		stack.enter_context(patch.object(frappe, "get_system_settings", return_value="Banker's Rounding"))
		stack.enter_context(patch.object(frappe, "throw", side_effect=frappe.ValidationError))
		for module in (gang, manufacturing, quantity_range):
			stack.enter_context(patch.object(module, "_", side_effect=lambda text: text))

	def validate(self):
		links = [frappe._dict(parent="CI-Together", calculation_breakdown="CB-Together")]
		with patch.object(frappe, "get_all", side_effect=[links, ["CB-Together"], ["CI-Together"]]), patch.object(
			frappe, "msgprint"
		) as warn:
			gang.validate_quotation(self.quote)
			return warn

	def test_base_controls_margin_and_value_difference_warns(self):
		self.assertIn("600.00", self.validate().call_args.args[0])
		SavindaQuotation._apply_lowest_profit_margin(self.quote)
		self.assertAlmostEqual(self.quote.profit_margin, 13.401260504)
		self.quote.is_gang_printing = 0
		SavindaQuotation._apply_lowest_profit_margin(self.quote)
		self.assertAlmostEqual(self.quote.profit_margin, -34.593220339)

	def test_tiers_survive_reorder_and_shared_cb(self):
		second = tier("B", 100000)
		second[0].unit_cost = 4.5
		self.quote.items += second
		self.quote.items.reverse()
		self.validate()
		self.assertEqual(second[1].base_qty, 100000)
		self.assertEqual(second[2].gang_id, "Run-B")
		self.assertEqual(self.quote.items[-2].base_qty, 60000)
		sources = gang.quotation_sources(self.quote)
		self.assertEqual(sources[0]["quantities"], {"FG-Front": 50000, "FG-Back": 50000})
		self.assertEqual(sources[1]["qty"], 60000)
		self.db.get_value.return_value = "Offset"
		SavindaQuotation._apply_lowest_profit_margin(self.quote)
		self.assertAlmostEqual(self.quote.profit_margin, 100 * (4.76 - 4.5) / 4.5)

	def test_invalid_groups_and_wrong_calculations(self):
		for index, field, value in ((0, "finish_good", "FG"), (1, "qty", 1), (1, "linked_base_item", "other"),
			(0, "calculation_breakdown", "UNRELATED"), (0, "custom_costing_bundle", "CS"),
			(1, "item_purpose", ""), (2, "qty", 0), (0, "gang_id", "")):
			self.quote.items = tier("A", 60000)
			self.quote.items[index][field] = value
			with self.subTest(field=field), self.assertRaises(frappe.ValidationError):
				self.validate()
		for rows in ([], tier("A", 60000)[:2], tier("A", 60000) * 2):
			self.quote.items = rows
			with self.assertRaises(frappe.ValidationError):
				self.validate()

	def test_only_commercial_items_for_price_rules_and_fg_creation(self):
		rows = pricing_rule._quotation_pricing_rows(self.quote, None, {"quotation_no": "SQ"})
		self.assertEqual([r.item_name for r in rows], ["Front", "Back"])
		with patch.object(frappe, "get_doc", return_value=self.quote), self.assertRaises(frappe.ValidationError):
			manufacturing._check_quotation_fg_source(
				{"quotation_no": "SQ", "pricing_quotation_item": "ATogether"}, "CI-Together")

	def test_so_uses_selected_tier_and_rejects_internal_row(self):
		self.quote.items += tier("B", 100000)
		self.validate()
		with patch.object(frappe, "get_doc", return_value=self.quote), patch.object(
			frappe, "get_all", return_value=[("FG-Front", "Front"), ("FG-Back", "Back")]
		), patch.object(manufacturing, "_ci_packing", return_value={}):
			rows = manufacturing.get_quotation_fg_items.__wrapped__("SQ", "B")
			self.assertEqual([r["qty"] for r in rows], [50000, 50000])
			order = Quote(custom_savinda_quotation="SQ", items=[frappe._dict(item_code=r["item_code"],
				custom_savinda_quotation_item=r["quotation_item"], qty=r["qty"], idx=i) for i, r in enumerate(rows, 1)])
			quantity_range.sales_order_validate(order)
			self.assertEqual(gang.quotation_sources(self.quote, order)[0]["key"], "B")
			order.items[0].custom_savinda_quotation_item = "BTogether"
			with self.assertRaises(frappe.ValidationError):
				quantity_range.sales_order_validate(order)

	def test_print_filters_before_grouping_and_keeps_normal_format(self):
		path = Path(__file__).parents[1] / "nxtgen_savinda_pricing_calculator/print_format/savinda_quotation/savinda_quotation.json"
		html = json.loads(path.read_text())["html"]
		# Use the actual template's data selection without requiring letterhead and employee lookups.
		select = html.split("%}", 1)[0] + "%}"
		self.assertEqual(html.count("in quote_rows %}"), 4)
		template = Environment().from_string(select + "{% for row in quote_rows %}{{ row.item_name }} {% endfor %}")
		template.globals["get_gang_quotation_print_rows"] = get_gang_quotation_print_rows
		self.assertEqual(template.render(doc=self.quote), "Front Back ")
		self.quote.is_gang_printing = 0
		self.assertEqual(template.render(doc=self.quote), "Together Front Back ")

	def test_amendment_resolves_duplicate_labels_by_cost_item_across_tiers(self):
		previous = Quote(items=tier("previous", 60000), has_permission=Mock(return_value=True))
		self.quote.amended_from = "SQ-OLD"
		self.quote.items += tier("B", 100000)
		for row in self.quote.items:
			row.item_name = "Front"
			row.finish_good = None
		self.quote.items[-1].selling_price = 1.99
		with patch.object(frappe, "get_doc", return_value=previous) as lookup:
			rows = get_gang_quotation_print_rows(self.quote)
		lookup.assert_called_once_with("Savinda Quotation", "SQ-OLD")
		self.assertEqual([(r.item_name, r.qty, r.selling_price) for r in rows], [
			("Front", 30000, 7.14), ("Back", 30000, 2.36),
			("Front", 50000, 7.14), ("Back", 50000, 1.99)])
		self.assertEqual(self.quote.items[-1].item_name, "Front")

	def test_gang_print_groups_same_product_without_exposing_internal_codes(self):
		self.quote.items += tier("B", 100000)
		for row in self.quote.items:
			row.item_name = "Label"
		rows = get_gang_quotation_print_rows(self.quote)
		self.assertEqual([r.item_name for r in rows], ["Label", "Label (2)", "Label", "Label (2)"])

	def test_distinct_names_keep_quantity_breaks_even_with_different_cost_items(self):
		self.quote.items += tier("B", 100000)
		for row in self.quote.items:
			row.finish_good = None
			row.cost_item = row.name
		rows = get_gang_quotation_print_rows(self.quote)
		self.assertEqual([r.item_name for r in rows], ["Front", "Back", "Front", "Back"])

	def test_local_layout_upgrade_scoped_and_idempotent(self):
		legacy = ("Employee header ns_i.names ns_v.vks " + "{% for row in doc.items %}{% endfor %}" * 4
			+ " {{ get_quotation_print_rate(doc, row) }}")
		updated = install._gang_quotation_html(legacy)
		self.assertIn("Employee header", updated)
		self.assertEqual(updated.count("in quote_rows %}"), 4)
		self.assertEqual(install._gang_quotation_html(updated), updated)
		self.assertEqual(install._gang_quotation_html("Another layout"), "Another layout")
		doc = frappe._dict(name="Quotation-Savinda", html=legacy)
		with patch.object(frappe, "get_all", return_value=[doc, frappe._dict(name="Other", html=legacy)]):
			install._upgrade_quotation_price_layouts()
		self.db.set_value.assert_called_once_with("Print Format", "Quotation-Savinda", "html", updated)

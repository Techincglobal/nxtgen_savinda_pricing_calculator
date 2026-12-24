import unittest
from unittest.mock import Mock, patch

import frappe

from nxtgen_savinda_pricing_calculator.api import automatic_pricing as auto, fg_approval, pricing_rule
from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.costing_configuration import (
	costing_configuration as config,
)


class TestAutomaticPricing(unittest.TestCase):
	def setUp(self):
		self.quote = frappe._dict(name="SQ", docstatus=1, status="Won", customer="Customer",
			currency="USD", conversion_rate=300, check_permission=Mock(), items=[])
		self.overrides = {"quotation_no": "SQ", "pricing_quotation_item": "A"}
		self.row = frappe._dict(name="A", item_name="Label", cost_item="CI", qty=10000,
			selling_price=0.125, idx=1)
		self.quote["items"].append(self.row)
		self.grace = self.enterContext(patch.object(pricing_rule, "automatic_pricing_grace", return_value=500))
		self.enterContext(patch.object(frappe, "get_doc", return_value=self.quote))
		self.enterContext(patch.object(frappe, "has_permission", return_value=True))
		self.enterContext(patch.object(frappe, "throw", side_effect=frappe.ValidationError))
		self.enterContext(patch.object(auto, "_", lambda s: s))
		self.enterContext(patch.object(pricing_rule, "_", lambda s: s))
		self.enterContext(patch.object(config, "_", lambda s: s))

	def prepare(self):
		return auto.prepare(self.overrides, "Finished Goods", "CI")

	def limits(self):
		return [(r["min_qty"], r["max_qty"]) for r in self.prepare().tiers]

	def test_grace_is_a_nonnegative_piece_count(self):
		for invalid in [-1, 0.5, "oops", "nan", "inf"]:
			with self.subTest(invalid=invalid), self.assertRaises(frappe.ValidationError):
				config.grace_quantity(invalid)
		self.assertEqual(config.grace_quantity("500"), 500)

	def test_disabled_is_distinct_from_zero_grace(self):
		self.grace.return_value = None
		self.assertIsNone(self.prepare())
		self.assertEqual(pricing_rule._quotation_tiers(self.quote, [self.row], None)[0]["max_qty"], 0)
		self.grace.return_value = 0
		self.assertEqual(self.limits(), [(10000, 10000)])
		self.grace.return_value = 500
		self.assertEqual(self.limits(), [(9500, 10500)])
		self.row.qty = 100
		self.assertEqual(self.limits(), [(1, 600)])

	def test_grace_only_at_outer_edges_with_unsorted_breaks(self):
		self.quote["items"] += [
			frappe._dict(self.row, name="B", qty=20000, selling_price=0.08),
			frappe._dict(self.row, name="C", qty=15000, selling_price=0.10),
			frappe._dict(self.row, name="D", item_name="Other product", qty=9000),
		]
		self.assertEqual(self.limits(), [(9500, 14999), (15000, 19999), (20000, 20500)])
		self.assertEqual([r["rate"] for r in self.prepare().tiers], [0.125, 0.10, 0.08])
		self.grace.return_value = 0
		self.assertEqual(self.limits(), [(10000, 14999), (15000, 19999), (20000, 20000)])

	def test_automatic_pricing_requires_a_verified_new_quotation_product(self):
		self.assertIsNone(auto.prepare({}, "Finished Goods", "CI"))
		for status, docstatus in (("Won", 0), ("Draft", 0), ("Cancelled", 2), ("Rejected", 1)):
			self.quote.update(status=status, docstatus=docstatus)
			self.assertIsNone(self.prepare())
		self.quote.update(status="Approved", docstatus=1)
		self.assertTrue(self.prepare())
		self.quote.check_permission.assert_any_call("write")
		with self.assertRaises(frappe.ValidationError):
			auto.prepare(self.overrides, "Finished Goods", "FOREIGN")
		with self.assertRaises(frappe.ValidationError):
			auto.prepare(dict(self.overrides, customer="Another"), "Finished Goods", "CI")
		with patch.object(auto, "get_ancestors_of", return_value=["Raw Material"]), self.assertRaises(frappe.ValidationError):
			auto.prepare(self.overrides, "Film", "CI")
		self.row.finish_good = "Already linked"
		with self.assertRaises(frappe.ValidationError):
			self.prepare()

	def test_expired_invalid_and_conflicting_rows_fail_before_creation(self):
		self.quote.valid_till = "2020-01-01"
		with patch.object(auto, "today", return_value="2026-12-24"), self.assertRaises(frappe.ValidationError):
			self.prepare()
		self.quote.valid_till = None
		for field, value in (("qty", 0), ("qty", 5.4), ("selling_price", 0), ("selling_price", float("nan"))):
			with self.subTest(field=field), patch.dict(self.row, {field: value}), self.assertRaises(frappe.ValidationError):
				self.prepare()
		self.quote["items"].append(frappe._dict(self.row, name="B", selling_price=123))
		with self.assertRaises(frappe.ValidationError):
			self.prepare()

	def test_gang_members_with_equal_names_have_separate_prices(self):
		self.quote.is_gang_printing = 1
		self.row.update(item_purpose="Costing Item", linked_base_item="B", qty=30000, selling_price=7.1446)
		self.quote["items"] += [
			frappe._dict(self.row, name="B", item_purpose="BOM Base Item", qty=60000),
			frappe._dict(self.row, name="C", cost_item="CI-BACK", selling_price=2.3593),
		]
		self.assertEqual([r["rate"] for r in self.prepare().tiers], [7.1446])
		back = auto.prepare(dict(self.overrides, pricing_quotation_item="C"), "Finished Goods", "CI-BACK")
		self.assertEqual([r["rate"] for r in back.tiers], [2.3593])
		with self.assertRaises(frappe.ValidationError):
			auto.prepare(dict(self.overrides, pricing_quotation_item="B"), "Finished Goods", "CI")

	def test_invalid_manual_ranges_when_enabled(self):
		for ranges in [[(1, 0)], [(15, 10)], [(1, 10), (10, 15)], [(1, 10), (12, 15)]]:
			with self.subTest(ranges=ranges), self.assertRaises(frappe.ValidationError):
				pricing_rule._validate_bounded_tiers([{"min_qty": a, "max_qty": b} for a, b in ranges])

	def test_only_assembled_bundle_is_priced(self):
		self.quote.cost_sheet = "CS"
		self.row.custom_costing_bundle = "CS"
		self.assertIsNone(auto.prepare(self.overrides, "Finished Goods", "CI-LID"))
		bundle = auto.prepare(self.overrides, "Finished Goods", None, "CS")
		self.assertEqual(bundle.bundle, "CS")
		self.assertEqual(bundle.tiers[0]["rate"], self.row.selling_price)
		with self.assertRaises(frappe.ValidationError):
			auto.prepare(self.overrides, "Finished Goods", None, "OTHER")

	def test_activation_uses_verified_customer_and_excludes_approval_overrides(self):
		item = Mock()
		item.name = "FG"
		item.get.return_value = None
		source = self.prepare()
		fields = dict(self.overrides, approved_by="someone-else", fg_item="wrong", artwork_no="ART")
		enabled = {"disabled": 0, "workflow_state": "Enabled"}
		with (
			patch.object(fg_approval, "bundle_component_source", return_value=None),
			patch.object(fg_approval, "_enabled_item_values", return_value=enabled),
			patch.object(auto, "create_rules", return_value="Automatic approval") as rules,
			patch("nxtgen_savinda_pricing_calculator.api.manufacturing._upsert_product_library",
				return_value="PL") as library,
			patch("frappe.workflow.doctype.workflow_action.workflow_action.clear_workflow_actions") as clear,
		):
			fg_approval.insert_pending_fg(item, "CI", None, fields, automatic=source)
		rules.assert_called_once_with(item, source)
		self.assertEqual(library.call_args.args[3], dict(self.overrides, customer="Customer", artwork_no="ART"))
		self.assertEqual(library.call_args.kwargs["automatic_approval"], "Automatic approval")
		item.db_set.assert_called_once_with(enabled)
		clear.assert_called_once_with("Item", "FG")
		self.assertEqual(item.custom_product_library, "PL")

	def test_rule_failure_does_not_approve_or_activate_item(self):
		item = Mock()
		item.get.return_value = None
		source = self.prepare()
		with (
			patch.object(fg_approval, "bundle_component_source", return_value=None),
			patch.object(fg_approval, "_enabled_item_values", return_value={"disabled": 0}),
			patch.object(auto, "create_rules", side_effect=frappe.ValidationError),
			patch("nxtgen_savinda_pricing_calculator.api.manufacturing._upsert_product_library") as library,
			self.assertRaises(frappe.ValidationError),
		):
			fg_approval.insert_pending_fg(item, "CI", None, self.overrides, automatic=source)
		self.assertEqual(item.disabled, 1)
		item.db_set.assert_not_called()
		library.assert_not_called()

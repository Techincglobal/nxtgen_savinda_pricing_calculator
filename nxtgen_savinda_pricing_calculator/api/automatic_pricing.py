"""Automatic approval is private to new selling FGs from verified quotations."""

import frappe
from frappe import _
from frappe.utils import getdate, today
from frappe.utils.nestedset import get_ancestors_of

from nxtgen_savinda_pricing_calculator.api import gang_printing, pricing_rule


def prepare(overrides, item_group, cost_item, bundle=None):
	"""Lock the source through creation, including all variants and their row links."""
	if not overrides.get("quotation_no"):
		return None
	grace = pricing_rule.automatic_pricing_grace()
	if grace is None:
		return None
	quote = frappe.get_doc("Savinda Quotation", overrides["quotation_no"], for_update=True)
	quote.check_permission("read")
	if quote.docstatus != 1 or quote.status not in ("Approved", "Won"):
		return None
	quote.check_permission("write")
	frappe.has_permission("Item", "create", throw=True)
	anchor = next((r for r in gang_printing.selling_rows(quote)
		if r.name == overrides.get("pricing_quotation_item")), None)
	if not anchor:
		frappe.throw(_("Select a selling row from this quotation before creating an FG."))

	if anchor.get("custom_costing_bundle"):
		if not bundle:
			# Component creation uses the existing non-selling activation path.
			return None
		if bundle != anchor.custom_costing_bundle or bundle != quote.cost_sheet:
			frappe.throw(_("The assembled FG must belong to the quoted bundle."))
	elif bundle or not cost_item or anchor.get("cost_item") != cost_item:
		frappe.throw(_("The Cost Item must match the selected quotation row."))
	rows = pricing_rule._quotation_pricing_rows(quote, None, overrides)
	if not bundle and any(r.get("custom_costing_bundle") for r in rows):
		frappe.throw(_("Select a distinct product name for the assembled bundle."))

	if any(r.get("finish_good") for r in rows):
		frappe.throw(_("This quotation product already has a finished good. Reload the quotation."))
	if item_group != "Finished Goods" and "Finished Goods" not in get_ancestors_of("Item Group", item_group):
		frappe.throw(_("Select a group under Finished Goods for automatic FG approval."))
	if not quote.customer or not quote.currency:
		frappe.throw(_("Set Customer and Currency on the quotation before automatic pricing."))
	if overrides.get("customer") and overrides["customer"] != quote.customer:
		frappe.throw(_("The Product Library customer must match the quotation customer."))
	if quote.valid_till and getdate(quote.valid_till) < getdate(today()):
		frappe.throw(_("The quotation has expired. Update its validity before creating the FG."))

	tiers = pricing_rule._quotation_tiers(quote, rows, grace, automatic=True)
	if not tiers:
		frappe.throw(_("No quoted quantities were found for this FG."))
	pricing_rule._validate_bounded_tiers(tiers)
	return frappe._dict(quote=quote, rows=rows, tiers=tiers, grace=grace, bundle=bundle)


def create_rules(item, source):
	"""Only called in the transaction that inserted this disabled FG."""
	quote = source.quote
	if frappe.db.exists("Pricing Rule", {"custom_source_fg": item.name}):
		frappe.throw(_("Pricing rules already exist for this FG. Review them before continuing."))
	result = pricing_rule._insert_rules(
		item.name, source.tiers, quote.customer, quote.currency, today(), quote.valid_till,
		item.get("custom_cost_item") or "", 10,
	)
	# Validate the persisted rules against the selling rows, including gang quantities.
	rules = frappe.get_all("Pricing Rule", filters={
		"name": ["in", result["created"]], "custom_source_fg": item.name,
		"customer": quote.customer, "currency": quote.currency, "disable": 0, "selling": 1,
	}, fields=["min_qty", "max_qty", "rate"], order_by="min_qty asc")
	if len(rules) != len(source.tiers) or any(
		r.min_qty != tier["min_qty"] or r.max_qty != tier["max_qty"] or r.rate != tier["rate"]
		for r, tier in zip(rules, source.tiers)
	):
		frappe.throw(_("Could not verify the saved pricing rules for the quoted quantities."))
	return _("Automatically approved from quotation {0} by {1}. Created {2} pricing rules with grace quantity {3}.").format(
		quote.name, frappe.session.user, len(rules), source.grace
	)


def link_product(source, item_code):
	"""Persist links before returning, even when creation is called directly by API."""
	if source.bundle:
		from nxtgen_savinda_pricing_calculator.api.quotation_bundle_fg import _store_links

		cs = frappe.get_doc("Cost Sheet", source.bundle, for_update=True)
		if cs.custom_bundle_fg:
			frappe.throw(_("The Cost Sheet already has an assembled bundle FG."))
		_store_links(source.quote, cs, None, item_code)
		return
	from nxtgen_savinda_pricing_calculator.api.manufacturing import link_quotation_fg_items

	link_quotation_fg_items(source.quote.name, [
		{"row": r.name, "item_code": item_code} for r in source.rows
	], source.quote.modified)

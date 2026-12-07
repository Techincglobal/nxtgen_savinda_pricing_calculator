"""Carry Inquiry tax classifications forward without replacing saved snapshots."""
import frappe


def fill_tax_status(doc):
	if doc.docstatus == 2 or (doc.docstatus == 1 and not doc.is_new() and not doc.flags.in_insert and doc._action != "submit"):
		return
	if doc.doctype == "Savinda Quotation" and doc.get("cost_sheet"):
		sheet = frappe.get_doc("Cost Sheet", doc.cost_sheet)
		sheet.check_permission("read")
		for field in ("tiep", "vat_status"):
			if not doc.get(field): doc.set(field, sheet.get(field) or "")
		inquiry = doc.get("inquiry") or sheet.get("inquiry")
	else:
		inquiry = doc.get("inquiry")
	if inquiry and (not doc.get("tiep") or not doc.get("vat_status")):
		source = frappe.get_doc("Opportunity", inquiry)
		source.check_permission("read")
		for target, field in (("tiep", "custom_tiep"), ("vat_status", "custom_vat_status")):
			if not doc.get(target): doc.set(target, source.get(field) or "")


def set_quotation_tax_terms(doc):
	"""Set source-based terms once on creation; preserve amended/negotiated terms."""
	fill_tax_status(doc)
	if doc.get("amended_from"):
		return
	if doc.get("inquiry"):
		source = frappe.get_doc("Opportunity", doc.inquiry)
		source.check_permission("read")
		if source.get("custom_vat_status"):
			doc.vat_status = source.custom_vat_status
	basis = (doc.get("tiep") or "").strip().upper()
	if basis:
		doc.duty_basis = "Duty Free Basis" if basis == "TIEP" else "Duty Paid Basis"

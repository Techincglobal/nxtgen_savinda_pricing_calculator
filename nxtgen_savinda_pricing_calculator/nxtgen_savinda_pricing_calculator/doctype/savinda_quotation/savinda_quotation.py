# Copyright (c) 2026, Techincglobal.com and contributors
import math

import frappe
from frappe.model.document import Document
from frappe.utils import flt, get_link_to_form, today
from nxtgen_savinda_pricing_calculator.api import gang_printing
from nxtgen_savinda_pricing_calculator.api.calculation_links import resolve_breakdown

# ── One live quotation per Cost Sheet ───────────────────────────
# A quotation in one of these statuses is finished, so the Cost Sheet may be quoted again.
CLOSED_QUOTATION_STATUSES = ("Lost", "Cancelled")


def find_live_quotation(cost_sheet, exclude=None):
	"""The open (draft) or submitted quotation already raised for this Cost Sheet, if any.

	Cancelled documents never count, nor do quotations marked Lost/Cancelled — those are
	closed, so the Cost Sheet is free to be quoted again. Returns the OLDEST match, which
	is the one the sales team has been working on.
	"""
	if not cost_sheet:
		return None
	for row in frappe.get_all(
		"Savinda Quotation",
		filters={"cost_sheet": cost_sheet, "docstatus": ["<", 2]},
		fields=["name", "status", "docstatus", "workflow_state"],
		order_by="creation asc",
	):
		if row.name == exclude or (row.status or "") in CLOSED_QUOTATION_STATUSES:
			continue
		row["state"] = row.workflow_state or row.status or (
			"Submitted" if row.docstatus == 1 else "Draft"
		)
		return row
	return None


@frappe.whitelist()
def get_live_quotation(cost_sheet):
	"""Pre-check for the Cost Sheet's Create Quotation button: returns the quotation that
	blocks a new one (or None), so the user can be offered the existing one instead."""
	return find_live_quotation(cost_sheet)


def _company_currency():
	return (
		frappe.db.get_single_value("Global Defaults", "default_currency")
		or frappe.db.get_default("currency")
		or "LKR"
	)


def _customer_currency(customer):
	"""The currency ERPNext would use for a sales transaction with this customer — so a Sales
	Order created from the quotation carries the correct currency: Customer default currency →
	the customer's default price-list currency → company currency."""
	if customer:
		cur = frappe.db.get_value("Customer", customer, "default_currency")
		if cur:
			return cur
		pl = frappe.db.get_value("Customer", customer, "default_price_list")
		if pl:
			plc = frappe.db.get_value("Price List", pl, "currency")
			if plc:
				return plc
	return _company_currency()


@frappe.whitelist()
def get_customer_currency(customer=None):
	"""Resolve the selling currency for a customer (used by the client to set the quotation
	currency when a customer is picked)."""
	return _customer_currency(customer)


@frappe.whitelist()
def get_quotation_cost_item(cost_item):
	"""Load the same permission-filtered Cost Item for base and quantity-break rows."""
	from frappe.client import get
	ci = get("cost Item", name=cost_item)
	ci["quotation_breakdown"] = resolve_breakdown(cost_item) if ci.get("calculations") else ""
	return ci


def _finishing_label(cost_item, preferred=None):
	"""'XX Colors + fin1 + fin2' for a cost item — from its Calculation Breakdown's colour
	count + finishings list. Matches the finishing string the quotation print builds."""
	from frappe.utils import cint
	cb = resolve_breakdown(cost_item, preferred)
	if not cb:
		return ""
	try:
		from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.utils.jinja import (
			get_cb_finishings,
		)
		fins = get_cb_finishings(cb) or []
	except Exception:
		fins = []
	colors = cint(frappe.db.get_value("Calculation Breakdown", cb, "no_of_colors")) \
		or cint(frappe.db.get_value("cost Item", cost_item, "colour"))
	c_str = ("%02d Colors" % colors) if colors else ""
	if fins:
		return c_str + (" + " if c_str else "") + " + ".join(fins)
	return c_str


class SavindaQuotation(Document):

	def before_insert(self):
		self._fetch_from_cost_sheet()
		self._fetch_from_inquiry()
		from nxtgen_savinda_pricing_calculator.api.tax_status import set_quotation_tax_terms
		set_quotation_tax_terms(self)
		if not self.currency or (self.cost_sheet and not self.get("amended_from")
			and self.currency == _company_currency()):
			# Frappe pre-fills Link Currency with the system currency, even when
			# Cost Sheet creation supplied no currency. Resolve the customer first.
			# Default to the customer's selling currency (matches a standard Quotation) so the
			# Sales Order created from this quote does not fail on a currency mismatch.
			self.currency = _customer_currency(self.customer)
		if not self.date:
			self.date = today()
		self._fetch_creation_exchange_rate()
		if self.cost_sheet and frappe.db.get_value("Cost Sheet", self.cost_sheet, "custom_quote_as_bundle"):
			from nxtgen_savinda_pricing_calculator.api.costing_bundle import quote_rows, combined_quote_defaults
			cs = frappe.get_doc("Cost Sheet", self.cost_sheet)
			cs.check_permission("read")
			if cs.docstatus != 1:
				frappe.throw("Submit the bundle Cost Sheet before creating its quotation.")
			self.set("items", quote_rows(cs, self.currency, self.conversion_rate))
			# Snapshot specs once; subsequent saves preserve customer-reviewed wording.
			for field, value in combined_quote_defaults(cs).items():
				if not self.get(field):
					self.set(field, value)

	def validate(self):
		from nxtgen_savinda_pricing_calculator.api.quantity_range import quotation_validate
		quotation_validate(self)
		from nxtgen_savinda_pricing_calculator.api.tax_status import fill_tax_status
		fill_tax_status(self)

		self._validate_print_price_basis()
		self._check_single_live_quotation()
		if self.cost_sheet and frappe.db.get_value("Cost Sheet", self.cost_sheet, "custom_quote_as_bundle"):
			self.custom_combined_quote = 1
			if not self.items or any(r.get("custom_costing_bundle") != self.cost_sheet or r.cost_item or r.calculation_breakdown for r in self.items):
				frappe.throw("A bundle quotation must contain only bundle price rows, not separate component rows.")
			parent_fg = frappe.db.get_value("Cost Sheet", self.cost_sheet, "custom_bundle_fg")
			for row in self.items:
				if row.finish_good and row.finish_good != parent_fg:
					frappe.throw("Bundle quotation FG links must point to the assembled bundle FG, not a component.")
				if parent_fg:
					row.finish_good = parent_fg
		if not self.date:
			self.date = today()
		self._validate_currency()
		# Keep customer_name in sync with the Customer link (replaces the old fetch_from,
		# which no longer runs now that the field is editable for lead-based inquiries).
		if self.customer:
			cn = frappe.db.get_value("Customer", self.customer, "customer_name")
			if cn:
				self.customer_name = cn
		self._apply_common_material()
		self._sync_item_currency()
		gang_printing.validate_quotation(self)
		self._apply_lowest_profit_margin()
		self._fill_item_finishing_and_remark()

	def _validate_print_price_basis(self):
		if self.get("quote_by_pieces"):
			qty = flt(self.get("price_basis_qty"))
			if not math.isfinite(qty) or qty < 1 or qty != int(qty):
				frappe.throw("Pieces per Price must be a positive whole number.")

	def before_update_after_submit(self):
		self._validate_print_price_basis()
		if gang_printing.is_gang_quote(self):
			gang_printing.quotation_groups(self)

	def _fill_item_finishing_and_remark(self):
		"""Copy the cost item's BOM remark and finishing ('XX Colors + finishings') onto each
		quotation item. Filled only when the field is empty, so manual edits are preserved."""
		for row in (self.items or []):
			if row.get("custom_costing_bundle"):
				if not (row.get("finishing") or "").strip():
					from nxtgen_savinda_pricing_calculator.api.costing_bundle import bundle_finishings
					row.finishing = " + ".join(bundle_finishings(frappe.get_doc("Cost Sheet", row.custom_costing_bundle)))
				continue
			ci = row.get("cost_item")
			if not ci or not frappe.db.exists("cost Item", ci):
				continue
			if not (row.get("bom_remark") or "").strip():
				row.bom_remark = frappe.db.get_value("cost Item", ci, "bom_remark") or ""
			if not (row.get("finishing") or "").strip():
				row.finishing = _finishing_label(ci, row.get("calculation_breakdown"))

	def _check_single_live_quotation(self):
		"""A Cost Sheet carries only ONE open or submitted quotation at a time, so the same
		job can't be quoted twice at different prices. Amendments are exempt — they replace
		the cancelled original rather than competing with it."""
		if self.amended_from or not self.cost_sheet:
			return
		# Guard the moment a Cost Sheet gains a quotation. Documents that already exist stay
		# editable — including the duplicates raised before this rule, which would otherwise
		# become un-saveable.
		if not (self.is_new() or self.has_value_changed("cost_sheet")):
			return
		existing = find_live_quotation(self.cost_sheet, exclude=self.name)
		if not existing:
			return
		link = get_link_to_form("Savinda Quotation", existing.name)
		frappe.throw(
			f"Cost Sheet <b>{self.cost_sheet}</b> already has a quotation: "
			f"{link} ({existing.state}).<br><br>"
			"Open that quotation and update it, or cancel it, before creating a new one.",
			title="Quotation Already Exists",
		)

	def _sync_item_currency(self):
		"""Keep each item's base (LKR) and transaction-currency rates consistent.

		base_selling_price (company base, LKR) is the anchor produced by costing; the shown
		selling_price is that base converted to the quotation currency:
		    selling_price = base_selling_price / conversion_rate
		If the base value is absent, derive it from the transaction rate. Preserve the
		base across rounded display values; manual edits update it at the selected rate."""
		crate = flt(self.conversion_rate) or 1
		for it in (self.items or []):
			it.currency = self.currency
			base = flt(it.base_selling_price) if it.get("base_selling_price") is not None else flt(it.selling_price) * crate
			# Preserve the LKR anchor when saving a rounded display price again.
			# A genuinely edited transaction rate must still update the anchor.
			if it.get("is_manually_set") and flt(it.selling_price, 4) != flt(base / crate, 4):
				base = flt(it.selling_price) * crate
			it.base_selling_price = base
			it.selling_price = base / crate
			# Presentation only. Sales Orders continue to use selling_price per piece.
			it.price_per_1000 = flt(it.selling_price * 1000, 4)

	def _apply_lowest_profit_margin(self):
		"""Lowest percentage: Offset cost markup, Flexo selling margin, in base currency."""
		if not self.meta.has_field("profit_margin"):
			return
		is_flexo = bool(self.cost_sheet and frappe.db.get_value("Cost Sheet", self.cost_sheet, "pricing_type") == "Flexo")
		margins = []
		for row in self.items or []:
			if gang_printing.is_gang_quote(self) and row.get("item_purpose") != gang_printing.BASE_ITEM:
				continue
			# Ignore an empty newly-added row, but never ignore a priced item at zero.
			if not any(row.get(k) for k in ("item_name", "cost_item", "finish_good", "custom_costing_bundle", "unit_cost", "selling_price")):
				continue
			cost = flt(row.get("unit_cost"))
			selling = (flt(row.get("base_selling_price")) if row.get("base_selling_price") is not None
				else flt(row.get("selling_price")) * (flt(self.conversion_rate) or 1))
			# A zero/negative selling price has no finite selling margin. Use -100
			# for positive cost so the approval gate cannot treat it as profitable.
			denominator = selling if is_flexo else cost
			margins.append((selling - cost) / denominator * 100 if denominator > 0 else (-100 if cost > 0 else 0))
		self.profit_margin = flt(min(margins), 9) if margins else 0

	def _fetch_creation_exchange_rate(self):
		"""Resolve currency before any normal or bundle quotation prices are populated."""
		from erpnext.setup.utils import get_exchange_rate
		base = _company_currency()
		if self.currency == base:
			self.conversion_rate = 1
			return
		rate = flt(get_exchange_rate(self.currency, base, self.date, args="for_selling"))
		if not math.isfinite(rate) or rate <= 0:
			frappe.throw(
				f"No valid selling exchange rate from {self.currency} to {base} was found for {self.date}. "
				"Set a Currency Exchange record for this date and create the quotation again.",
				title="Exchange Rate Required",
			)
		self.conversion_rate = rate

	def _validate_currency(self):
		"""Costing is in company base (LKR); the quotation may be presented in another
		currency. conversion_rate = LKR per 1 unit of the quotation currency (1 when base)."""
		base = _company_currency()
		if not self.currency:
			self.currency = base
		if self.currency == base:
			self.conversion_rate = 1
		elif not math.isfinite(flt(self.conversion_rate)) or flt(self.conversion_rate) <= 0:
			frappe.throw("Enter a positive exchange rate before saving the foreign-currency quotation.",
				title="Exchange Rate Required")

	def _apply_common_material(self):
		"""Fill blank materials from the calculation, preserving user-entered text.

		Autofill uses the existing customer-facing material resolver; an unresolved
		material stays blank rather than falling back to the raw material code.
		"""
		from nxtgen_savinda_pricing_calculator.api.offset_calculator import (
			resolve_common_material_name,
		)
		for it in (self.items or []):
			if (it.material or "").strip():
				continue
			base_mat = ""
			if it.calculation_breakdown:
				base_mat = frappe.db.get_value(
					"Calculation Breakdown", it.calculation_breakdown, "base_material"
				) or ""
			it.material = resolve_common_material_name(
				base_material=base_mat, calculation_breakdown=it.calculation_breakdown
			) or ""

	# ── Inquiry (Opportunity) lifecycle — mirrors ERPNext Quotation→Opportunity ──
	# The Opportunity status Select allows: Open / Quotation / Converted / Lost / Replied / Closed.
	# We set it DIRECTLY (never via set_status) because ERPNext's status predicates only look at
	# native Quotation/Sales Order records and would not see this custom doctype.
	def on_submit(self):
		# Quotation issued → advance the Inquiry to "Quotation"
		self._update_inquiry_status("Quotation")

	def on_update_after_submit(self):
		# status is allow_on_submit; Mark as Won / Lost changes it after submit
		if not self.has_value_changed("status"):
			return
		if self.status == "Won":
			self._update_inquiry_status("Converted")
		elif self.status == "Lost":
			self._update_inquiry_status("Lost", copy_lost=True)
		elif self.status in ("Sent", "Accepted", "Draft"):
			self._update_inquiry_status("Quotation")

	def on_cancel(self):
		self._update_inquiry_status("Open")
		self._cancel_linked_cost_sheet()

	def _cancel_linked_cost_sheet(self):
		"""Cancel the linked Cost Sheet when this quotation is cancelled — which cascades to its
		Calculation Breakdowns (Cost Sheet.on_cancel). Skipped if another SUBMITTED quotation
		still uses the same cost sheet, so a shared cost sheet isn't pulled out from under it."""
		if not self.cost_sheet or not frappe.db.exists("Cost Sheet", self.cost_sheet):
			return
		others = frappe.get_all("Savinda Quotation", filters={
			"cost_sheet": self.cost_sheet, "docstatus": 1, "name": ["!=", self.name],
		}, limit=1)
		if others:
			frappe.msgprint(
				f"Cost Sheet <b>{self.cost_sheet}</b> is still used by another submitted quotation "
				f"({others[0].name}) — left as-is.", indicator="orange", alert=True)
			return
		cs = frappe.get_doc("Cost Sheet", self.cost_sheet)
		if cs.docstatus != 1:
			return
		try:
			cs.cancel()  # Cost Sheet.on_cancel cascades → cancels the linked CBs
			frappe.msgprint(
				f"Cost Sheet <b>{cs.name}</b> and its cost breakdowns were cancelled.",
				indicator="blue", alert=True)
		except Exception:
			frappe.log_error(frappe.get_traceback(), "quotation cancel: cost sheet cancel failed")
			frappe.msgprint(
				f"Could not auto-cancel Cost Sheet {cs.name}; cancel it manually if needed.",
				indicator="red")

	def _update_inquiry_status(self, status, copy_lost=False):
		if not self.inquiry or not frappe.db.exists("Opportunity", self.inquiry):
			return
		if copy_lost:
			# Needs child rows → load the doc; skip validate to avoid status re-derivation.
			opp = frappe.get_doc("Opportunity", self.inquiry)
			opp.status = "Lost"
			if hasattr(opp, "order_lost_reason"):
				opp.order_lost_reason = self.order_lost_reason or ""
			if hasattr(opp, "lost_reasons"):
				opp.set("lost_reasons", [])
				for r in (self.lost_reasons or []):
					if r.lost_reason:
						opp.append("lost_reasons", {"lost_reason": r.lost_reason})
			opp.flags.ignore_permissions = True
			opp.flags.ignore_validate = True
			opp.save(ignore_permissions=True)
		else:
			frappe.db.set_value("Opportunity", self.inquiry, "status", status)

	# ── Auto-fill from Cost Sheet ──────────────────────────────
	def _fetch_from_cost_sheet(self):
		if not self.cost_sheet:
			return
		cs = frappe.db.get_value(
			"Cost Sheet", self.cost_sheet,
			["inquiry", "customer_name","sales_person"],
			as_dict=True,
		)
		if not cs:
			return
		# Fill inquiry
		if not self.inquiry and cs.get("inquiry"):
			self.inquiry = cs["inquiry"]
		# Always carry the party name so the quotation has a display name
		if cs.get("customer_name") and not self.customer_name:
			self.customer_name = cs["customer_name"]
		# Link a real Customer only if one matches by name (lead-based → stays blank)
		if not self.customer and cs.get("customer_name"):
			cust = frappe.db.get_value("Customer", {"customer_name": cs["customer_name"]}, "name")
			if cust:
				self.customer = cust
		if not self.sales_person and cs.get("sales_person"):
			self.sales_person = cs["sales_person"]
		# Copy the Inquiry's general Remarks on creation; preserve quotation edits.
		# Some installations do not have this optional Opportunity custom field.
		if (self.inquiry and not self.get("remarks") and not self.get("amended_from")
			and frappe.get_meta("Opportunity").has_field("custom_remarks")):
			self.remarks = frappe.db.get_value("Opportunity", self.inquiry, "custom_remarks") or ""

	# ── Auto-fill from Inquiry (Lead / Customer / Prospect) ────
	def _fetch_from_inquiry(self):
		if not self.inquiry:
			return
		opp = frappe.db.get_value(
			"Opportunity", self.inquiry,
			["customer_name", "party_name", "opportunity_from"],
			as_dict=True,
		)
		if not opp:
			return

		# Resolve a display name regardless of party type (Lead / Customer / Prospect)
		name  = opp.get("customer_name")
		party = opp.get("party_name")
		pfrom = opp.get("opportunity_from")
		if not name and party:
			if pfrom == "Lead":
				name = (frappe.db.get_value("Lead", party, "company_name")
				        or frappe.db.get_value("Lead", party, "lead_name") or party)
			elif pfrom == "Prospect":
				name = frappe.db.get_value("Prospect", party, "company_name") or party
			elif pfrom == "Customer":
				name = frappe.db.get_value("Customer", party, "customer_name") or party
			else:
				name = party

		if name and not self.customer_name:
			self.customer_name = name

		# Link a real Customer only when the inquiry is customer-based (or the name matches one)
		if not self.customer:
			if pfrom == "Customer" and party and frappe.db.exists("Customer", party):
				self.customer = party
			elif name:
				cust = frappe.db.get_value("Customer", {"customer_name": name}, "name")
				if cust:
					self.customer = cust


@frappe.whitelist()
def amend_cost_sheet(cost_sheet):
	"""Amend a CANCELLED Cost Sheet into an EDITABLE draft copy — its Calculation Breakdowns
	become editable draft copies (Cost Sheet.after_insert -> _amend_linked_cbs re-points the cost
	items to the new CBs). Returns the (new) cost sheet name. Takes the cost sheet directly so it
	works from an UNSAVED (amended) quotation. Idempotent + safe:
	  - not cancelled (already draft/submitted) -> returned as-is (nothing to amend)
	  - an amendment already exists -> reused
	"""
	if not cost_sheet or not frappe.db.exists("Cost Sheet", cost_sheet):
		frappe.throw("Cost Sheet not found.")
	old_cs = frappe.get_doc("Cost Sheet", cost_sheet)
	if old_cs.docstatus != 2:
		# Already editable (draft) or live (submitted) — nothing to amend.
		return {"cost_sheet": old_cs.name}
	existing = frappe.db.get_value(
		"Cost Sheet", {"amended_from": old_cs.name, "docstatus": ["<", 2]}, "name")
	if existing:
		return {"cost_sheet": existing}
	new_cs = frappe.copy_doc(old_cs)
	if new_cs.get("custom_quote_as_bundle"):
		new_cs.custom_bundle_fg = ""
	new_cs.amended_from = old_cs.name
	new_cs.docstatus = 0
	new_cs.insert(ignore_permissions=True)  # after_insert clones the cancelled CBs as drafts
	frappe.db.commit()
	return {"cost_sheet": new_cs.name}

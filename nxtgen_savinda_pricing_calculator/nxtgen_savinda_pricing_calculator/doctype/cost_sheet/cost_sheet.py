# Copyright (c) 2026, Techincglobal.com and contributors
import frappe
from frappe.model.document import Document
from frappe.utils import flt, cint, escape_html


class CostSheet(Document):

	def onload(self):
		if self.inquiry:
			self._fetch_inquiry_fields()
		# Display names on older bundle rows without writing/amending the Cost Sheet.
		names = {}
		for row in self.get("custom_bundle_components") or []:
			if row.cost_item and not row.get("cost_item_name"):
				if row.cost_item not in names:
					names[row.cost_item] = frappe.db.get_value("cost Item", row.cost_item, "cost_item_name") or ""
				row.cost_item_name = names[row.cost_item]

	def before_insert(self):
		if self.inquiry:
			self._fetch_inquiry_fields()
			self._copy_inquiry_child_tables()

	def validate(self):
		from nxtgen_savinda_pricing_calculator.api.quantity_range import cost_sheet_validate
		cost_sheet_validate(self)
		from nxtgen_savinda_pricing_calculator.api.tax_status import fill_tax_status
		fill_tax_status(self)

		from nxtgen_savinda_pricing_calculator.api.costing_bundle import validate_bundle, bundle_totals
		validate_bundle(self)
		for field, value in bundle_totals(self).items():
			self.set(field, value)
		self._fill_row_dimensions()
		self._calc_pricing_list_amounts()
		self._sync_bom_remarks()

	def _sync_bom_remarks(self):
		"""Push each row's BOM Remark (entered on the costing form) onto its cost Item, so the
		BOM Builder and Product Library pick it up when the FG's BOM / library are created."""
		for row in (self.get("pricing_list") or []):
			ci = row.get("item")
			if not ci or not frappe.db.exists("cost Item", ci):
				continue
			remark = (row.get("bom_remark") or "").strip()
			if remark != (frappe.db.get_value("cost Item", ci, "bom_remark") or ""):
				frappe.db.set_value("cost Item", ci, "bom_remark", remark, update_modified=False)

	def before_submit(self):
		items = {row.item for row in self.pricing_list or [] if row.item}
		if not items:
			return
		links = frappe.get_all("Cost Item Calculation", filters={
			"parenttype": "cost Item", "parentfield": "calculations",
			"parent": ["in", list(items)], "calculation_breakdown": ["is", "set"],
		}, fields=["parent", "calculation_breakdown"], order_by="idx asc")
		by_item = {}
		for link in links:
			by_item.setdefault(link.parent, []).append(link.calculation_breakdown)
		errors = []
		for row in self.pricing_list:
			names = by_item.get(row.item, [])
			if len(names) > 1:
				errors.append(escape_html(f"Pricing List row {row.idx} ({row.item}) has {len(names)} "
					f"breakdowns ({', '.join(names)})."))
		if errors:
			frappe.throw("<br>".join(errors) + "<br>Open each listed row and remove the extra "
				"calculations. Keep only one breakdown per Cost Item before submitting.",
				title="Multiple Calculation Breakdowns")

	def on_submit(self):
		"""Auto-submit all Calculation Breakdowns linked through Cost Items."""
		submitted, skipped = [], []
		for cb_name in _linked_cb_names(self):
			cb = frappe.get_doc("Calculation Breakdown", cb_name)
			if cb.docstatus == 0:
				try:
					cb.submit()
					submitted.append(cb_name)
				except Exception as e:
					frappe.log_error(str(e), f"CB submit failed: {cb_name}")
					skipped.append(cb_name)
			# docstatus 1 (already submitted) → ignore; 2 (cancelled) → ignore

		if submitted:
			frappe.msgprint(
				f"<b>{len(submitted)}</b> Calculation Breakdown(s) submitted automatically.",
				indicator="green", alert=True,
			)
		if skipped:
			frappe.msgprint(
				f"<b>{len(skipped)}</b> Calculation Breakdown(s) could not be submitted: "
				+ ", ".join(skipped),
				indicator="orange",
			)

	def before_cancel(self):
		"""Block cancellation while any draft or submitted quotation uses this costing."""
		quotations = frappe.get_all(
			"Savinda Quotation",
			filters={"cost_sheet": self.name, "docstatus": ["<", 2]},
			pluck="name",
			order_by="name asc",
		)
		if quotations:
			frappe.throw(
				"Cannot cancel this Cost Sheet because it is linked to active Savinda Quotation(s): "
				+ ", ".join(frappe.utils.escape_html(name) for name in quotations)
				+ ". Cancel the linked quotations first. For a draft quotation, remove its link or delete the draft first.",
				title="Active Quotation Linked",
			)

	def on_cancel(self):
		"""Auto-cancel all submitted Calculation Breakdowns linked through Cost Items."""
		cancelled = []
		for cb_name in _linked_cb_names(self):
			cb = frappe.get_doc("Calculation Breakdown", cb_name)
			if cb.docstatus == 1:
				cb.cancel()
				cancelled.append(cb_name)

		if cancelled:
			frappe.msgprint(
				f"<b>{len(cancelled)}</b> Calculation Breakdown(s) cancelled.",
				indicator="blue", alert=True,
			)

	def after_insert(self):
		"""After amending a Cost Sheet, amend all linked CBs from the original."""
		if not self.amended_from:
			return
		_amend_linked_cbs(self)

	# ── Copy child tables (operations, compliance) from Inquiry ──
	def _copy_inquiry_child_tables(self):
		"""Called only on before_insert. Copies from Inquiry when Cost Sheet tables are empty."""
		try:
			opp = frappe.get_doc("Opportunity", self.inquiry)
		except frappe.DoesNotExistError:
			return

		if not self.get("operations"):
			for row in (opp.get("custom_operations") or []):
				if row.disabled:
					continue
				self.append("operations", {
					"operation": row.operation,
					"remarks":   row.remarks or "",
				})

		if not self.get("compliance"):
			for row in (opp.get("custom_compliance") or []):
				val = row.get("type") or row.get("compliance_type") or ""
				if not val:
					continue
				self.append("compliance", {"type": val})

	# ── Fetch header fields from linked Inquiry ────────────────
	def _fetch_inquiry_fields(self):
		opp = frappe.db.get_value(
			"Opportunity",
			self.inquiry,
			["custom_subject", "customer_name", "custom_colour",
			 "custom_item_group", "custom_tiep","custom_department"],
			as_dict=True,
		)
		if not opp:
			return
		if opp.get("custom_subject")  and not self.subject:
			self.subject       = opp["custom_subject"]
		if opp.get("customer_name")   and not self.customer_name:
			self.customer_name = opp["customer_name"]
		if opp.get("custom_colour")   and not self.colour:
			self.colour        = cint(opp["custom_colour"])
		if opp.get("custom_item_group") and not self.item_group:
			self.item_group    = opp["custom_item_group"]
		if opp.get("custom_tiep")     and not self.tiep:
			self.tiep          = opp["custom_tiep"]
		if opp.get("custom_department") :
			department = opp.get("custom_department")
			if department =="Offset - SGSPL":
				self.pricing_type = "Offset"
			elif department =="Flexo - SGSPL":
				self.pricing_type = "Flexo"
			
			

	# ── Backfill row dimensions from the Cost Item / Inquiry ───
	def _fill_row_dimensions(self):
		"""Keep the Inquiry's dimension on every row, so it can seed Carton Size.

		Rows created before this field existed (and rows added by hand) have it
		blank — fill those from the linked Cost Item, else the Inquiry header.
		A dimension typed on the row is never overwritten.
		"""
		blank = [row for row in (self.pricing_list or []) if not (row.dimensions or "").strip()]
		if not blank:
			return

		inquiry_dim = ""
		if self.inquiry:
			inquiry_dim = frappe.db.get_value("Opportunity", self.inquiry, "custom_dimensions") or ""

		for row in blank:
			item_dim = frappe.db.get_value("cost Item", row.item, "dimensions") if row.item else None
			row.dimensions = (item_dim or inquiry_dim or "").strip()

	# ── Calculate amounts in pricing_list child table ──────────
	def _calc_pricing_list_amounts(self):
		for row in self.pricing_list or []:
			qty        = flt(row.qty)
			unit_price = flt(row.unit_price)
			row.ammount = round(qty * unit_price, 2)
			sell_unit   = flt(row.selling_unit_price)
			row.selling_ammount = round(qty * sell_unit, 2)


# ── Artwork approval ────────────────────────────────────────────

ARTWORK_APPROVER_ROLE = "Artwork Approver"


def _check_artwork_approver():
	roles = frappe.get_roles(frappe.session.user)
	if ARTWORK_APPROVER_ROLE not in roles and "System Manager" not in roles:
		frappe.throw("Only users with the '" + ARTWORK_APPROVER_ROLE + "' role can approve or reject artwork.")


def _set_artwork_status(cost_sheet, status, remarks=None):
	_check_artwork_approver()
	cs = frappe.get_doc("Cost Sheet", cost_sheet)
	cs.artwork_status = status
	cs.artwork_approved_by = frappe.session.user
	cs.artwork_approved_on = frappe.utils.now()
	if remarks is not None:
		cs.artwork_remarks = remarks
	cs.flags.ignore_permissions = True
	cs.save(ignore_permissions=True)
	return {"ok": True, "status": status}


@frappe.whitelist()
def approve_artwork(cost_sheet, remarks=None):
	return _set_artwork_status(cost_sheet, "Approved", remarks)


@frappe.whitelist()
def reject_artwork(cost_sheet, remarks=None):
	return _set_artwork_status(cost_sheet, "Rejected", remarks)


# ── Module-level helpers ────────────────────────────────────────

def _linked_cb_names(cost_sheet_doc):
	"""Return a deduplicated list of all CB names linked via Cost Items."""
	seen = set()
	for row in (cost_sheet_doc.pricing_list or []):
		if not row.item:
			continue
		try:
			ci = frappe.get_doc("cost Item", row.item)
		except frappe.DoesNotExistError:
			continue
		for calc in (ci.calculations or []):
			if calc.calculation_breakdown and calc.calculation_breakdown not in seen:
				seen.add(calc.calculation_breakdown)
				yield calc.calculation_breakdown


def _amend_linked_cbs(new_doc):
	"""
	For each cancelled CB in the original Cost Sheet, create an amendment
	and re-link it on the shared Cost Item so the new Cost Sheet picks it up.
	"""
	try:
		old_doc = frappe.get_doc("Cost Sheet", new_doc.amended_from)
	except frappe.DoesNotExistError:
		return

	amended_count = 0

	for row in (old_doc.pricing_list or []):
		if not row.item:
			continue
		try:
			ci = frappe.get_doc("cost Item", row.item)
		except frappe.DoesNotExistError:
			continue

		ci_dirty = False
		for calc in ci.calculations:
			old_cb_name = calc.calculation_breakdown
			if not old_cb_name:
				continue

			try:
				old_cb = frappe.get_doc("Calculation Breakdown", old_cb_name)
			except frappe.DoesNotExistError:
				continue

			if old_cb.docstatus != 2:
				continue  # only amend cancelled CBs

			# Create an amendment of the cancelled CB
			new_cb = frappe.copy_doc(old_cb)
			new_cb.docstatus   = 0
			new_cb.amended_from = old_cb_name
			# Clear submit-only fields so it opens as a clean draft
			new_cb.insert(ignore_permissions=True)

			# Point this Cost Item calculation row to the new CB
			calc.calculation_breakdown = new_cb.name
			for component in new_doc.get("custom_bundle_components") or []:
				if component.cost_item == ci.name and component.calculation_breakdown == old_cb_name:
					component.calculation_breakdown = new_cb.name
					frappe.db.set_value("Costing Bundle Component", component.name, "calculation_breakdown", new_cb.name)
			calc.unit_cost = flt(old_cb.unit_cost)
			ci_dirty = True
			amended_count += 1

		if ci_dirty:
			ci.save(ignore_permissions=True)

	if amended_count:
		frappe.msgprint(
			f"<b>{amended_count}</b> Calculation Breakdown(s) amended and ready to edit. "
			"Open each item's calculation panel to review and re-submit.",
			indicator="blue",
		)

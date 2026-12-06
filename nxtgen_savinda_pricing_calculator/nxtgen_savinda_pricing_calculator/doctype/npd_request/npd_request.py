# Copyright (c) 2026, Techincglobal.com and contributors
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now, flt

class NPDRequest(Document):

	def before_insert(self):
		# A :Company field default queries Company.company, which does not exist.
		# Resolve configured defaults only, and preserve an explicit selection.
		if not self.get("company"):
			self.company = (frappe.defaults.get_user_default("Company")
				or frappe.db.get_single_value("Global Defaults", "default_company"))

		# Apply to all creation routes and pricing types, without replacing an
		# explicitly entered sample size or changing it on subsequent saves.
		if self.get("inquiry"):
			inquiry = frappe.get_doc("Opportunity", self.inquiry)
			inquiry.check_permission("read")
			if not (self.get("size") or "").strip():
				self.size = (inquiry.get("custom_dimensions") or "").strip()
			if inquiry.get("custom_board"):
				self.material = inquiry.get("custom_board")
		if self.get("inquiry") and not self.get("finishing_details"):
			self.set("finishing_details", get_inquiry_finishings(self.inquiry))
		if not self.created_by_name:
			self.created_by_name = (
				frappe.db.get_value("User", frappe.session.user, "full_name")
				or frappe.session.user
			)
		if not self.created_on:
			self.created_on = now()

	def before_submit(self):
		if self.get("workflow_state") != "Approved":
			frappe.throw(_("Approve the NPD Request through its approval workflow before submitting."))
		from .sample_manufacturing import validate_batch
		if self.pricing_type == "GMG":
			from .gmg import validate_approval
			validate_approval(self)
		else:
			validate_batch(self)

	def on_submit(self):
		from .sample_manufacturing import create_sample_manufacturing
		if self.pricing_type == "GMG":
			from .gmg import create_fg
			create_fg(self)
		else:
			create_sample_manufacturing(self)

	@frappe.whitelist(methods=["POST"])
	def complete_sample_manufacturing(self):
		"""Recover an interrupted approved NPD without resubmitting or duplicating it."""
		self.check_permission("write")
		self.check_permission("submit")
		frappe.db.sql("select name from `tabNPD Request` where name=%s for update", self.name)
		self.reload()
		if self.docstatus != 1 or self.get("workflow_state") != "Approved":
			frappe.throw(_("Only an approved, submitted NPD Request can complete sample manufacturing."))
		frappe.db.savepoint("npd_sample_recovery")
		try:
			self.on_submit()
		except Exception:
			frappe.db.rollback(save_point="npd_sample_recovery")
			raise
		return {"sample_fg": self.sample_fg, "sample_bom": self.sample_bom, "material_request": self.material_request}

	@frappe.whitelist(methods=["POST"])
	def create_work_order(self, fg_warehouse: str, source_warehouse: str = None, wip_warehouse: str = None):
		"""Create one draft sample Work Order, using standard ERPNext BOM mapping."""
		self.check_permission("write")
		frappe.has_permission("Work Order", "create", throw=True)
		frappe.db.sql("select name from `tabNPD Request` where name=%s for update", self.name)
		self.reload()
		if self.docstatus != 1 or self.get("workflow_state") != "Approved":
			frappe.throw(_("Approve and submit the NPD Request before creating a Work Order."))
		if self.get("sample_work_order"):
			order = frappe.get_doc("Work Order", self.sample_work_order)
			order.check_permission("read")
			if order.docstatus != 2:
				if order.production_item != self.sample_fg or order.company != self.company:
					frappe.throw(_("The linked Work Order does not match this NPD sample and company."))
				if order.get("custom_npd_request") not in (None, "", self.name):
					frappe.throw(_("This Work Order is already linked to another NPD Request."))
				# Repair provenance on orders created before these fields existed;
				# the authoritative NPD link above is locked and permission checked.
				order.db_set({"custom_is_npd": 1, "custom_npd_request": self.name})
				return {"work_order": order.name, "existing": True}
		from .sample_manufacturing import batch_signature
		from nxtgen_savinda_pricing_calculator.api.production_plan import _npd_sample_fg_items
		from erpnext.manufacturing.doctype.work_order.work_order import make_work_order
		_npd_sample_fg_items(self)
		if self.get("sample_batch_signature") != batch_signature(self):
			frappe.throw(_("The sample batch differs from its approved BOM. Revise the NPD before manufacturing."))
		if not fg_warehouse:
			frappe.throw(_("Select a Finished Goods Warehouse."))
		for warehouse in (fg_warehouse, source_warehouse, wip_warehouse):
			if warehouse and not frappe.db.exists("Warehouse", {"name": warehouse, "company": self.company, "is_group": 0, "disabled": 0}):
				frappe.throw(_("Warehouse {0} must be enabled, non-group and belong to the NPD Company.").format(warehouse))
		order = make_work_order(self.sample_bom, self.sample_fg, qty=flt(self.sample_qty), company=self.company, use_multi_level_bom=False)
		order.custom_is_npd = 1
		order.custom_npd_request = self.name
		order.fg_warehouse = fg_warehouse
		if source_warehouse:
			order.source_warehouse = source_warehouse
		if wip_warehouse:
			order.wip_warehouse = wip_warehouse
		if order.meta.has_field("custom_department"):
			order.custom_department = self.department
		order.insert()
		self.db_set("sample_work_order", order.name)
		return {"work_order": order.name, "existing": False}

	@frappe.whitelist(methods=["POST"])
	def create_gmg_repack(self, material, length, source_warehouse, target_warehouse):
		from .gmg import create_repack
		return create_repack(self, material, length, source_warehouse, target_warehouse)

	@frappe.whitelist(methods=["POST"])
	def confirm_gmg_handover(self, recipient, sheets, remarks=None):
		from .gmg import handover
		return handover(self, recipient, sheets, remarks)

	@frappe.whitelist(methods=["POST"])
	def revise_gmg(self, reason):
		from .gmg import revise
		return revise(self, reason)

	def before_cancel(self):
		if self.get("gmg_stock_entry") and frappe.db.get_value("Stock Entry", self.gmg_stock_entry, "docstatus") != 2:
			frappe.throw(_("Cancel the linked GMG Repack before cancelling this NPD."))

	def validate(self):
		from .gmg import validate_changes
		validate_changes(self)

		from .sample_manufacturing import batch_signature
		before = self.get_doc_before_save()
		for field in ("sample_fg", "sample_bom", "sample_batch_signature", "sample_work_order", "production_status"):
			if self.get(field) != (before.get(field) if before else None):
				if self.get(field) or (before and before.get(field)):
					frappe.throw(_("{0} is managed by sample manufacturing and cannot be changed manually.").format(field))
		if before and before.get("sample_bom") and before.get("sample_batch_signature") != batch_signature(self):
			frappe.throw(_("The sample BOM is already submitted. Cancel/amend this NPD Request for material or sample quantity revisions."))

		for row in self.get("required_materials") or []:
			if flt(row.get("qty")) <= 0:
				frappe.throw(f"Required Materials row {row.idx}: Quantity must be greater than zero.")
		# Keep the legacy text used by existing job-ticket/PP consumers in sync.
		before = self.get_doc_before_save()
		if self.get("finishing_details") or (before and before.get("finishing_details")):
			self.finishings = ", ".join(dict.fromkeys(
				r.finishing for r in self.finishing_details if r.get("finishing")
			))
		if self.customer and not self.customer_name:
			self.customer_name = (
				frappe.db.get_value("Customer", self.customer, "customer_name")
				or self.customer_name
			)
		self.status = {0: "Draft", 1: "Submitted", 2: "Cancelled"}.get(self.docstatus, "Draft")


@frappe.whitelist()
def get_inquiry_finishings(inquiry):
	"""Copy active Inquiry finishing rows; no writes to the source Inquiry."""
	opp = frappe.get_doc("Opportunity", inquiry)
	opp.check_permission("read")
	return [{"finishing": row.operation, "remarks": row.get("remarks") or ""}
		for row in (opp.get("custom_operations") or [])
		if row.get("operation") and not row.get("disabled")]

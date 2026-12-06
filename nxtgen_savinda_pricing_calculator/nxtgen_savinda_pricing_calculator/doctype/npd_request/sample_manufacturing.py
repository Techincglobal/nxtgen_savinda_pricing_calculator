"""Sample manufacturing owned by NPD Request; no commercial FG approval shortcuts."""
import hashlib
import json
import math

import frappe
from frappe import _
from frappe.utils import flt
from erpnext.stock.doctype.item.item import get_uom_conv_factor


def positive(value, label):
	value = flt(value)
	if not math.isfinite(value) or value <= 0:
		frappe.throw(_("{0} must be greater than zero.").format(label))
	return value


def batch_signature(doc):
	payload = [doc.get("company"), doc.get("department"), doc.get("sample_uom"), flt(doc.get("sample_qty")),
		sorted((r.item_code, r.uom, flt(r.qty)) for r in doc.get("required_materials") or [])]
	return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def validate_batch(doc, require_materials=True):
	positive(doc.get("sample_qty"), _("Sample Qty"))
	if not doc.get("company") or not frappe.db.exists("Company", doc.company):
		frappe.throw(_("Select a valid Company before approving the NPD Request."))
	if not frappe.db.get_value("Company", doc.company, "default_currency"):
		frappe.throw(_("Configure the NPD Company currency before approval."))
	department = frappe.db.get_value("Department", doc.get("department"), ["name", "company", "is_group"], as_dict=True) if doc.get("department") else None
	if not department or department.is_group or (department.company and department.company != doc.company):
		frappe.throw(_("Select a non-group Department belonging to the NPD Company."))
	if not doc.get("sample_uom") or not frappe.db.exists("UOM", doc.sample_uom):
		frappe.throw(_("Select a valid Sample UOM."))
	if frappe.db.get_value("UOM", doc.sample_uom, "must_be_whole_number") and flt(doc.sample_qty) % 1:
		frappe.throw(_("Sample Qty must be a whole number for this UOM."))
	if not require_materials:
		return []
	rows = doc.get("required_materials") or []
	if not rows:
		frappe.throw(_("Add at least one Required Material before approving the NPD Request."))
	codes = list({r.get("item_code") for r in rows if r.get("item_code")})
	items = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes]},
		fields=["name", "disabled", "is_stock_item", "has_variants", "stock_uom", "item_group", "variant_of"])}
	groups = set(frappe.get_all("Item Group", filters={"name": ["descendants of (inclusive)", "Raw Material"]}, pluck="name"))
	result = []
	for row in rows:
		label = _("Required Materials row {0}").format(row.idx)
		item = items.get(row.get("item_code"))
		if not item or item.disabled or not item.is_stock_item or item.has_variants or item.item_group not in groups:
			frappe.throw(_("{0}: select an enabled stock Item under Raw Material (not a variant template).").format(label))
		qty = positive(row.get("qty"), _("{0} Quantity").format(label))
		if not row.get("uom") or not frappe.db.exists("UOM", row.uom):
			frappe.throw(_("{0}: select a valid UOM.").format(label))
		# ERPNext get_conversion_factor falls back to 1 even when no mapping exists.
		# Resolve explicit Item/template mappings first, then standard global UOM mappings.
		factor = material_conversion(item, row.uom)
		if not math.isfinite(factor) or factor <= 0:
			frappe.throw(_("{0}: configure the {1} to {2} UOM conversion on Item {3}.").format(label, row.uom, item.stock_uom, item.name))
		for uom, value in ((row.uom, qty), (item.stock_uom, qty * factor)):
			if frappe.db.get_value("UOM", uom, "must_be_whole_number") and abs(value - round(value)) > 0.000001:
				frappe.throw(_("{0}: quantity must be a whole number in {1}.").format(label, uom))
		result.append(dict(item_code=item.name, qty=qty, uom=row.uom, stock_uom=item.stock_uom,
			conversion_factor=factor, do_not_explode=1))
	return result


def material_conversion(item, uom):
	if uom == item.stock_uom:
		return 1.0
	for name in (item.name, item.get("variant_of")):
		if name:
			factor = frappe.db.get_value("UOM Conversion Detail", {"parent": name, "parenttype": "Item", "uom": uom}, "conversion_factor")
			if factor is not None:
				return flt(factor)
	return flt(get_uom_conv_factor(uom, item.stock_uom))


def enable_npd_sample(item, npd):
	"""Explicit NPD-only exemption authorized by the business owner.

	Called only for the Item just inserted by NPD approval, never an arbitrary Item
	or a commercial FG. Existing workflow definitions and other Item paths stay intact.
	"""
	from frappe.model.workflow import get_workflow_name
	if item.item_group != "sample-fg" or item.get("custom_department") != npd.department:
		frappe.throw(_("Only this NPD's sample-fg Item can be enabled automatically."))
	values = {"disabled": 0}
	workflow = get_workflow_name("Item")
	if workflow:
		wf = frappe.get_cached_doc("Workflow", workflow)
		states = [r for r in wf.states if r.update_field == "disabled" and str(r.update_value) == "0" and str(r.doc_status) == "0"]
		if len(states) != 1:
			frappe.throw(_("Item workflow {0} must have one unambiguous enabled state for NPD auto-enabling.").format(workflow))
		values[wf.workflow_state_field] = states[0].state
	# This narrowly scoped workflow bypass is intentional: NPD approval is the
	# authorization for this newly generated sample Item, including verification.
	item.db_set(values)
	item.add_comment("Info", _("Automatically verified and enabled by approval of NPD Request {0}.").format(npd.name))


def submit_with_workflow(doc):
	"""Use a permitted direct submit transition; never skip intermediate approvals."""
	from frappe.model.workflow import apply_workflow, get_transitions, get_workflow_name
	workflow = get_workflow_name(doc.doctype)
	if not workflow:
		doc.submit()
		return
	wf = frappe.get_cached_doc("Workflow", workflow)
	states = {r.state: str(r.doc_status) for r in wf.states}
	actions = [t.action for t in get_transitions(doc) if states.get(t.next_state) == "1"]
	if len(actions) != 1:
		frappe.throw(_("Workflow {0} requires separate approval steps for {1}. Automatic NPD approval cannot submit it without those approvals.").format(workflow, doc.doctype))
	apply_workflow(doc, actions[0])
	doc.reload()
	if doc.docstatus != 1:
		frappe.throw(_("{0} was not submitted by its workflow.").format(doc.doctype))


def ensure_sample_group():
	"""Install/migration only; leave an existing group and its settings untouched."""
	if frappe.db.exists("Item Group", "sample-fg"):
		return
	parent = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ""}, "name")
	if not parent:
		frappe.throw(_("Create the root Item Group before installing sample-fg."))
	doc = frappe.new_doc("Item Group")
	doc.item_group_name, doc.parent_item_group, doc.is_group = "sample-fg", parent, 0
	if doc.meta.has_field("custom_abbr"):
		doc.custom_abbr = "SMP"
	doc.insert()


def new_sample_item(doc):
	if not frappe.db.exists("Item Group", {"name": "sample-fg", "is_group": 0}):
		frappe.throw(_("Run app migration to create the sample-fg Item Group, and ensure it is not a group node."))
	item = frappe.new_doc("Item")
	item.item_name = _("{0} - {1}").format(doc.get("job_title") or _("NPD Sample"), doc.name)
	item.description = item.item_name
	item.item_group, item.stock_uom = "sample-fg", doc.sample_uom
	item.is_stock_item, item.is_purchase_item, item.is_sales_item = 1, 0, 0
	if not item.meta.has_field("custom_department"):
		frappe.throw(_("Item Department field is missing. Run the app migration first."))
	item.custom_department = doc.department
	for field, dt, name in (("custom_department_abbr", "Department", doc.department), ("custom_item_group_abbr", "Item Group", "sample-fg")):
		if item.meta.has_field(field):
			item.set(field, frappe.db.get_value(dt, name, "custom_abbr"))
			if not item.get(field):
				frappe.throw(_("Set the abbreviation on {0} {1} before creating the sample FG.").format(dt, name))
	# Respect Item autoname and site naming rules. Item Code mode needs a supplied code.
	if frappe.db.get_default("item_naming_by") != "Naming Series":
		item.item_code = "NPD-" + doc.name
	item.append("item_defaults", {"company": doc.company})
	# The authorized NPD submission creates a fixed, validated sample payload;
	# the approver need not also hold the general Item creation role.
	item.insert(ignore_permissions=True)
	return item


def create_sample_manufacturing(doc):
	"""Called only from the owning controller after the Approved document is persisted.

	The NPD row lock serializes competing approval paths. Standard request transaction
	rollback covers Item, BOM, links and Manufacture MR when any step fails.
	"""
	locked = frappe.db.sql("select sample_fg, sample_bom, sample_batch_signature from `tabNPD Request` where name=%s for update", doc.name, as_dict=True)
	if not locked:
		frappe.throw(_("Save the NPD Request before creating sample manufacturing records."))
	# Re-read links after acquiring the lock so a retried caller cannot duplicate them.
	if locked[0].get("sample_bom"):
		for field in ("sample_fg", "sample_bom", "sample_batch_signature"):
			doc.set(field, locked[0].get(field))
	materials = validate_batch(doc)
	if doc.get("sample_bom"):
		if doc.sample_batch_signature != batch_signature(doc):
			frappe.throw(_("The sample batch has changed. Cancel/amend the NPD Request to create a revised sample BOM."))
		bom = frappe.get_doc("BOM", doc.sample_bom)
		if bom.docstatus != 1 or not bom.is_active or bom.item != doc.sample_fg:
			frappe.throw(_("The linked sample BOM must be active, submitted, and belong to the sample FG."))
		return
	if doc.get("sample_fg"):
		item = frappe.get_doc("Item", doc.sample_fg)
	else:
		# Recover the exact Item from an interrupted Item-Code-mode approval.
		# Never adopt an arbitrary Item just because its group matches.
		orphan_code = "NPD-" + doc.name
		if frappe.db.exists("Item", orphan_code):
			item = frappe.get_doc("Item", orphan_code)
			expected_name = _("{0} - {1}").format(doc.get("job_title") or _("NPD Sample"), doc.name)
			if item.item_name != expected_name or item.default_bom:
				frappe.throw(_("Item {0} already exists with different details or a BOM; review it before retrying sample manufacturing.").format(orphan_code))
		else:
			item = new_sample_item(doc)
	if item.stock_uom != doc.sample_uom or item.item_group != "sample-fg" or item.get("custom_department") != doc.department or not item.is_stock_item:
		frappe.throw(_("The sample FG must match the NPD Department, Sample UOM and sample-fg Item Group and be a stock Item."))
	# Covers both fresh Items and the verified sample from an interrupted approval.
	enable_npd_sample(item, doc)
	item.reload()
	if item.disabled:
		frappe.throw(_("Sample FG {0} could not be enabled.").format(item.name))
	bom = frappe.get_doc(dict(doctype="BOM", item=item.name, company=doc.company,
		quantity=flt(doc.sample_qty), uom=doc.sample_uom, is_active=1, is_default=1,
		currency=frappe.db.get_value("Company", doc.company, "default_currency"), conversion_rate=1,
		with_operations=0, rm_cost_as_per="Valuation Rate", items=materials))
	# Internal NPD approval automation; existing BOM workflows still apply below.
	bom.insert(ignore_permissions=True)
	submit_with_workflow(bom)  # Runs permissions, workflow, costing and default-BOM updates.
	doc.db_set({"sample_fg": item.name, "sample_bom": bom.name, "sample_batch_signature": batch_signature(doc)})

# Copyright (c) 2026, Techincglobal.com
"""Install-time setup for nxtgen_savinda_pricing_calculator."""

import os

import frappe
from frappe.utils.nestedset import rebuild_tree

ROOT_ITEM_GROUP = "All Item Groups"

# Calculation seed/master data is imported only on install, skipping existing
# records. Migrations update schema and app-managed print layouts, not masters,
# rates, saved calculations or workspaces. Order matters: dependencies first.
INSTALL_ONLY_FIXTURES = [
	"role.json",                # roles first (independent)
	"item_group.json",          # parent group for the rate items
	"item.json",                # CALC-% rate items (used by Cost Fact Items)
	"cost_fact.json",           # references the rate items above
	"offset_machine.json",
	"offset_ink.json",
	"flexo_foil.json",
	"offset_spec.json",         # references cost facts + machines above
	"costing_configuration.json",  # single — tax/wastage config
	"install_only/master_data.json",  # exported production masters
	"install_only/user_interface.json",  # workspaces, selected scripts and formats
]


def before_install():
	"""Ensure the Item Group nested-set tree is healthy before any data import.

	The "Costing Rate Items" group is parented under "All Item Groups"; if the
	root is missing or its nested-set (lft/rgt) is unbuilt, the import fails with
	"cannot unpack non-iterable NoneType object". We repair that here.

	Roles are also created here so DocTypes whose permissions reference our roles
	(e.g. NPD Request → CS Team / BOM Team) sync cleanly during install.
	"""
	_ensure_item_group_tree()
	_ensure_roles()


def before_migrate():
	"""Create our roles BEFORE DocTypes sync, so DocPerms referencing CS Team /
	BOM Team / Supply Chain / Artwork Approver don't fail on a fresh migrate."""
	_ensure_roles()


def after_install():
	"""Seed master data on install.

	Seeding is NON-DESTRUCTIVE: a record is created only if it does not already
	exist. So even if Frappe Cloud re-runs this on an app update, it will NEVER
	overwrite records edited on the live site (Cost Fact, Offset Ink, Machine,
	Spec, Items, Costing Configuration, etc.) — it only fills in genuinely
	missing ones.
	"""
	_ensure_item_group_tree()
	_migrate_offset_cut_sheet_totals()
	_ensure_custom_fields()
	_ensure_property_setters()
	_ensure_roles()
	_ensure_workflow()
	_ensure_quotation_workflow()
	_ensure_npd_request_workflow()
	from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.sample_manufacturing import ensure_sample_group
	ensure_sample_group()
	from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.gmg import setup_defaults
	setup_defaults()
	_ensure_packing_workflow()
	_seed_install_only_fixtures()
	from frappe.modules.patch_handler import run_single
	run_single("nxtgen_savinda_pricing_calculator.patches.v1_0.flexo_minimum_wastage")
	from nxtgen_savinda_pricing_calculator.api.fg_approval import setup_fg_approval
	setup_fg_approval()
	from nxtgen_savinda_pricing_calculator.api.costing_bundle import setup_bundle_fields
	setup_bundle_fields()
	_sync_code_print_formats()
	_upgrade_quotation_price_layouts()
	_upgrade_quotation_product_size()
	_upgrade_offset_ticket_variant_expiry()


def apply_install_only_configuration():
	"""Safely apply the exported configuration to an already-installed site.

	Use only as a one-time repair when the app was installed before the exported
	JSON files were present. Existing records remain untouched.
	"""
	return _seed_install_only_fixtures()


def after_migrate():
	"""Runs on every migrate/update.

	Master/seed data is intentionally NOT re-imported here. We only keep the
	Item Group tree healthy, ensure fields/roles/workflows exist, and update the
	app-managed print layouts. Saved calculation data is never refreshed here.
	"""
	_migrate_offset_cut_sheet_totals()
	_ensure_item_group_tree()
	_ensure_custom_fields()
	_ensure_property_setters()
	_ensure_roles()
	_ensure_workflow()
	_ensure_quotation_workflow()
	_ensure_npd_request_workflow()
	from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.sample_manufacturing import ensure_sample_group
	ensure_sample_group()
	from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.npd_request.gmg import setup_defaults
	setup_defaults()
	_ensure_packing_workflow()
	# Legacy transaction/workflow conversions are explicit repair operations only.
	# Installing/updating must not rewrite existing plans or deactivate site workflows.
	from nxtgen_savinda_pricing_calculator.api.fg_approval import setup_fg_approval
	setup_fg_approval()
	from nxtgen_savinda_pricing_calculator.api.costing_bundle import setup_bundle_fields
	setup_bundle_fields()
	_sync_code_print_formats()
	_upgrade_quotation_price_layouts()
	_upgrade_quotation_product_size()
	_upgrade_offset_ticket_variant_expiry()


def _migrate_flexo_planning_rows():
	"""Copy existing Flexo planning rows out of the former shared Offset/Flexo child table.

	The old table remains in the database for audit/history, while each copied row keeps its
	original child-row name.  Re-running migrate is therefore safe and never duplicates data.
	"""
	try:
		legacy_rows = frappe.db.sql("""
			select p.name, p.parent, p.idx, p.fg_item, p.item_name, p.qty, p.reel_area,
				p.cost_item, p.calculation_breakdown
			from `tabProduction Planning Item` p
			inner join `tabProduction Plan` pp on pp.name = p.parent
			where p.parenttype = 'Production Plan'
				and p.parentfield = 'custom_flexo_planning'
				and ifnull(pp.custom_pricing_type, 'Offset') = 'Flexo'
			order by p.parent, p.idx
		""", as_dict=True)
		for old in legacy_rows:
			if frappe.db.exists("Flexo Production Planning Item", {"legacy_planning_row": old.name}):
				continue
			# The Job Ticket is the source for the traceability fields that did not exist
			# in the former shared planning table.
			ticket = frappe.db.get_value(
				"Job Ticket Item",
				{"parent": old.parent, "parentfield": "custom_ticket_items", "fg_item": old.fg_item},
				["size", "pack_date", "exp_date", "batch_no", "product_code", "reel_length", "reel_width", "slit_width"],
				as_dict=True,
			) or {}
			frappe.get_doc({
				"doctype": "Flexo Production Planning Item",
				"parent": old.parent, "parenttype": "Production Plan", "parentfield": "custom_flexo_planning",
				"idx": old.idx, "fg_item": old.fg_item, "item_name": old.item_name, "qty": old.qty,
				"size": ticket.get("size"), "pack_date": ticket.get("pack_date"),
				"exp_date": ticket.get("exp_date"), "batch_no": ticket.get("batch_no"),
				"product_code": ticket.get("product_code"), "reel_length": ticket.get("reel_length"),
				"reel_width": ticket.get("reel_width"), "reel_area": old.reel_area,
				"slit_width": ticket.get("slit_width"), "cost_item": old.cost_item,
				"calculation_breakdown": old.calculation_breakdown, "legacy_planning_row": old.name,
			}).insert(ignore_permissions=True)
		if legacy_rows:
			frappe.db.commit()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "pricing_calculator: migrate Flexo planning rows failed")


# These named layouts are app-managed and updated on installation/migration.
# Other site-created print formats are not included and remain untouched.
CODE_PRINT_FORMATS = (
	"offset_job_ticket", "flexo_job_ticket", "offset_npd_job_ticket", "flexo_npd_job_ticket",
	"savinda_quotation", "product_costing_summary",
	"aod", "offset_npd_sample_ticket", "flexo_npd_sample_ticket", "gmg_npd_sample_ticket",
)


def _sync_code_print_formats():
	"""Update only app-managed print layouts, never calculation/master records."""
	import json
	for slug in CODE_PRINT_FORMATS:
		path = frappe.get_app_path(
			"nxtgen_savinda_pricing_calculator", "nxtgen_savinda_pricing_calculator",
			"print_format", slug, slug + ".json",
		)
		if not os.path.exists(path):
			continue
		try:
			with open(path, encoding="utf-8") as f:
				data = json.load(f)
			name = data.get("name")
			if not name:
				continue
			# Skip control/audit keys — we only push the presentation payload.
			skip = {"creation", "modified", "modified_by", "owner", "docstatus", "idx", "doctype", "name"}
			payload = {k: v for k, v in data.items() if k not in skip}
			payload["standard"] = "No"
			pf = (frappe.get_doc("Print Format", name)
			      if frappe.db.exists("Print Format", name) else frappe.new_doc("Print Format"))
			pf.update(payload)
			pf.name = name  # Print Format autoname = Prompt
			pf.save(ignore_permissions=True)
			frappe.db.commit()
		except Exception:
			frappe.log_error(
				title="pricing_calculator: sync code print format failed (%s)" % slug,
				message=frappe.get_traceback(),
			)
	from nxtgen_savinda_pricing_calculator.api.costing_bundle import _ensure_combined_print_format
	_ensure_combined_print_format(overwrite=True)


def _gang_quotation_html(html):
	"""Apply the gang row source only to the known name/variant layout."""
	prefix = "{% set quote_rows = get_gang_quotation_print_rows(doc) if doc.get('is_gang_printing') else doc.items %}"
	previous = "{% set quote_rows = (doc.items | selectattr('item_purpose', 'equalto', 'Costing Item') | list) if doc.get('is_gang_printing') else doc.items %}"
	if html.startswith(previous):
		return prefix + html[len(previous):]
	loop = "{% for row in doc.items %}"
	if (html.count(loop) == 4 and "ns_i.names" in html and "ns_v.vks" in html
		and "get_quotation_print_rate(doc, row)" in html and "quote_rows" not in html):
		return prefix + html.replace(loop, "{% for row in quote_rows %}")
	return html


def _upgrade_quotation_price_layouts():
	"""Upgrade known pricing and gang row expressions while preserving site layouts."""
	heading = "Price Per Piece ({{ doc.currency or 'LKR' }})"
	rate = "{{ '{:.2f}'.format(((row.base_selling_price or 0) / (doc.conversion_rate or 1)) or (row.selling_price or 0)) }}"
	for row in frappe.get_all("Print Format", filters={"doc_type": "Savinda Quotation"}, fields=["name", "html"]):
		html = row.html or ""
		if row.name in ("Savinda Quotation", "Quotation-Savinda"):
			html = _gang_quotation_html(html)
		# Upgrade known expressions only, preserving all other custom formatting.
		if heading in html and rate in html:
			html = html.replace(heading, "{{ get_quotation_price_basis(doc).label | e }}").replace(
				rate, "{{ get_quotation_print_rate(doc, row) }}")
		html = html.replace("get_quotation_price_basis(doc.currency)", "get_quotation_price_basis(doc)")
		if html == (row.html or ""):
			continue
		# Standard formats are maintained by migrations, not Desk form editing.
		frappe.db.set_value("Print Format", row.name, "html", html)


def _quotation_product_size_html(html):
	"""Replace only the legacy Offset cut-sheet fallback, preserving the layout."""
	import re
	old = [
		"{% set cl = cb_form.get('cut_sheet_l') or frappe.db.get_value('Calculation Breakdown', ns_r.cb, 'cut_sheet_l') or 0 %}",
		"{% set cw = cb_form.get('cut_sheet_w') or cb_form.get('cut_sheetw') or frappe.db.get_value('Calculation Breakdown', ns_r.cb, 'cut_sheetw') or 0 %}",
		"{% if cl and cw %}{% set ns_r.sz = (cl | int | string) + ' x ' + (cw | int | string) + ' INCH' %}{% endif %}",
	]
	return re.sub(
		r"\s+".join(re.escape(line) for line in old),
		"{% set ns_r.sz = cb_form.get('carton_size') or frappe.db.get_value('Calculation Breakdown', ns_r.cb, 'carton_size') or '' %}",
		html,
	)


def _upgrade_quotation_product_size():
	"""Upgrade existing quotation formats without replacing site-owned HTML."""
	for row in frappe.get_all("Print Format", filters={"doc_type": "Savinda Quotation"}, fields=["name", "html"]):
		html = _quotation_product_size_html(row.html or "")
		if html != (row.html or ""):
			pf = frappe.get_doc("Print Format", row.name)
			pf.html = html
			pf.save(ignore_permissions=True)


def _offset_ticket_variant_expiry_html(html):
	"""Targeted bindings only: leave dimensions in the header and expected dates alone."""
	return html.replace("{{ item.variant_value or item.size }}", '{{ item.variant_value or "" }}').replace(
		"{% if item.exp_date %}{{ frappe.utils.formatdate(item.exp_date) }}{% endif %}",
		'{{ (item.expiry_date or "") | e }}',
	)


def _upgrade_offset_ticket_variant_expiry():
	"""Update the requested custom layout without replacing its site-owned HTML."""
	name = "Offset Job Ticket - 1"
	if not frappe.db.exists("Print Format", name):
		return
	pf = frappe.get_doc("Print Format", name)
	if pf.doc_type != "Production Plan":
		return
	html = _offset_ticket_variant_expiry_html(pf.html or "")
	if html != (pf.html or ""):
		pf.html = html
		pf.save(ignore_permissions=True)


def _ensure_roles():
	"""Create app roles if missing (idempotent, non-destructive)."""
	for role in ("Artwork Approver", "CS Team", "BOM Team", "Pre-Print Team", "Supply Chain", "Quotation Approver", "NPD Approver"):
		if not frappe.db.exists("Role", role):
			try:
				frappe.get_doc({
					"doctype": "Role", "role_name": role, "desk_access": 1,
				}).insert(ignore_permissions=True)
			except Exception:
				frappe.log_error(
					title=f"pricing_calculator: create role failed ({role})",
					message=frappe.get_traceback(),
				)
		
	frappe.db.commit()


def _ensure_property_setters():
	"""Relax ERPNext's mandatory `po_items` on Production Plan so a plan can be created
	while some items are still awaiting a BOM (the full item list lives in
	custom_ticket_items). Idempotent."""
	try:
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter
		existing = frappe.db.get_value("Property Setter", {
			"doc_type": "Production Plan", "field_name": "po_items", "property": "reqd",
		})
		if not existing:
			make_property_setter(
				"Production Plan", "po_items", "reqd", "0", "Check",
				validate_fields_for_doctype=False,
			)
			frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: ensure property setters failed",
			message=frappe.get_traceback(),
		)
	try:
		make_property_setter(
            "Sales Order",          # DocType
            "po_no",    # Fieldname
            "reqd",              # Property
            "1",             # Value
            "Check",                 # Property type
            validate_fields_for_doctype=False
        )
		frappe.db.commit()

		frappe.clear_cache(doctype="Sales Order")
	except Exception:
		frappe.log_error(
			title="pricing_calculator: ensure property setters failed",
			message=frappe.get_traceback(),
		)
	try:
		make_property_setter(
            "Opportunity",          # DocType
            "opportunity_owner",    # Fieldname
            "options",              # Property
            "Employee",             # Value
            "Data",                 # Property type
            validate_fields_for_doctype=False
        )
		frappe.db.commit()

		frappe.clear_cache(doctype="Opportunity")

	except Exception:
		frappe.log_error(
			title="pricing_calculator: update Opportunity Owner field failed",
			message=frappe.get_traceback(),
		)


WORKFLOW_NAME = "Production Plan Approval"


def _existing_workflow(name, document_type):
	"""Preserve even renamed or disabled site workflows for this document type."""
	return frappe.db.exists("Workflow", name) or frappe.db.exists(
		"Workflow", {"document_type": document_type}
	)


def _ensure_workflow():
	"""Create the default Production Plan workflow only when no site workflow exists."""
	if not frappe.db.table_exists("Workflow"):
		return
	if _existing_workflow(WORKFLOW_NAME, "Production Plan"):
		return
	try:
		# (state, doc_status, owning role, style)
		states = [
			("Draft",                   "0", "CS Team",            ""),
			("BOM Validation",          "0", "BOM Team",           "Warning"),
			("Supply Chain Validation", "0", "Supply Chain",       "Warning"),
			("Approved",                "0", "Supply Chain",       "Success"),
			("Submitted",               "1", "Manufacturing User", "Success"),
			("Rejected",                "0", "CS Team",            "Danger"),
		]
		for state, _ds, _role, style in states:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({
					"doctype": "Workflow State", "workflow_state_name": state, "style": style,
				}).insert(ignore_permissions=True)

		actions = ["Send for BOM", "Confirm BOM", "Reject BOM",
		           "Validate Stock", "Submit Plan", "Reopen"]
		for action in actions:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({
					"doctype": "Workflow Action Master", "workflow_action_name": action,
				}).insert(ignore_permissions=True)

		# (from_state, action, next_state, allowed role)
		transitions = [
			("Draft",                   "Send for BOM",      "BOM Validation",          "CS Team"),
			("BOM Validation",          "Confirm BOM",       "Supply Chain Validation", "BOM Team"),
			("BOM Validation",          "Reject BOM",        "Rejected",                "BOM Team"),
			("Supply Chain Validation", "Validate Stock",    "Approved",                "Supply Chain"),
			("Approved",                "Submit Plan",       "Submitted",               "Manufacturing User"),
			("Rejected",                "Reopen",            "Draft",                   "CS Team"),
		]
		wf = (frappe.get_doc("Workflow", WORKFLOW_NAME)
		      if frappe.db.exists("Workflow", WORKFLOW_NAME) else frappe.new_doc("Workflow"))
		wf.workflow_name = WORKFLOW_NAME
		wf.document_type = "Production Plan"
		wf.workflow_state_field = "workflow_state"
		wf.is_active = 1
		wf.send_email_alert = 0
		wf.override_status = 0
		wf.set("states", [])
		wf.set("transitions", [])
		for state, ds, role, _style in states:
			wf.append("states", {"state": state, "doc_status": ds, "allow_edit": role})
		for frm_state, action, to_state, role in transitions:
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": role, "allow_self_approval": 1,
			})
			# System Manager can drive any transition (admin / recovery).
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": "System Manager", "allow_self_approval": 1,
			})
		wf.save(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: ensure workflow failed",
			message=frappe.get_traceback(),
		)


def _migrate_artwork_approval_plans_to_supply_chain():
	"""Do not strand plans after artwork becomes an independent FG validation."""
	try:
		if not frappe.db.table_exists("Production Plan"):
			return
		frappe.db.set_value(
			"Production Plan",
			{"workflow_state": "Artwork Approval", "docstatus": 0, "custom_ticket_type": ["!=", ""]},
			"workflow_state", "Supply Chain Validation", update_modified=False,
		)
		frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: migrate artwork-approval plans failed",
			message=frappe.get_traceback(),
		)


QUOTATION_WORKFLOW_NAME = "Savinda Quotation Approval"
SO_NPD_WORKFLOW_NAME = "Sales Order NPD Approval"


def _ensure_quotation_workflow():
	"""Seed the Savinda Quotation approval Workflow (idempotent, non-destructive).

	Conditional on profit margin: >= 10% can be submitted directly; < 10% must go through
	a Quotation Approver. An existing Workflow of this name is left untouched."""
	if not frappe.db.table_exists("Workflow"):
		return
	if _existing_workflow(QUOTATION_WORKFLOW_NAME, "Savinda Quotation"):
		return
	try:
		# (state, doc_status, owning role, style)
		states = [
			("Draft",            "0", "Sales User",         ""),
			("Pending Approval", "0", "Quotation Approver", "Warning"),
			("Approved",         "1", "Sales User",         "Success"),
			("Rejected",         "0", "Sales User",         "Danger"),
		]
		for state, _ds, _role, style in states:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({
					"doctype": "Workflow State", "workflow_state_name": state, "style": style,
				}).insert(ignore_permissions=True)

		actions = ["Submit Quotation", "Send for Approval", "Approve Quotation",
		           "Reject Quotation", "Reopen Quotation"]
		for action in actions:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({
					"doctype": "Workflow Action Master", "workflow_action_name": action,
				}).insert(ignore_permissions=True)

		if frappe.db.exists("Workflow", QUOTATION_WORKFLOW_NAME):
			return

		# (from_state, action, next_state, allowed role, condition)
		HIGH = "(doc.profit_margin or 0) >= 10"
		LOW  = "(doc.profit_margin or 0) < 10"
		transitions = [
			# Healthy margin (>=10%) — submit directly, no approval.
			("Draft",            "Submit Quotation",  "Approved",         "Sales User",         HIGH),
			# Low margin (<10%) — must be approved.
			("Draft",            "Send for Approval", "Pending Approval", "Sales User",         LOW),
			("Pending Approval", "Approve Quotation", "Approved",         "Quotation Approver", ""),
			("Pending Approval", "Reject Quotation",  "Rejected",         "Quotation Approver", ""),
			("Rejected",         "Reopen Quotation",  "Draft",            "Sales User",         ""),
		]
		wf = frappe.new_doc("Workflow")
		wf.workflow_name = QUOTATION_WORKFLOW_NAME
		wf.document_type = "Savinda Quotation"
		wf.workflow_state_field = "workflow_state"
		wf.is_active = 1
		wf.send_email_alert = 0
		wf.override_status = 0
		for state, ds, role, _style in states:
			wf.append("states", {"state": state, "doc_status": ds, "allow_edit": role})
		for frm_state, action, to_state, role, cond in transitions:
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": role, "condition": cond, "allow_self_approval": 1,
			})
			# System Manager can drive any transition (admin / recovery).
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": "System Manager", "condition": cond, "allow_self_approval": 1,
			})
		wf.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: ensure quotation workflow failed",
			message=frappe.get_traceback(),
		)


def _ensure_sales_order_npd_workflow():
	"""Seed the Sales Order NPD approval Workflow (idempotent, non-destructive).

	An NPD-type Sales Order (custom_order_type == "NPD") must be approved by an NPD Approver
	before it is submitted / used for production. A regular Sales Order keeps its one-click
	Submit (a conditional transition). An existing Workflow of this name is left untouched."""
	if not frappe.db.table_exists("Workflow"):
		return
	if _existing_workflow(SO_NPD_WORKFLOW_NAME, "Sales Order"):
		return
	try:
		# (state, doc_status, owning role, style)
		states = [
			("Draft",            "0", "Sales User",   ""),
			("Pending Approval", "0", "NPD Approver", "Warning"),
			("Approved",         "1", "Sales User",   "Success"),
			("Rejected",         "0", "Sales User",   "Danger"),
		]
		for state, _ds, _role, style in states:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({
					"doctype": "Workflow State", "workflow_state_name": state, "style": style,
				}).insert(ignore_permissions=True)

		actions = ["Submit", "Send for NPD Approval", "Approve NPD", "Reject NPD", "Reopen"]
		for action in actions:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({
					"doctype": "Workflow Action Master", "workflow_action_name": action,
				}).insert(ignore_permissions=True)

		if frappe.db.exists("Workflow", SO_NPD_WORKFLOW_NAME):
			return

		REG = 'doc.custom_order_type != "NPD"'
		NPD = 'doc.custom_order_type == "NPD"'
		# (from_state, action, next_state, allowed role, condition)
		transitions = [
			# Regular Sales Order — submit directly (unchanged one-click flow).
			("Draft",            "Submit",                 "Approved",         "Sales User",   REG),
			# NPD — needs approval before it can be submitted / used for production.
			("Draft",            "Send for NPD Approval",  "Pending Approval", "Sales User",   NPD),
			("Pending Approval", "Approve NPD",            "Approved",         "NPD Approver", ""),
			("Pending Approval", "Reject NPD",             "Rejected",         "NPD Approver", ""),
			("Rejected",         "Reopen",                 "Draft",            "Sales User",   ""),
		]
		wf = frappe.new_doc("Workflow")
		wf.workflow_name = SO_NPD_WORKFLOW_NAME
		wf.document_type = "Sales Order"
		wf.workflow_state_field = "workflow_state"
		wf.is_active = 1
		wf.send_email_alert = 0
		wf.override_status = 0
		for state, ds, role, _style in states:
			wf.append("states", {"state": state, "doc_status": ds, "allow_edit": role})
		for frm_state, action, to_state, role, cond in transitions:
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": role, "condition": cond, "allow_self_approval": 1,
			})
			# System Manager can drive any transition (admin / recovery).
			wf.append("transitions", {
				"state": frm_state, "action": action, "next_state": to_state,
				"allowed": "System Manager", "condition": cond, "allow_self_approval": 1,
			})
		wf.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: ensure sales order NPD workflow failed",
			message=frappe.get_traceback(),
		)

NPD_REQUEST_WORKFLOW_NAME = "NPD Request Approval"


def _ensure_npd_request_workflow():
	"""Seed the NPD Request approval Workflow — ISOLATED on the NPD Request doctype (no native
	ERPNext document is governed). Draft -> Pending NPD Approval -> Approved (submits) / Rejected.
	Existing site workflows are left untouched."""
	if not frappe.db.table_exists("Workflow"):
		return
	if _existing_workflow(NPD_REQUEST_WORKFLOW_NAME, "NPD Request"):
		return
	try:
		states = [
			("Draft",                "0", "CS Team",      ""),
			("Pending NPD Approval", "0", "CS Team",      "Warning"),
			("Approved",             "1", "NPD Approver", "Success"),
			("Rejected",             "0", "CS Team",      "Danger"),
		]
		for state, _ds, _role, style in states:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state, "style": style}).insert(ignore_permissions=True)
		for action in ["Send for NPD Approval", "Approve NPD", "Reject NPD", "Reopen"]:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(ignore_permissions=True)
		transitions = [
			("Draft",                "Send for NPD Approval", "Pending NPD Approval", "CS Team"),
			("Pending NPD Approval", "Approve NPD",           "Approved",             "NPD Approver"),
			("Pending NPD Approval", "Reject NPD",            "Rejected",             "NPD Approver"),
			("Rejected",             "Reopen",                "Draft",                "CS Team"),
		]
		wf = (frappe.get_doc("Workflow", NPD_REQUEST_WORKFLOW_NAME)
		      if frappe.db.exists("Workflow", NPD_REQUEST_WORKFLOW_NAME) else frappe.new_doc("Workflow"))
		wf.workflow_name = NPD_REQUEST_WORKFLOW_NAME
		wf.document_type = "NPD Request"
		wf.workflow_state_field = "workflow_state"
		wf.is_active = 1
		wf.send_email_alert = 0
		wf.override_status = 0
		wf.set("states", [])
		wf.set("transitions", [])
		for state, ds, role, _style in states:
			wf.append("states", {"state": state, "doc_status": ds, "allow_edit": role})
		for frm_state, action, to_state, role in transitions:
			wf.append("transitions", {"state": frm_state, "action": action, "next_state": to_state, "allowed": role, "allow_self_approval": 1})
			wf.append("transitions", {"state": frm_state, "action": action, "next_state": to_state, "allowed": "System Manager", "allow_self_approval": 1})
		wf.save(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="pricing_calculator: ensure NPD Request workflow failed", message=frappe.get_traceback())


PACKING_WORKFLOW_NAME = "Packing Approval"


def _ensure_packing_workflow():
	"""Packing: prepare -> locked pending approval -> approve/submit or return to edit."""
	if not frappe.db.table_exists("Workflow"):
		return
	if _existing_workflow(PACKING_WORKFLOW_NAME, "Packing"):
		return
	try:
		states = [
			("Packing Draft", "0", "Stock User", ""),
			# System Manager only: it is locked for the preparer and approver while
			# they make the workflow decision (admin recovery remains possible).
			("Pending Packing Approval", "0", "System Manager", "Warning"),
			("Packing Approved", "1", "Stock Manager", "Success"),
		]
		for state, _ds, _role, style in states:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state, "style": style}).insert(ignore_permissions=True)
		for action in ["Send for Packing Approval", "Approve Packing", "Reject & Reopen Packing"]:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(ignore_permissions=True)
		transitions = [
			("Packing Draft", "Send for Packing Approval", "Pending Packing Approval", "Stock User"),
			("Pending Packing Approval", "Approve Packing", "Packing Approved", "Stock Manager"),
			("Pending Packing Approval", "Reject & Reopen Packing", "Packing Draft", "Stock Manager"),
		]
		wf = (frappe.get_doc("Workflow", PACKING_WORKFLOW_NAME)
		      if frappe.db.exists("Workflow", PACKING_WORKFLOW_NAME) else frappe.new_doc("Workflow"))
		wf.workflow_name = PACKING_WORKFLOW_NAME
		wf.document_type = "Packing"
		wf.workflow_state_field = "workflow_state"
		wf.is_active = 1
		wf.send_email_alert = 0
		wf.override_status = 0
		wf.set("states", [])
		wf.set("transitions", [])
		for state, ds, role, _style in states:
			wf.append("states", {"state": state, "doc_status": ds, "allow_edit": role})
		for frm_state, action, to_state, role in transitions:
			wf.append("transitions", {"state": frm_state, "action": action, "next_state": to_state, "allowed": role, "allow_self_approval": 1})
			wf.append("transitions", {"state": frm_state, "action": action, "next_state": to_state, "allowed": "System Manager", "allow_self_approval": 1})
		wf.save(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="pricing_calculator: ensure Packing workflow failed", message=frappe.get_traceback())


def _retire_sales_order_npd_workflow():
	"""Deactivate the superseded Sales Order NPD approval workflow so Sales Orders return to the
	normal one-click submit (NPD is now handled by the NPD Request sample flow)."""
	try:
		if frappe.db.exists("Workflow", SO_NPD_WORKFLOW_NAME):
			if frappe.db.get_value("Workflow", SO_NPD_WORKFLOW_NAME, "is_active"):
				frappe.db.set_value("Workflow", SO_NPD_WORKFLOW_NAME, "is_active", 0)
				frappe.db.commit()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "pricing_calculator: retire SO NPD workflow failed")


def _custom_field_definitions():
	"""Schema owned by this app; shared by installation, upgrades and verification."""
	from nxtgen_savinda_pricing_calculator.api.gang_printing import allocation_fields
	return {
		"Production Planning Item": allocation_fields("bom_no"),
		"Flexo Production Planning Item": allocation_fields("bom_no"),
		"Gift Box Types": [{'fieldname': 'custom_quantity_type', 'label': 'Quantity Type', 'fieldtype': 'Select', 'options': '\nExact\nRange', 'insert_after': 'quantity', 'read_only': 0}, {'fieldname': 'custom_min_qty', 'label': 'Requested Minimum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_quantity_type', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}, {'fieldname': 'custom_max_qty', 'label': 'Requested Maximum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_min_qty', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}] + [
			{"fieldname": "custom_no_of_colors", "label": "No. of Colors", "fieldtype": "Int", "insert_after": "quantity", "in_list_view": 1, "non_negative": 1, "description": "0 means unprinted."},
		],
		'Opportunity': [{'fieldname': 'custom_quantity_type', 'label': 'Quantity Type', 'fieldtype': 'Select', 'options': '\nExact\nRange', 'insert_after': 'custom_item_qty', 'read_only': 0}, {'fieldname': 'custom_min_qty', 'label': 'Requested Minimum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_quantity_type', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}, {'fieldname': 'custom_max_qty', 'label': 'Requested Maximum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_min_qty', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}],
		'Breakdown Details': [{'fieldname': 'custom_quantity_type', 'label': 'Quantity Type', 'fieldtype': 'Select', 'options': '\nExact\nRange', 'insert_after': 'qty', 'read_only': 0}, {'fieldname': 'custom_min_qty', 'label': 'Requested Minimum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_quantity_type', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}, {'fieldname': 'custom_max_qty', 'label': 'Requested Maximum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_min_qty', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}],
		'Page Types': [{'fieldname': 'custom_quantity_type', 'label': 'Quantity Type', 'fieldtype': 'Select', 'options': '\nExact\nRange', 'insert_after': 'no_of_pages', 'read_only': 0}, {'fieldname': 'custom_min_qty', 'label': 'Requested Minimum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_quantity_type', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}, {'fieldname': 'custom_max_qty', 'label': 'Requested Maximum Qty', 'fieldtype': 'Float', 'insert_after': 'custom_min_qty', 'depends_on': "eval:doc.custom_quantity_type=='Range'", 'read_only': 0}],
		"Stock Entry": [
			{"fieldname": "custom_npd_request", "label": "NPD Request", "fieldtype": "Link", "options": "NPD Request", "insert_after": "work_order", "read_only": 1, "no_copy": 1, "in_standard_filter": 1},
		],
		"Work Order": [
			{"fieldname": "custom_is_npd", "label": "Is NPD Work Order", "fieldtype": "Check", "default": "0", "insert_after": "production_item", "read_only": 1, "no_copy": 1, "in_standard_filter": 1},
			{"fieldname": "custom_npd_request", "label": "NPD Request", "fieldtype": "Link", "options": "NPD Request", "insert_after": "custom_is_npd", "read_only": 1, "no_copy": 1, "depends_on": "eval:doc.custom_is_npd", "in_standard_filter": 1},
		],
			# Traceability for the qty-tier Pricing Rules auto-generated on FG creation, so they
			# can be found / refreshed / cleaned up without touching hand-made rules.
			"Pricing Rule": [
				{"fieldname": "custom_auto_section", "label": "Auto-Pricing (Savinda)", "fieldtype": "Section Break", "insert_after": "naming_series", "collapsible": 1},
				{"fieldname": "custom_auto_generated", "label": "Auto-generated (qty pricing)", "fieldtype": "Check", "insert_after": "custom_auto_section", "read_only": 1},
				{"fieldname": "custom_source_fg", "label": "Source FG Item", "fieldtype": "Link", "options": "Item", "insert_after": "custom_auto_generated", "read_only": 1},
				{"fieldname": "custom_cost_item", "label": "Source Cost Item", "fieldtype": "Link", "options": "cost Item", "insert_after": "custom_source_fg", "read_only": 1},
			],
			"Item": [
				{"fieldname": "custom_fg_approval_required", "label": "Pricing FG Approval Required", "fieldtype": "Check", "default": "0", "read_only": 1, "hidden": 1, "no_copy": 1},
				{
					"fieldname":    "customer_ref",
					"label":        "Customer Reference Code",
					"fieldtype":    "Data",
					"insert_after": "item_name",
					"description":  "Customer's own code for this item (per FG variant). Used in BOM creation.",
				},
				{
					"fieldname":    "custom_cost_item",
					"label":        "Cost Item",
					"fieldtype":    "Link",
					"options":      "cost Item",
					"insert_after": "customer_ref",
					"description":  "Linked Cost Item — keeps this FG connected to its calculation breakdown for BOM creation. All variants of one product share the same Cost Item.",
				},
				{
					"fieldname":    "custom_product_library",
					"label":        "Product Library",
					"fieldtype":    "Link",
					"options":      "Product Library",
					"insert_after": "custom_cost_item",
					"description":  "Product-library record holding this FG's technical + reference data.",
				},
				{
					"fieldname":    "custom_variant_type",
					"label":        "Variant Type",
					"fieldtype":    "Data",
					"insert_after": "over_billing_allowance",
				},
				{
					"fieldname":    "custom_variant_value",
					"label":        "Variant Value",
					"fieldtype":    "Data",
					"insert_after": "custom_variant_type",
					
				},
				{
					"fieldname": "custom_inquery_item",
					"label": "Inquery Item",
					"fieldtype": "Link",
					"options": "Boards and Papers",
					"insert_after": "Boards and Papers",
					"description":  "Generic material name shown to the customer on the quotation instead of the real material.",
					"depends_on": "eval:doc.item_group=='Boards & Papers'",
				},
			],
			"Delivery Note Item": [
				{
					"fieldname":    "custom_packing",
					"label":        "Packing",
					"fieldtype":    "Link",
					"options":      "Packing",
					"insert_after": "against_sales_order",
					"read_only":    1,
					"description":  "Packing record delivered on this line (set by 'Get from Packing').",
				},
			],
			"Material Request Plan Item": [
				{
					"fieldname":    "custom_wastage_qty",
					"label":        "Wastage Qty",
					"fieldtype":    "Float",
					"insert_after": "quantity",
					"read_only":    1,
					"description":  "Wastage portion included in Quantity (added at production planning). Kept separate for print formats.",
				},
			],
			# Department follows the commercial order through planning and purchasing, so
			# Supply Chain can identify which department owns each request.
			"Material Request": [
				{
					"fieldname": "custom_department",
					"label": "Department",
					"fieldtype": "Link",
					"options": "Department",
					"insert_after": "company",
					"in_standard_filter": 1,
				},
			],
			# Packing details carried from the Cost Sheet flow; editable on the SO per PO.
			"Sales Order": [
				{"fieldname": "custom_savinda_quotation", "label": "Savinda Quotation", "fieldtype": "Link", "options": "Savinda Quotation", "insert_after": "customer"},
				{
			"fieldname": "custom_order_type",
			"label": "Order Type",
			"fieldtype": "Select",
			"options": "Sales Order\nNPD",
			"default": "Sales Order",
			"insert_after": "customer",
			"in_standard_filter": 1,
			"description": "NPD orders require approval (Sales Order NPD Approval workflow) before production.",
			},
				{
			"fieldname": "workflow_state",
			"label": "Workflow State",
			"fieldtype": "Link",
			"options": "Workflow State",
			"insert_after": "custom_order_type",
			"read_only": 1,
			"no_copy": 1,
			"in_standard_filter": 1,
			},
				{
			"fieldname": "custom_sales_person",
			"fieldtype": "Link",
			"insert_after": "delivery_date",
			"label": "Sales Person",
			"options": "Employee",
			},
			{
			"fieldname": "custom_cs_person",
			"fieldtype": "Link",
			"insert_after": "po_date",
			"label": "CS Person",
			"options": "Employee",
			},
			{
			"fieldname": "custom_department",
			"label": "Department",
			"fieldtype": "Link",
			"options": "Department",
			"insert_after": "custom_cs_person",
			"in_standard_filter": 1,
			},
			],
			"Sales Order Item": [
                {"fieldname": "custom_savinda_quotation_item", "label": "Savinda Quotation Row", "fieldtype": "Data", "read_only": 1, "hidden": 1},
				{"fieldname": "custom_gang_id", "label": "Gang ID", "fieldtype": "Data", "insert_after": "item_name", "in_list_view": 1, "allow_on_submit": 1, "description": "Optional print-run grouping used to filter available items when creating Production Plans."},
				{
					"fieldname":    "custom_packing_type",
					"label":        "Packing Type",
					"fieldtype":    "Link",
					"options":      "UOM",
					"insert_after": "item_name",
				},
				{
					"fieldname":    "custom_winding_direction",
					"label":        "Winding Direction",
					"fieldtype":    "Link",
					"options":      "Winding Direction",
					"insert_after": "custom_packing_type",
				},
				{
					"fieldname":    "custom_is_printed",
					"label":        "Is Printed",
					"fieldtype":    "Select",
					"options":      "\nYes\nNo",
					"insert_after": "custom_winding_direction",
				},
				{
					"fieldname":    "custom_pcs_per_role",
					"label":        "PCS per Role/Sheet",
					"fieldtype":    "Int",
					"insert_after": "custom_is_printed",
				},
				{
					"fieldname":    "custom_up",
					"label":        "UP",
					"fieldtype":    "Int",
					"insert_after": "custom_pcs_per_role",
				},
				{
				"fieldname": "custom_section_break_otbvs",
				"fieldtype": "Section Break",
				"insert_after": "item_name",
				"label": "",
				"options": None,
				},
				{
				"fieldname": "custom_order_no",
				"fieldtype": "Data",
				"insert_after": "custom_section_break_otbvs",
				"label": "Order No.",
				"options": None,
				},
				{
				"fieldname": "custom_packing_date",
				"fieldtype": "Date",
				"insert_after": "custom_order_no",
				"label": "Packing Date",
				"options": None,
			},
			{
			"fieldname": "custom_column_break_qntrh",
			"fieldtype": "Column Break",
			"insert_after": "custom_packing_date",
			"label": "",
			"options": None,
			},
			{
			"fieldname": "custom_product_code",
			"fieldtype": "Data",
			"insert_after": "custom_column_break_qntrh",
			"label": "Product Code",
			"options": None,
			},
			{
			"fieldname": "custom_expiry_date",
			"fieldtype": "Date",
			"insert_after": "custom_product_code",
			"label": "Expiry Date",
			"options": None,
			},
			{
			"fieldname": "custom_column_break_qglm6",
			"fieldtype": "Column Break",
			"insert_after": "custom_expiry_date",
			"label": "",
			"options": None,
			},
			{
			"fieldname": "custom_batch_no",
			"fieldtype": "Data",
			"insert_after": "custom_column_break_qglm6",
			"label": "Batch No.",
			"options": None,
			},
			{
			"fieldname": "custom_packing_info",
			"fieldtype": "Section Break",
			"insert_after": "custom_packing_type",
			"label": "Packing Info",
			"options": None,
			},
			{
			"fieldname": "custom_column_break_olqxn",
			"fieldtype": "Column Break",
			"insert_after": "custom_pcs_per_role",
			"label": "",
			"options": None,
			},
			{
			"fieldname": "custom_column_break_vtojh",
			"fieldtype": "Column Break",
			"insert_after": "custom_winding_direction",
			"label": "",
			"options": None,
			},
			{
			"fieldname": "custom_column_break_eqzwg",
			"fieldtype": "Column Break",
			"insert_after": "custom_up",
			"label": "",
			"options": None,
			},
					],
			# Customer-facing common/marketing name for the material (hides the real item).
			"Boards and Papers": [
				{
					"fieldname":    "common_name",
					"label":        "Common Name (Customer-facing)",
					"fieldtype":    "Data",
					"insert_after": "item",
					"description":  "Generic material name shown to the customer on the quotation instead of the real material.",
				},
			],
			# Job Ticket header/print + workflow data on the Production Plan.
			# BOM: costing/planning variables copied from the Calculation Breakdown at BOM-build time,
			# so the Production Plan can compute sheet counts without re-resolving the calculation.
			"BOM": [
				*allocation_fields("custom_bom_remark", bom=True),
				{"fieldname": "custom_calc_section", "label": "Calculation Details", "fieldtype": "Section Break", "insert_after": "items", "collapsible": 1, "description": "Costing/planning variables from the Calculation Breakdown (No. of Ups, Colors, Cuts, sheet sizes) — used to compute sheet counts in the Production Plan."},
				{"fieldname": "custom_calculation_breakdown", "label": "Calculation Breakdown", "fieldtype": "Link", "options": "Calculation Breakdown", "insert_after": "custom_calc_section", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_pricing_type", "label": "Pricing Type", "fieldtype": "Data", "insert_after": "custom_calculation_breakdown", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_base_material", "label": "Base Material", "fieldtype": "Link", "options": "Item", "insert_after": "custom_pricing_type", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_no_of_colors", "label": "No. of Colors", "fieldtype": "Int", "insert_after": "custom_base_material", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_no_of_ups", "label": "No. of Ups", "fieldtype": "Int", "insert_after": "custom_no_of_colors", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_calc_col1", "fieldtype": "Column Break", "insert_after": "custom_no_of_ups"},
				{"fieldname": "custom_no_of_cuts", "label": "No. of Cuts", "fieldtype": "Int", "insert_after": "custom_calc_col1", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_cut_sheet_ups", "label": "Cut Sheet Ups", "fieldtype": "Int", "insert_after": "custom_no_of_cuts", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_base_item_qty", "label": "Base Qty (costed)", "fieldtype": "Float", "insert_after": "custom_cut_sheet_ups", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_calc_col2", "fieldtype": "Column Break", "insert_after": "custom_base_item_qty"},
				{"fieldname": "custom_full_sheet_size", "label": "Full Sheet Size", "fieldtype": "Data", "insert_after": "custom_calc_col2", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type!='Flexo'"},
				{"fieldname": "custom_cut_sheet_size", "label": "Cut Sheet Size", "fieldtype": "Data", "insert_after": "custom_full_sheet_size", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type!='Flexo'"},
				{"fieldname": "custom_cut_sheet_size_2", "label": "Cut Sheet Size 2", "fieldtype": "Data", "insert_after": "custom_cut_sheet_size", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type!='Flexo'"},
				{"fieldname": "custom_carton_size", "label": "Product / Carton Size", "fieldtype": "Data", "insert_after": "custom_cut_sheet_size_2", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_reel_width_mm", "label": "Reel Width (mm)", "fieldtype": "Float", "insert_after": "custom_carton_size", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_reel_length_m", "label": "Reel Length (m)", "fieldtype": "Float", "insert_after": "custom_reel_width_mm", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_product_width_mm", "label": "Product Width (mm)", "fieldtype": "Float", "insert_after": "custom_reel_length_m", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_product_length_mm", "label": "Product Length (mm)", "fieldtype": "Float", "insert_after": "custom_product_width_mm", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_flexo_repeat_count", "label": "Repeat Count (Qty / Ups)", "fieldtype": "Float", "insert_after": "custom_product_length_mm", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_required_reel_length_m", "label": "Required Reel Length incl. Wastage (m)", "fieldtype": "Float", "insert_after": "custom_flexo_repeat_count", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_length_per_repeat_m", "label": "Length per Repeat (m)", "fieldtype": "Float", "precision": "9", "insert_after": "custom_required_reel_length_m", "read_only": 1, "allow_on_submit": 1, "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				# BOM remark entered on the costing form (Cost Sheet item) and copied here + to the
				# Product Library, so it prints on the Job Ticket / planning list.
				{"fieldname": "custom_bom_remark", "label": "BOM Remark", "fieldtype": "Small Text", "insert_after": "custom_length_per_repeat_m", "allow_on_submit": 1},
			],
			"Production Plan": [
				{"fieldname": "custom_ticket_section", "label": "Job Ticket", "fieldtype": "Section Break", "insert_after": "naming_series"},
				{"fieldname": "custom_ticket_type", "label": "Ticket Type", "fieldtype": "Select", "options": "Job\nNPD", "insert_after": "custom_ticket_section", "in_standard_filter": 1},
				{"fieldname": "custom_pricing_type", "label": "Pricing Type", "fieldtype": "Select", "options": "Offset\nFlexo", "insert_after": "custom_ticket_type", "in_standard_filter": 1},
				{"fieldname": "custom_npd_request", "label": "NPD Request", "fieldtype": "Link", "options": "NPD Request", "insert_after": "custom_pricing_type"},
				{"fieldname": "custom_sales_order", "label": "Source Sales Order", "fieldtype": "Link", "options": "Sales Order", "insert_after": "custom_npd_request", "read_only": 1},
				{"fieldname": "custom_department", "label": "Department", "fieldtype": "Link", "options": "Department", "insert_after": "custom_sales_order", "read_only": 1, "in_standard_filter": 1},
				{"fieldname": "workflow_state", "label": "Workflow State", "fieldtype": "Link", "options": "Workflow State", "insert_after": "custom_department", "read_only": 1, "allow_on_submit": 1, "in_standard_filter": 1, "no_copy": 1},
				{"fieldname": "custom_bom_confirmed", "label": "BOM Confirmed", "fieldtype": "Check", "insert_after": "workflow_state", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_stock_validated", "label": "Stock Validated", "fieldtype": "Check", "insert_after": "custom_bom_confirmed", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_needs_bom", "label": "Has Items Pending BOM", "fieldtype": "Check", "insert_after": "custom_stock_validated", "read_only": 1, "allow_on_submit": 1, "description": "Some fetched items have no BOM yet — sent to the BOM team. Use 'Open BOM Builder' then 'Sync BOMs'."},
				{"fieldname": "custom_ticket_col1", "fieldtype": "Column Break", "insert_after": "custom_needs_bom"},
				{"fieldname": "custom_customer", "label": "Customer", "fieldtype": "Link", "options": "Customer", "insert_after": "custom_ticket_col1"},
				{"fieldname": "custom_customer_name", "label": "Customer Name", "fieldtype": "Data", "insert_after": "custom_customer"},
				{"fieldname": "custom_job_title", "label": "Job Title", "fieldtype": "Data", "insert_after": "custom_customer_name"},
				{"fieldname": "custom_po_no", "label": "PO No", "fieldtype": "Data", "insert_after": "custom_job_title"},
				{"fieldname": "custom_req_date", "label": "Required Date", "fieldtype": "Date", "insert_after": "custom_po_no", "description": "Required before final approval or submission. Sets Expected Date on the job-ticket and planning item lines."},
				{"fieldname": "custom_quote_no", "label": "Quote No", "fieldtype": "Data", "insert_after": "custom_req_date"},
				# Planning list attributes (user-set): New / Repeat job, and the callout flag.
				{"fieldname": "custom_repeat_or_new", "label": "Repeat / New", "fieldtype": "Select", "options": "\nNew\nRepeat\nRepeat w/c", "insert_after": "custom_quote_no", "in_standard_filter": 1, "allow_on_submit": 1, "hidden": 0},
				{"fieldname": "custom_is_callout", "label": "Callout", "fieldtype": "Check", "insert_after": "custom_repeat_or_new", "allow_on_submit": 1, "hidden": 0},
				{"fieldname": "custom_ticket_sec2", "label": "Specifications", "fieldtype": "Section Break", "insert_after": "custom_is_callout"},
				{"fieldname": "custom_job_board", "label": "Job Board", "fieldtype": "Data", "insert_after": "custom_ticket_sec2"},
				{"fieldname": "custom_material", "label": "Material", "fieldtype": "Data", "insert_after": "custom_job_board"},
				{"fieldname": "custom_colors", "label": "Colors", "fieldtype": "Int", "insert_after": "custom_material"},
				{"fieldname": "custom_art_no", "label": "Artwork No", "fieldtype": "Data", "insert_after": "custom_colors"},
				{"fieldname": "custom_art_version", "label": "Artwork Version", "fieldtype": "Data", "insert_after": "custom_art_no"},
				{"fieldname": "custom_color_ref", "label": "Color Reference", "fieldtype": "Data", "insert_after": "custom_art_version"},
				{"fieldname": "custom_ticket_col2", "fieldtype": "Column Break", "insert_after": "custom_color_ref"},
				{"fieldname": "custom_workstation", "label": "Workstation / Machine", "fieldtype": "Link", "options": "Workstation", "insert_after": "custom_ticket_col2"},
				{"fieldname": "custom_packing_type", "label": "Packing Type", "fieldtype": "Select", "options": "\nSheet\nReel", "insert_after": "custom_workstation", "depends_on": "eval:doc.custom_pricing_type=='Flexo'", "description": "Required before submitting a Flexo Production Plan."},
				{"fieldname": "custom_winding_direction", "label": "Win. Direction", "fieldtype": "Link", "options": "Winding Direction", "insert_after": "custom_packing_type", "depends_on": "eval:doc.custom_pricing_type=='Flexo' && doc.custom_packing_type=='Reel'"},
				{"fieldname": "custom_winding_guide", "label": "View Winding Directions", "fieldtype": "Button", "insert_after": "custom_winding_direction", "depends_on": "eval:doc.custom_pricing_type=='Flexo' && doc.custom_packing_type=='Reel'"},
				{"fieldname": "custom_pcs_per_roll", "label": "Pcs per Roll", "fieldtype": "Int", "insert_after": "custom_winding_guide", "depends_on": "eval:doc.custom_pricing_type=='Flexo' && doc.custom_packing_type=='Reel'"},
				{"fieldname": "custom_core_size", "label": "Core Size", "fieldtype": "Data", "insert_after": "custom_pcs_per_roll", "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_printing_machine", "label": "Printing Machine (Legacy)", "fieldtype": "Data", "insert_after": "custom_core_size", "hidden": 1},
				{"fieldname": "custom_finishings", "label": "Finishings", "fieldtype": "Small Text", "insert_after": "custom_printing_machine"},
				{"fieldname": "custom_remarks", "label": "Remarks", "fieldtype": "Small Text", "insert_after": "custom_finishings"},
				# Full job-ticket line list (ALL fetched FGs, incl. those without a BOM yet).
				# po_items holds only the BOM-ready subset (ERPNext requires bom_no there).
				{"fieldname": "custom_items_section", "label": "Job Ticket Items", "fieldtype": "Section Break", "insert_after": "custom_remarks"},
				{"fieldname": "custom_ticket_items", "label": "Items", "fieldtype": "Table", "options": "Job Ticket Item", "insert_after": "custom_items_section"},
				# Manufacturing planning FG lines (print data) — populated by "Get Finished
				# Goods for Manufacture". Offset shows sheet qty/cuts/ups/wastage; Flexo ups/cuts.
				{"fieldname": "custom_offset_planning_sec", "label": "Manufacturing Planning (Offset)", "fieldtype": "Section Break", "insert_after": "custom_ticket_items", "depends_on": "eval:doc.custom_pricing_type=='Offset'"},
				{"fieldname": "custom_offset_planning", "label": "Offset Planning", "fieldtype": "Table", "options": "Production Planning Item", "insert_after": "custom_offset_planning_sec"},
				{"fieldname": "custom_flexo_planning_sec", "label": "Manufacturing Planning (Flexo)", "fieldtype": "Section Break", "insert_after": "custom_offset_planning", "depends_on": "eval:doc.custom_pricing_type=='Flexo'"},
				{"fieldname": "custom_flexo_planning", "label": "Flexo Planning", "fieldtype": "Table", "options": "Flexo Production Planning Item", "insert_after": "custom_flexo_planning_sec"},
				{"fieldname": "custom_tolerance_materials_sec", "label": "Tolerance Materials", "fieldtype": "Section Break", "insert_after": "custom_flexo_planning", "description": "Optional extra materials required for the tolerance production quantity."},
				{"fieldname": "custom_tolerance_materials", "label": "Tolerance Materials", "fieldtype": "Table", "options": "Production Plan Tolerance Material", "insert_after": "custom_tolerance_materials_sec"},
				# Artwork + approval stamps (allow_on_submit so the workflow can fill them post-submit)
				{"fieldname": "custom_appr_section", "label": "Ticket Approvals", "fieldtype": "Section Break", "insert_after": "custom_remarks", "collapsible": 1},
				{"fieldname": "custom_artwork_status", "label": "Artwork Status", "fieldtype": "Select", "options": "Pending\nApproved\nRejected", "default": "Pending", "insert_after": "custom_appr_section", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_artwork_remarks", "label": "Artwork Remarks", "fieldtype": "Small Text", "insert_after": "custom_artwork_status", "allow_on_submit": 1},
				# Carrier for the workflow-reject popup remark (client -> server). Never shown on the
				# form; the reject handler posts it to the timeline as a Comment, then clears it.
				{"fieldname": "custom_reject_remark", "label": "Reject Remark", "fieldtype": "Small Text", "insert_after": "custom_artwork_remarks", "hidden": 1, "no_copy": 1, "allow_on_submit": 1},
				{"fieldname": "custom_created_by", "label": "Created By", "fieldtype": "Data", "insert_after": "custom_artwork_remarks", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_created_on", "label": "Created On", "fieldtype": "Datetime", "insert_after": "custom_created_by", "read_only": 1, "allow_on_submit": 1},
				# Stamped when CS releases the job to planning (Draft -> BOM Validation).
				{"fieldname": "custom_cs_released_on", "label": "CS Released On", "fieldtype": "Datetime", "insert_after": "custom_created_on", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_artwork_by", "label": "Artwork Approved By", "fieldtype": "Data", "insert_after": "custom_cs_released_on", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_artwork_on", "label": "Artwork Approved On", "fieldtype": "Datetime", "insert_after": "custom_artwork_by", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_appr_col", "fieldtype": "Column Break", "insert_after": "custom_artwork_on"},
				{"fieldname": "custom_checked_by", "label": "Checked By (Supply Chain)", "fieldtype": "Data", "insert_after": "custom_appr_col", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_checked_on", "label": "Checked On", "fieldtype": "Datetime", "insert_after": "custom_checked_by", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_quoted_by", "label": "Quoted By", "fieldtype": "Data", "insert_after": "custom_checked_on", "allow_on_submit": 1},
				{"fieldname": "custom_quoted_on", "label": "Quoted On", "fieldtype": "Datetime", "insert_after": "custom_quoted_by", "allow_on_submit": 1},
				{"fieldname": "custom_bom_by", "label": "BOM By", "fieldtype": "Data", "insert_after": "custom_quoted_on", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_bom_on", "label": "BOM On", "fieldtype": "Datetime", "insert_after": "custom_bom_by", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_preprint_by", "label": "Pre-Print Validated By", "fieldtype": "Data", "insert_after": "custom_bom_on", "read_only": 1, "allow_on_submit": 1},
				{"fieldname": "custom_preprint_on", "label": "Pre-Print Validated On", "fieldtype": "Datetime", "insert_after": "custom_preprint_by", "read_only": 1, "allow_on_submit": 1},
				# Layout fields formerly created only through local Customize Form.
				{"fieldname": "custom_tab_3", "label": "More Details", "fieldtype": "Tab Break", "insert_after": "amended_from"},
				{"fieldname": "custom_manufacturing_planning_flexo", "label": "Manufacturing Planning (Flexo)", "fieldtype": "Section Break", "insert_after": "material_requests"},
			],
			# Per-line geometry for the Job Ticket print (mirrors Job Ticket Item).
			"Production Plan Item": [
				{"fieldname": "custom_product_code", "label": "Product Code", "fieldtype": "Data", "insert_after": "planned_qty"},
				{"fieldname": "custom_size", "label": "Size", "fieldtype": "Data", "insert_after": "custom_product_code"},
				{"fieldname": "custom_batch_no", "label": "Batch/Lot No", "fieldtype": "Data", "insert_after": "custom_size"},
				{"fieldname": "custom_pack_date", "label": "Pack Date", "fieldtype": "Date", "insert_after": "custom_batch_no"},
				{"fieldname": "custom_exp_date", "label": "Exp Date", "fieldtype": "Date", "insert_after": "custom_pack_date"},
				{"fieldname": "custom_full_sheets", "label": "Full Sheets", "fieldtype": "Float", "insert_after": "custom_exp_date"},
				{"fieldname": "custom_cut_sheets", "label": "Cut Sheets", "fieldtype": "Float", "insert_after": "custom_full_sheets"},
				{"fieldname": "custom_full_sheet_size", "label": "Full Sheet Size", "fieldtype": "Data", "insert_after": "custom_cut_sheets"},
				{"fieldname": "custom_cut_sheet_size", "label": "Cut Sheet Size", "fieldtype": "Data", "insert_after": "custom_full_sheet_size"},
				{"fieldname": "custom_cuts", "label": "Cuts", "fieldtype": "Int", "insert_after": "custom_cut_sheet_size"},
				{"fieldname": "custom_ups", "label": "Ups", "fieldtype": "Int", "insert_after": "custom_cuts"},
				{"fieldname": "custom_reel_length", "label": "Reel Length (m)", "fieldtype": "Float", "insert_after": "custom_ups"},
				{"fieldname": "custom_reel_width", "label": "Reel Width (mm)", "fieldtype": "Float", "insert_after": "custom_reel_length"},
				{"fieldname": "custom_reel_area", "label": "Reel Area (sq_m)", "fieldtype": "Float", "insert_after": "custom_reel_width"},
				{"fieldname": "custom_slit_width", "label": "Slit Width (mm)", "fieldtype": "Data", "insert_after": "custom_reel_area"},
				{"fieldname": "custom_repeat_teeth", "label": "Repeat Teeth", "fieldtype": "Data", "insert_after": "custom_slit_width"},
				{"fieldname": "custom_repeat_ups", "label": "Repeat Ups", "fieldtype": "Int", "insert_after": "custom_repeat_teeth"},
				{"fieldname": "custom_across_ups", "label": "Across Ups", "fieldtype": "Int", "insert_after": "custom_repeat_ups"},
				{"fieldname": "custom_across_gaps", "label": "Across Gaps", "fieldtype": "Int", "insert_after": "custom_across_ups"},
				{"fieldname": "custom_material_width", "label": "Across Material Width", "fieldtype": "Data", "insert_after": "custom_across_gaps"},
				{"fieldname": "custom_ups_per_reel", "label": "Ups per Reel", "fieldtype": "Int", "insert_after": "custom_material_width"},
				{"fieldname": "custom_labels_per_reel", "label": "Labels per Reel", "fieldtype": "Int", "insert_after": "custom_ups_per_reel"},
				# Planning-list line fields: colours drive Pass Count = ceil(colours/machine capacity).
				{"fieldname": "custom_no_of_colors", "label": "No. of Colors", "fieldtype": "Int", "insert_after": "custom_labels_per_reel"},
				{"fieldname": "custom_pass_count", "label": "Pass Count", "fieldtype": "Int", "insert_after": "custom_no_of_colors"},
				{"fieldname": "custom_finishings", "label": "Finishings", "fieldtype": "Small Text", "insert_after": "custom_pass_count"},
				# Extra base-material sheets allowed on top of Full Sheets when issuing/re-issuing to
				# production. WIP transfer limit for the base material = Full Sheets + Re-Issue Count.
				# allow_on_submit so it can be raised during production (Full Sheets stays locked).
				{"fieldname": "custom_reissue_count", "label": "Re-Issue Count", "fieldtype": "Float", "insert_after": "custom_finishings", "allow_on_submit": 1, "description": "Extra base-material sheets that may be issued/re-issued beyond Full Sheets. Material Transfer for Manufacture limit = Full Sheets + Re-Issue Count."},
			],
	}


def _ensure_custom_fields():
	"""Reconcile schema on existing sites too; never silently accept partial upgrades.

	Only the declared Custom Field definitions are updated. Document values, unrelated
	custom fields, master data and live print formats are not imported or replaced.
	"""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	definitions = _custom_field_definitions()
	create_custom_fields(definitions, ignore_validate=True, update=True)
	_verify_production_plan_fields(definitions)


def _verify_production_plan_fields(definitions=None):
	from frappe.model import no_value_fields, table_fields

	definitions = definitions or _custom_field_definitions()
	missing = []
	for doctype in ("Production Plan", "Production Plan Item"):
		frappe.clear_cache(doctype=doctype)
		meta = frappe.get_meta(doctype)
		for field in definitions[doctype]:
			if not meta.has_field(field["fieldname"]):
				missing.append(doctype + "." + field["fieldname"])
		# Repair an interrupted prior upgrade where Custom Field metadata exists
		# but the corresponding database columns were never synchronized.
		stored_fields = [field["fieldname"] for field in definitions[doctype]
			if field["fieldtype"] not in no_value_fields + table_fields]
		if any(not frappe.db.has_column(doctype, name) for name in stored_fields):
			frappe.db.updatedb(doctype)
			for name in stored_fields:
				if not frappe.db.has_column(doctype, name):
					missing.append(doctype + "." + name + " (database column)")
	if missing:
		frappe.throw("Pricing app custom-field upgrade is incomplete. Missing: " + ", ".join(missing))


def _ensure_item_group_tree():
	# ERPNext (which owns Item Group) may not be installed yet.
	if not frappe.db.table_exists("Item Group"):
		return

	# 1. Make sure the conventional root exists.
	if not frappe.db.exists("Item Group", ROOT_ITEM_GROUP):
		try:
			root = frappe.new_doc("Item Group")
			root.item_group_name = ROOT_ITEM_GROUP
			root.is_group = 1
			root.parent_item_group = ""
			root.flags.ignore_mandatory = True
			root.insert(ignore_permissions=True)
		except Exception:
			frappe.log_error(
				title="pricing_calculator: create root Item Group failed",
				message=frappe.get_traceback(),
			)

	# 2. Rebuild lft/rgt so parent lookups during data import succeed.
	try:
		rebuild_tree("Item Group", "parent_item_group")
		frappe.db.commit()
	except Exception:
		frappe.log_error(
			title="pricing_calculator: rebuild Item Group tree failed",
			message=frappe.get_traceback(),
		)


def _seed_install_only_fixtures():
	"""Create seed records from the app's fixtures/ dir — only the ones missing.

	Reads each JSON file and inserts records that do not already exist. Existing
	records (including any edited on the live site) are left untouched. This is
	deliberately NOT frappe's force-overwrite fixture import.
	"""
	import json

	fixtures_dir = frappe.get_app_path("nxtgen_savinda_pricing_calculator", "fixtures")
	results = {"created": 0, "already_exists": 0, "missing_table": [], "failed": []}
	for fname in INSTALL_ONLY_FIXTURES:
		path = os.path.join(fixtures_dir, fname)
		if not os.path.exists(path):
			continue
		try:
			with open(path, encoding="utf-8") as fh:
				records = json.load(fh)
		except Exception:
			frappe.log_error(
				title=f"pricing_calculator: read seed file failed ({fname})",
				message=frappe.get_traceback(),
			)
			continue
		if isinstance(records, dict):
			records = [records]
		for rec in records:
			status, detail = _create_if_missing(rec)
			if status in ("created", "already_exists"):
				results[status] += 1
			elif status == "missing_table":
				results["missing_table"].append(detail)
			elif status == "failed":
				results["failed"].append(detail)
	frappe.db.commit()
	return results


def _create_if_missing(rec):
	"""Insert one fixture record only if it isn't already present."""
	if not isinstance(rec, dict):
		return "ignored", "Invalid fixture record"
	doctype = rec.get("doctype")
	if not doctype:
		return "ignored", "Fixture record without doctype"
	try:
		meta = frappe.get_meta(doctype)
	except Exception:
		return "missing_table", doctype
	if not meta.issingle and not frappe.db.table_exists(doctype):
		return "missing_table", doctype

	# Strip transient keys that would interfere with a clean insert.
	clean = {
		k: v for k, v in rec.items()
		if k not in ("__islocal", "__unsaved", "modified", "creation", "owner", "modified_by")
	}

	try:
		if meta.issingle:
			# Seed a Single ONLY if it has never been configured — never overwrite.
			# get_singles_dict can contain framework defaults even when the site has
			# never saved this Single. Check persisted tabSingles rows instead.
			if frappe.db.exists("Singles", {"doctype": doctype}):
				return "already_exists", doctype
			single = frappe.get_doc(doctype)
			for k, v in clean.items():
				if k in ("doctype", "name", "idx", "docstatus"):
					continue
				single.set(k, v)
			single.flags.ignore_permissions = True
			single.flags.ignore_mandatory = True
			single.save(ignore_permissions=True)
			return "created", doctype

		name = clean.get("name")
		if name and frappe.db.exists(doctype, name):
			return "already_exists", doctype + ": " + name

		doc = frappe.get_doc(clean)
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert(ignore_permissions=True)
		return "created", doctype + ": " + (doc.name or "")
	except Exception as error:
		frappe.log_error(
			title=f"pricing_calculator: seed insert failed ({doctype} {rec.get('name', '')})",
			message=frappe.get_traceback(),
		)
		return "failed", doctype + ": " + str(rec.get("name", "")) + " — " + str(error)


def _migrate_offset_cut_sheet_totals():
	"""Convert old net cut sheets once; do not recalculate costing/BOM records."""
	if not frappe.db.has_column("Production Planning Item", "cut_sheet_qty_includes_wastage"):
		return
	frappe.db.sql("""
		update `tabProduction Planning Item`
		set required_cut_sheet_qty = coalesce(cut_sheet_qty, 0),
		    cut_sheet_qty = coalesce(cut_sheet_qty, 0) + coalesce(wastage, 0),
		    cut_sheet_qty_includes_wastage = 1
		where coalesce(cut_sheet_qty_includes_wastage, 0) = 0
	""")

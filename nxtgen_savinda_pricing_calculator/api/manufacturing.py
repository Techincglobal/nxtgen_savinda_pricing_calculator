"""
Manufacturing module API — FG item creation, BOM builder helpers.
"""
import json
import re

import frappe
from frappe.utils import cint, flt, now
from frappe import _
from nxtgen_savinda_pricing_calculator.api import automatic_pricing, gang_printing
from nxtgen_savinda_pricing_calculator.api.calculation_links import resolve_breakdown


def _fmt_sheets(v):
	v = flt(v)
	return ("%.0f" % v) if v == int(v) else ("%.2f" % v)


def _foil_summary_from_cb(cb):
	"""Return Product Library foil flags/details from a saved Flexo calculation."""
	if not cb or not cb.get("ui_state"):
		return {"cold_foil": 0, "hot_foil": 0, "foil_details": ""}
	try:
		state = json.loads(cb.get("ui_state") or "{}") or {}
	except Exception:
		return {"cold_foil": 0, "hot_foil": 0, "foil_details": ""}
	cold = hot = 0
	details, seen = [], set()
	for spec in (state.get("selected_specs") or []):
		for foil in ((spec.get("machine_assignment") or {}).get("foils") or []):
			group = (foil.get("foil_group") or "").strip().upper()
			name = (foil.get("foil_name") or foil.get("foil_key") or "").strip()
			if not name:
				continue
			cold = cold or int(group == "COLD")
			hot = hot or int(group == "HOT")
			pct = flt(foil.get("percentage") or 100)
			label = (group + ": " if group else "") + name + (" (%g%%)" % pct)
			if label not in seen:
				seen.add(label)
				details.append(label)
	return {"cold_foil": cold, "hot_foil": hot, "foil_details": ", ".join(details)}


def validate_base_material_transfer_cap(doc, method=None):
	"""Cap base-material WIP transfers at the plan's Full Sheets (+ Re-Issue Count buffer).

	Deliberately narrow so it NEVER touches normal stock entries: only a
	'Material Transfer for Manufacture' whose Work Order links back to a Production Plan is
	checked, and only the base-material line(s) — inks and every other material are ignored.
	Skipped when the FG line has no Full-Sheet cap (e.g. Flexo). The limit is cumulative across
	ALL manufacture transfers for the Work Order (first issue + every re-issue combined)."""
	if (doc.get("purpose") or doc.get("stock_entry_type")) != "Material Transfer for Manufacture":
		return
	wo_name = doc.get("work_order")
	if not wo_name:
		return
	wo = frappe.db.get_value(
		"Work Order", wo_name,
		["production_plan", "production_plan_item", "production_item", "bom_no"], as_dict=True)
	if not wo or not wo.get("production_plan"):
		return  # not tied to a Production Plan -> leave the entry alone

	# Full Sheets (cap) + Re-Issue buffer from the exact Production Plan FG line.
	ppi = wo.get("production_plan_item")
	if ppi and frappe.db.exists("Production Plan Item", ppi):
		row = frappe.db.get_value("Production Plan Item", ppi,
			["custom_full_sheets", "custom_reissue_count"], as_dict=True) or {}
	else:
		row = frappe.db.get_value("Production Plan Item",
			{"parent": wo.production_plan, "item_code": wo.get("production_item")},
			["custom_full_sheets", "custom_reissue_count"], as_dict=True) or {}
	fs = flt(row.get("custom_full_sheets"))
	reissue = flt(row.get("custom_reissue_count"))
	if fs <= 0:
		return  # no full-sheet cap on this line -> do not constrain (e.g. Flexo)
	cap = fs + reissue

	# Base material for this FG = the board on the FG BOM's Calculation Breakdown.
	base_item = None
	if wo.get("bom_no"):
		cbn = frappe.db.get_value("BOM", wo.bom_no, "custom_calculation_breakdown")
		if cbn:
			base_item = frappe.db.get_value("Calculation Breakdown", cbn, "base_material")
	if not base_item:
		return  # base material unknown -> nothing to check (inks / others are never checked)

	# Base-material qty in THIS entry (stock qty).
	this_qty = sum(flt(d.get("transfer_qty")) for d in (doc.get("items") or [])
	               if d.get("item_code") == base_item)
	if this_qty <= 0:
		return

	# Base material already transferred for this WO via other submitted manufacture transfers.
	prior = frappe.db.sql(
		"""
		select coalesce(sum(sed.transfer_qty), 0)
		from `tabStock Entry Detail` sed
		inner join `tabStock Entry` se on se.name = sed.parent
		where se.docstatus = 1
		  and se.work_order = %s
		  and se.purpose = 'Material Transfer for Manufacture'
		  and sed.item_code = %s
		  and se.name != %s
		""",
		(wo_name, base_item, doc.name or ""),
	)[0][0] or 0
	total = flt(prior) + this_qty

	if total > cap + 0.001:
		base_name = frappe.db.get_value("Item", base_item, "item_name") or base_item
		frappe.throw(
			("Base material <b>{0}</b> transfer exceeds the plan limit for Work Order <b>{1}</b>."
			 "<br><br>Full Sheets: <b>{2}</b> + Re-Issue Count: <b>{3}</b> = Limit: <b>{4}</b><br>"
			 "Already transferred: <b>{5}</b> &nbsp;|&nbsp; this entry: <b>{6}</b> "
			 "&nbsp;|&nbsp; total: <b>{7}</b>.<br><br>Raise the <b>Re-Issue Count</b> on the "
			 "Production Plan FG line if more base material must be issued.").format(
				base_name, wo_name, _fmt_sheets(fs), _fmt_sheets(reissue), _fmt_sheets(cap),
				_fmt_sheets(prior), _fmt_sheets(this_qty), _fmt_sheets(total)),
			title="Base Material Transfer Limit")


def _require_fg_artwork(overrides):
	if not (overrides.get("artwork_no") or "").strip():
		frappe.throw("Artwork No is required in Product Library Details before creating an FG.")


def _check_quotation_fg_source(overrides, cost_item):
	quotation = overrides.get("quotation_no")
	if not quotation or not frappe.db.get_value("Savinda Quotation", quotation, "is_gang_printing"):
		return
	quote = frappe.get_doc("Savinda Quotation", quotation)
	quote.check_permission("read")
	if not any(r.name == overrides.get("pricing_quotation_item") and r.cost_item == cost_item
		for r in gang_printing.selling_rows(quote)):
		frappe.throw(_("Create the FG from a costing item in this gang quotation."))


def _reviewed_pl_overrides(overrides):
	"""Validate the popup's finishing rows before creating any FG Items."""
	if isinstance(overrides, str):
		overrides = json.loads(overrides or "{}")
	if overrides is None:
		return {}
	if not isinstance(overrides, dict):
		frappe.throw("Product Library details must be an object.")
	overrides = dict(overrides)
	if "finishings" not in overrides:
		return overrides
	rows = overrides["finishings"]
	if not isinstance(rows, list):
		frappe.throw("Finishings must be a list.")
	finishings, seen = [], set()
	for idx, row in enumerate(rows, 1):
		if not isinstance(row, dict) or not (row.get("process_name") or "").strip():
			frappe.throw(f"Select a Finishing in row {idx}.")
		name = row["process_name"].strip()
		if name in seen:
			frappe.throw(f"Finishing {name} is selected more than once.")
		seen.add(name)
		finishings.append({
			"process_name": name,
			"machine_name": row.get("machine_name") or "",
			"remarks": row.get("remarks") or "",
		})
	overrides["finishings"] = finishings
	overrides["finishings_reviewed"] = 1
	return overrides


def _sync_pl_finishings_from_cost_item(pl_name, cost_item):
	"""Refresh an existing Product Library's finishings from the finishings saved on the cost
	item's Calculation Breakdown (the finishing multi-select). Best-effort; only replaces when
	the calculation has finishings, so it never wipes hand-added ones."""
	try:
		if not pl_name:
			return
		pl = frappe.get_doc("Product Library", pl_name)
		# An explicitly reviewed empty table is also a deliberate FG selection.
		if pl.get("finishings_reviewed"):
			return
		cb_name = None
		if cost_item and frappe.db.exists("cost Item", cost_item):
			cb_name = resolve_breakdown(cost_item, pl.get("calculation_breakdown"))
		if not cb_name:
			cb_name = frappe.db.get_value("Product Library", pl_name, "calculation_breakdown")
		from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.utils.jinja import (
			get_cb_finishings,
		)
		fins = get_cb_finishings(cb_name)
		if not fins:
			return
		pl.set("finishings", [{"process_name": f} for f in fins])
		pl.flags.ignore_permissions = True
		pl.save(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="pricing_calculator: sync PL finishings failed",
		                 message=frappe.get_traceback())


def _upsert_product_library(fg_item_code, cost_item=None, customer_ref=None, overrides=None, require_approval=False, *, automatic_approval=None):
	"""Create a Product Library record for a new FG, pre-filled from the (final) cost Item
	and its Calculation Breakdown. `overrides` (a dict keyed by Product Library fieldname)
	wins over the computed defaults — used when the user reviews/edits the details in the
	FG-creation popup. Approval-managed FGs fail atomically if their library cannot be created."""
	try:
		if not fg_item_code or not frappe.db.exists("DocType", "Product Library"):
			return
		_existing_pl = frappe.db.get_value("Product Library", {"fg_item": fg_item_code}, "name")
		if _existing_pl:
			# PL already exists — keep the reviewed fields, but refresh the finishings from the
			# finishings saved in the cost item's calculation, and the BOM remark from the cost item.
			_sync_pl_finishings_from_cost_item(_existing_pl, cost_item)
			# Item hooks may have created the library before the quotation popup's
			# reviewed values arrive. Retain its source row without replacing a chosen source.
			if overrides and overrides.get("quotation_no") and overrides.get("pricing_quotation_item"):
				stored = frappe.db.get_value("Product Library", _existing_pl,
					["quotation_no", "pricing_quotation_item"], as_dict=True) or {}
				if not stored.get("pricing_quotation_item") and stored.get("quotation_no") in (None, "", overrides["quotation_no"]):
					parent = frappe.db.get_value("Savinda Quotation Item", overrides["pricing_quotation_item"], "parent")
					if parent != overrides["quotation_no"]:
						frappe.throw("Pricing Quotation Item must belong to the selected quotation.")
					frappe.db.set_value("Product Library", _existing_pl, {
						"quotation_no": parent, "pricing_quotation_item": overrides["pricing_quotation_item"]})
			# Customer is selected/reviewed in the FG popup and may be corrected later.
			if overrides and isinstance(overrides, dict) and overrides.get("customer"):
				frappe.db.set_value("Product Library", _existing_pl, "customer", overrides["customer"])
			if cost_item and frappe.db.exists("cost Item", cost_item):
				_rmk = frappe.db.get_value("cost Item", cost_item, "bom_remark")
				if _rmk:
					frappe.db.set_value("Product Library", _existing_pl, "bom_remark", _rmk)
			return

		item = frappe.db.get_value(
			"Item", fg_item_code, ["item_name", "customer_ref"], as_dict=True
		) or {}

		ci = {}
		cb = {}
		if cost_item and frappe.db.exists("cost Item", cost_item):
			ci = frappe.db.get_value(
				"cost Item", cost_item,
				["customer_ref", "colour", "inquiry", "cut_sheet_l", "cut_sheet_w", "bom_remark"],
				as_dict=True,
			) or {}
			cb_name = resolve_breakdown(cost_item)
			if cb_name and frappe.db.exists("Calculation Breakdown", cb_name):
				cb = frappe.db.get_value(
					"Calculation Breakdown", cb_name,
					["name", "pricing_type", "no_of_colors", "no_of_ups",
					 "full_sheet_l", "full_sheet_w", "cut_sheet_l", "cut_sheetw", "cut_sheet_l_2", "cut_sheet_w_2", "no_of_cuts",
					 "ui_state"],
					as_dict=True,
				) or {}

		pricing = (cb.get("pricing_type") or "").strip()
		# Flexo reel/product dimensions live only in the CB ui_state JSON.
		w = l = 0
		if cb.get("ui_state"):
			try:
				form = (json.loads(cb["ui_state"]) or {}).get("form", {}) or {}
				w = flt(form.get("reel_width_mm") or form.get("product_width_mm") or 0)
				l = flt(form.get("product_length_mm") or 0)
			except Exception:
				pass

		def _size(a, b):
			a, b = flt(a), flt(b)
			return f"{a} x {b}" if (a or b) else ""

		pl_data = {
			"doctype":               "Product Library",
			"product_code":          fg_item_code,
			"product_name":          item.get("item_name") or fg_item_code,
			"customer_product_code": customer_ref or item.get("customer_ref") or ci.get("customer_ref") or "",
			"department":            pricing if pricing in ("Offset", "Flexo") else "",
			"flexo_type":            "Reel" if pricing == "Flexo" else "",
			"fg_item":               fg_item_code,
			"cost_item":             cost_item or "",
			"calculation_breakdown": cb.get("name") or "",
			"inquiry":               ci.get("inquiry") or "",
			"no_of_colors":          cint(cb.get("no_of_colors") or ci.get("colour") or 0),
			"no_of_ups":             cint(cb.get("no_of_ups") or 0),
			"full_sheet_size":       _size(cb.get("full_sheet_l"), cb.get("full_sheet_w")),
			"cut_sheet_size":        _size(cb.get("cut_sheet_l") or ci.get("cut_sheet_l"),
			                               cb.get("cut_sheetw") or ci.get("cut_sheet_w")),
			"cut_sheet_size_2": _size(cb.get("cut_sheet_l_2"), cb.get("cut_sheet_w_2")),
			"no_of_cuts": cint(cb.get("no_of_cuts")),
			"width_mm":              w,
			"length_mm":             l,
			"bom_remark":            ci.get("bom_remark") or "",
		}
		# A foil assignment is stored with the Flexo calculation, not as a normal
		# finishing row. Carry its category and exact foil/coverage to the FG's
		# Product Library automatically.
		pl_data.update(_foil_summary_from_cb(cb))
		if pricing == "Flexo":
			from nxtgen_savinda_pricing_calculator.api.production_plan import _flexo_technical_defaults
			pl_data.update({key.removeprefix("pl_"): value
				for key, value in _flexo_technical_defaults(cb).items()})
		# Copy the cost-spec linked finishings (Finishing-group specs on the CB) so the
		# Product Library lists the same finishings quoted for the item.
		try:
			from nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.utils.jinja import (
				get_cb_finishings,
			)
			fins = get_cb_finishings(cb.get("name"))
			if fins:
				pl_data["finishings"] = [{"process_name": f} for f in fins]
		except Exception:
			frappe.log_error(title="pricing_calculator: copy finishings to Product Library failed",
			                 message=frappe.get_traceback())
		# User-reviewed overrides (from the FG-creation popup) win over defaults.
		if overrides and isinstance(overrides, dict):
			meta = frappe.get_meta("Product Library")
			for k, v in overrides.items():
				if v in (None, "") or not meta.has_field(k):
					continue
				pl_data[k] = v
		if require_approval:
			pl_data.update(approval_required=1, approval_status="Pending Validation", approved_by=None, approved_on=None, approval_remarks="")
			if automatic_approval:
				if not pl_data.get("department") or not pl_data.get("product_name"):
					frappe.throw(_("Complete Product Name and Department before automatic FG approval."))
				pl_data.update(approval_status="Approved", approved_by=frappe.session.user,
					approved_on=now(), approval_remarks=automatic_approval)
			if (pl_data.get("artwork_no") or "").strip():
				pl_data.update(
					artwork_validation_status="Approved",
					artwork_validated_by=frappe.session.user,
					artwork_validated_on=now(),
					artwork_validation_remarks="Automatically approved on FG creation because Artwork No was supplied.",
				)
		# The pricing creation service owns the linked library even for CS users without library write access.
		pl = frappe.get_doc(pl_data)
		pl.flags.ignore_permissions = True
		pl.insert(ignore_permissions=True)
		if frappe.db.has_column("Item", "custom_product_library"):
			frappe.db.set_value("Item", fg_item_code, "custom_product_library", pl.name)
		return pl.name
	except Exception:
		if require_approval:
			raise  # Roll back the FG too; never leave it without its approval record.
		frappe.log_error(
			title="pricing_calculator: product library upsert failed",
			message=frappe.get_traceback(),
		)


@frappe.whitelist(methods=["POST"])
def create_fg_item(item_name, description, item_group, department, stock_uom="Nos",
                   cost_item=None, customer_ref=None, pl_overrides=None, costing_bundle=None):
	"""
	Create a Finished Good ERPNext Item with all mandatory custom fields resolved.
	- custom_department_abbr  fetched from Department.custom_abbr
	- custom_item_group_abbr  fetched from Item Group.custom_abbr
	- custom_cost_item        links the FG to its Cost Item (→ calculation breakdown for BOM)
	Item code is auto-generated by ERPNext naming series.
	"""
	if not item_name:
		frappe.throw("Item Name is required")
	if not item_group:
		frappe.throw("Item Group is required")
	if not department:
		frappe.throw("Department is required")
	pl_overrides = _reviewed_pl_overrides(pl_overrides)
	_check_quotation_fg_source(pl_overrides, cost_item)
	_require_fg_artwork(pl_overrides)
	if costing_bundle:
		from nxtgen_savinda_pricing_calculator.api.costing_bundle import validate_bundle
		bundle = frappe.get_doc("Cost Sheet", costing_bundle)
		from nxtgen_savinda_pricing_calculator.api.quotation_bundle_fg import require_bundle_write
		require_bundle_write(bundle)
		frappe.has_permission("Item", "create", throw=True)
		validate_bundle(bundle)
		if not bundle.get("custom_quote_as_bundle") or bundle.docstatus != 1 or cost_item:
			frappe.throw("Bundle FGs require a submitted bundle Cost Sheet and no single Cost Item.")
		if bundle.custom_bundle_fg:
			frappe.throw("The Cost Sheet already has an assembled bundle FG.")
		pl_overrides["custom_costing_bundle"] = costing_bundle

	# Resolve abbreviations from the linked masters
	item_group_abbr = frappe.db.get_value("Item Group", item_group, "custom_abbr") or ""
	dept_abbr       = frappe.db.get_value("Department", department, "custom_abbr") or ""

	doc = frappe.get_doc({
		"doctype":                "Item",
		"item_name":              item_name,
		"description":            description or item_name,
		"item_group":             item_group,
		"stock_uom":              stock_uom or "Nos",
		"is_stock_item":          1,
		"is_sales_item":          1,
		"is_purchase_item":       0,
		"custom_department":      department,
		"custom_department_abbr": dept_abbr,
		"custom_item_group_abbr": item_group_abbr,
	})
	if cost_item and frappe.db.has_column("Item", "custom_cost_item"):
		doc.custom_cost_item = cost_item
	if costing_bundle:
		doc.custom_costing_bundle = costing_bundle
	if customer_ref and frappe.db.has_column("Item", "customer_ref"):
		doc.customer_ref = customer_ref
	from nxtgen_savinda_pricing_calculator.api.fg_approval import insert_pending_fg
	automatic = automatic_pricing.prepare(pl_overrides, item_group, cost_item, costing_bundle)
	pl_name = insert_pending_fg(doc, cost_item, customer_ref, pl_overrides, automatic=automatic)
	if automatic:
		automatic_pricing.link_product(automatic, doc.name)
	status = "Pending Validation" if doc.get("custom_fg_approval_required") else "Not Required"
	return {"item_code": doc.name, "item_name": doc.item_name, "product_library": pl_name,
		"approval_status": "Approved" if automatic else status}


def _variant_abbr(value):
	"""Short unique-ish abbreviation for an Item Attribute value."""
	a = re.sub(r"[^A-Za-z0-9]+", "", value or "").upper()[:10]
	return a or (value or "")[:10]


def _ensure_item_attribute(attribute, values):
	"""Create the Item Attribute if missing and make sure all values exist on it.

	Abbreviations must be unique within the attribute, and standard attributes
	like "Size" already ship with Small=S / Medium=M / Large=L. So we skip values
	that already exist and generate a non-colliding abbr for genuinely new ones.
	"""
	attribute = (attribute or "Size").strip()
	is_new = not frappe.db.exists("Item Attribute", attribute)
	doc = (frappe.get_doc({"doctype": "Item Attribute", "attribute_name": attribute})
	       if is_new else frappe.get_doc("Item Attribute", attribute))

	existing_vals  = {(r.attribute_value or "").lower() for r in doc.item_attribute_values}
	existing_abbrs = {(r.abbr or "").upper() for r in doc.item_attribute_values}

	changed = False
	for v in values:
		if v.lower() in existing_vals:
			continue
		base = _variant_abbr(v)
		abbr, n = base, 1
		while abbr.upper() in existing_abbrs:
			n += 1
			abbr = f"{base}{n}"
		doc.append("item_attribute_values", {"attribute_value": v, "abbr": abbr})
		existing_vals.add(v.lower())
		existing_abbrs.add(abbr.upper())
		changed = True

	if is_new:
		doc.insert(ignore_permissions=True)
	elif changed:
		doc.save(ignore_permissions=True)
	frappe.db.commit()
	return attribute


@frappe.whitelist(methods=["POST"])
def create_fg_variants(template_name, description, item_group, department,
                       stock_uom="Nos", attribute="Size", variants=None, cost_item=None,
                       pl_overrides=None):
	"""
	Create each variation as its OWN independent Finished Good Item (no ERPNext
	template/variant relationship). All variants share one Cost Item.

	variants = JSON list of {value, item_name, customer_ref, artwork_no}.
	  • value        — short label used to auto-name the item (e.g. "S"); optional
	  • item_name    — item name (auto = base + " - " + value if blank); editable
	  • customer_ref — per-item customer reference code
	  • artwork_no   — required artwork number for this variant's Product Library

	pl_overrides = reviewed Product Library values (shared across variants). Each variant's
	Product Library Customer Product Code is set from its own customer_ref; each variant Item
	is stamped with custom_variant_type = attribute and custom_variant_value = its value.
	"""
	if isinstance(variants, str):
		variants = json.loads(variants or "[]")
	variants = variants or []
	pl_overrides = _reviewed_pl_overrides(pl_overrides)
	_check_quotation_fg_source(pl_overrides, cost_item)
	rows = [v for v in variants if (v.get("value") or v.get("item_name") or "").strip()]
	if not rows:
		frappe.throw("Add at least one variation (a value like S/M/L or an item name).")
	# Validate every row before inserting anything. Shared artwork is optional here
	# and must never stand in for a missing variant artwork number.
	for idx, row in enumerate(rows, 1):
		if not (row.get("artwork_no") or "").strip():
			frappe.throw(f"Artwork No is required for variant row {idx}.")
	if not item_group:
		frappe.throw("Item Group is required")
	if not department:
		frappe.throw("Department is required")

	ig_abbr   = frappe.db.get_value("Item Group", item_group, "custom_abbr") or ""
	dept_abbr = frappe.db.get_value("Department", department, "custom_abbr") or ""
	has_cust_ref = frappe.db.has_column("Item", "customer_ref")
	has_var_type = frappe.db.has_column("Item", "custom_variant_type")
	has_var_val  = frappe.db.has_column("Item", "custom_variant_value")

	automatic = automatic_pricing.prepare(pl_overrides, item_group, cost_item)
	created = []
	for r in rows:
		val   = (r.get("value") or "").strip()
		vname = (r.get("item_name") or "").strip() or (f"{template_name} - {val}" if val else template_name)
		doc = frappe.get_doc({
			"doctype":                "Item",
			"item_name":              vname,
			"description":            description or vname,
			"item_group":             item_group,
			"stock_uom":              stock_uom or "Nos",
			"is_stock_item":          1,
			"is_sales_item":          1,
			"is_purchase_item":       0,
			"custom_department":      department,
			"custom_department_abbr": dept_abbr,
			"custom_item_group_abbr": ig_abbr,
		})
		if has_cust_ref:
			doc.customer_ref = (r.get("customer_ref") or "").strip()
		# Stamp the variant identity onto the Item (e.g. Size / S)
		if has_var_type:
			doc.custom_variant_type = attribute
		if has_var_val:
			doc.custom_variant_value = val
		# All variants link to the one shared Cost Item (→ its calculation breakdown)
		if cost_item and frappe.db.has_column("Item", "custom_cost_item"):
			doc.custom_cost_item = cost_item
		# Shared reviewed PL values, but each variant keeps its own customer product code.
		row_over = dict(pl_overrides)
		row_over["artwork_no"] = r["artwork_no"].strip()
		if r.get("customer_ref"):
			row_over["customer_product_code"] = r.get("customer_ref")
		from nxtgen_savinda_pricing_calculator.api.fg_approval import insert_pending_fg
		insert_pending_fg(doc, cost_item, r.get("customer_ref"), row_over, automatic=automatic)
		created.append({"item_code": doc.name, "item_name": doc.item_name,
		                "value": val, "customer_ref": r.get("customer_ref") or ""})

	# Shared Cost Item — store the base customer ref (first row)
	if cost_item and frappe.db.exists("cost Item", cost_item):
		base_ref = (rows[0].get("customer_ref") or "").strip()
		if base_ref:
			frappe.db.set_value("cost Item", cost_item, "customer_ref", base_ref)

	if automatic:
		# Each variant is independently priced. The first represents this product on the quotation.
		automatic_pricing.link_product(automatic, created[0]["item_code"])
		return {"items": created, "approval_status": "Approved"}
	return {"items": created}


# ── Customer creation + FG list (for the quotation → SO flow) ──

def _default_customer_group():
	return (frappe.db.get_single_value("Selling Settings", "customer_group")
	        or ("All Customer Groups" if frappe.db.exists("Customer Group", "All Customer Groups")
	            else frappe.db.get_value("Customer Group", {"is_group": 0}, "name")))


def _default_territory():
	return (frappe.db.get_single_value("Selling Settings", "territory")
	        or ("All Territories" if frappe.db.exists("Territory", "All Territories")
	            else frappe.db.get_value("Territory", {"is_group": 0}, "name")))


@frappe.whitelist()
def create_customer_from_quotation(quotation):
	"""Create (or find) a Customer from a lead/prospect-based quotation and link it."""
	doc = frappe.get_doc("Savinda Quotation", quotation)
	if doc.customer:
		return {"customer": doc.customer, "existing": True}

	name = (doc.customer_name or "").strip()
	if not name:
		frappe.throw("No Customer Name on this quotation to create a customer from.")

	existing = frappe.db.get_value("Customer", {"customer_name": name}, "name")
	if not existing:
		cust = frappe.get_doc({
			"doctype":        "Customer",
			"customer_name":  name,
			"customer_type":  "Company",
			"customer_group": _default_customer_group(),
			"territory":      _default_territory(),
		})
		if doc.inquiry:
			opp = frappe.db.get_value(
				"Opportunity", doc.inquiry, ["opportunity_from", "party_name"], as_dict=True
			) or {}
			if opp.get("opportunity_from") == "Lead" and opp.get("party_name") \
					and frappe.db.has_column("Customer", "lead_name"):
				cust.lead_name = opp["party_name"]
		cust.insert(ignore_permissions=True)
		existing = cust.name

	frappe.db.set_value("Savinda Quotation", quotation, "customer", existing)
	frappe.db.commit()
	return {"customer": existing}


def _ci_packing(cost_item):
	"""Packing Info snapshot from the (final, saved) cost Item — keyed for Sales Order Item
	custom fields. Empty dict when unavailable."""
	if not cost_item or not frappe.db.exists("cost Item", cost_item):
		return {}
	d = frappe.db.get_value(
		"cost Item", cost_item,
		["packing_type", "winding_direction", "pcs_per_role", "up", "is_printed"],
		as_dict=True,
	) or {}
	return {
		"custom_packing_type":      d.get("packing_type") or "",
		"custom_winding_direction": d.get("winding_direction") or "",
		"custom_pcs_per_role":      d.get("pcs_per_role") or 0,
		"custom_up":                d.get("up") or 0,
		"custom_is_printed":        d.get("is_printed") or "",
	}


@frappe.whitelist()
def get_quotation_fg_items(quotation, gang_key=None):
	"""Return every FG item tied to this quotation's cost items — including
	variant FGs (Item.custom_cost_item) that aren't on a quotation row."""
	doc = frappe.get_doc("Savinda Quotation", quotation)
	doc.check_permission("read")
	bundle_rows = [r for r in doc.items if r.get("custom_costing_bundle")]
	if bundle_rows:
		fg = frappe.db.get_value("Cost Sheet", bundle_rows[0].custom_costing_bundle, "custom_bundle_fg")
		if not fg:
			return []
		return [{"item_code": fg, "item_name": frappe.db.get_value("Item", fg, "item_name") or fg,
			"qty": bundle_rows[0].qty, "rate": bundle_rows[0].base_selling_price,
			"cost_item": "", "calculation_breakdown": ""}]

	ci_info = {}
	packing_cache = {}
	fgs = {}

	def _pk(cost_item):
		if cost_item not in packing_cache:
			packing_cache[cost_item] = _ci_packing(cost_item)
		return packing_cache[cost_item]

	if gang_printing.is_gang_quote(doc):
		groups = gang_printing.quotation_groups(doc)
		if not gang_key and len(groups) == 1:
			gang_key = next(iter(groups))
		if gang_key not in groups:
			frappe.throw(_("Choose the gang quantity for this Sales Order."))
		base, rows = groups[gang_key]
		if not all(r.finish_good for r in rows) or len({r.finish_good for r in rows}) != len(rows):
			frappe.throw(_("Link a distinct FG to every costing item in the selected gang."))
		names = dict(frappe.get_all("Item", filters={"name": ["in", [r.finish_good for r in rows]]},
			fields=["name", "item_name"], as_list=True))
		result = []
		for r in rows:
			ranged = r.get("custom_quantity_type") == "Range"
			entry = dict(item_code=r.finish_good, item_name=names.get(r.finish_good) or r.finish_good,
				quotation_item=r.name, gang_id=base.gang_id, cost_item=r.cost_item,
				calculation_breakdown=r.calculation_breakdown, qty=0 if ranged else flt(r.qty),
				requested_range=f"{r.custom_min_qty}–{r.custom_max_qty}" if ranged else "",
				rate=flt(r.base_selling_price))
			entry.update(_pk(r.cost_item or ""))
			result.append(entry)
		return result

	for row in doc.items:
		if (not row.cost_item or row.cost_item in ci_info) and (not row.finish_good or row.finish_good in fgs):
			continue
		cb = resolve_breakdown(row.cost_item, row.calculation_breakdown)
		if row.cost_item and row.cost_item not in ci_info:
			ci_info[row.cost_item] = {
				"qty":  0 if row.get("custom_quantity_type") == "Range" else flt(row.qty),
                "quotation_item": row.name,
                "requested_range": (str(row.get("custom_min_qty")) + "–" + str(row.get("custom_max_qty"))) if row.get("custom_quantity_type") == "Range" else "",
				# Company-base (LKR) rate — the Sales Order divides it by conversion_rate.
				"rate": flt(row.base_selling_price) or flt(row.selling_price),
				"cb":   cb,
			}
		if row.finish_good and row.finish_good not in fgs:
			fg = {
				"item_code":             row.finish_good,
				"item_name":             frappe.db.get_value("Item", row.finish_good, "item_name") or row.finish_good,
				"qty":                   0 if row.get("custom_quantity_type") == "Range" else flt(row.qty),
				"quotation_item": row.name,
				"requested_range": (str(row.get("custom_min_qty")) + "–" + str(row.get("custom_max_qty"))) if row.get("custom_quantity_type") == "Range" else "",
				"rate":                  flt(row.base_selling_price) or flt(row.selling_price),
				"cost_item":             row.cost_item or "",
				"calculation_breakdown": cb,
			}
			fg.update(_pk(row.cost_item or ""))
			fgs[row.finish_good] = fg

	if ci_info and frappe.db.has_column("Item", "custom_cost_item"):
		for it in frappe.get_all(
			"Item",
			filters={"custom_cost_item": ["in", list(ci_info.keys())]},
			fields=["name", "item_name", "custom_cost_item"],
		):
			if it.name in fgs:
				continue
			info = ci_info.get(it.custom_cost_item, {})
			fg = {
				"item_code":             it.name,
				"item_name":             it.item_name or it.name,
				"qty":                   info.get("qty", 0),
                "quotation_item": info.get("quotation_item", ""),
                "requested_range": info.get("requested_range", ""),
				"rate":                  info.get("rate", 0),
				"cost_item":             it.custom_cost_item,
				"calculation_breakdown": info.get("cb", ""),
			}
			fg.update(_pk(it.custom_cost_item))
			fgs[it.name] = fg

	return list(fgs.values())


@frappe.whitelist()
def link_quotation_fg_items(quotation, links, modified):
	"""Link FGs without granting permission to submit or amend the quotation."""
	doc = frappe.get_doc("Savinda Quotation", quotation, for_update=True)
	doc.check_permission("write")
	if doc.docstatus == 2:
		frappe.throw("Cannot link FGs to a cancelled quotation.")
	if frappe.utils.get_datetime(doc.modified) != frappe.utils.get_datetime(modified):
		frappe.throw("Quotation changed. Reload it before linking FG items.")
	links = frappe.parse_json(links)
	if not isinstance(links, list):
		frappe.throw("FG links must be a list.")
	rows = {row.name: row for row in doc.items}
	if gang_printing.is_gang_quote(doc):
		rows = {r.name: r for r in gang_printing.selling_rows(doc)}
	changes = {}
	for link in links:
		row = rows.get(link.get("row"))
		item_code = link.get("item_code")
		if not row or not item_code:
			frappe.throw("Invalid quotation row or FG item.")
		if row.finish_good:
			if row.finish_good != item_code:
				frappe.throw("An FG is already linked to this row. Existing links cannot be replaced here.")
			continue
		item = frappe.get_doc("Item", item_code)
		item.check_permission("read")
		if item.has_variants:
			frappe.throw("Select an FG variant, not an Item template.")
		if row.name in changes and changes[row.name] != item_code:
			frappe.throw("Conflicting FG links for the same quotation row.")
		changes[row.name] = item_code

	if gang_printing.is_gang_quote(doc):
		for base, members in gang_printing.quotation_groups(doc).values():
			codes = [changes.get(r.name) or r.finish_good for r in members]
			linked = [code for code in codes if code]
			if len(linked) != len(set(linked)):
				frappe.throw(_("Use separate finished goods for the costing items of base row {0}.").format(base.idx))

	# Deliberately update only the allow-on-submit FG field. Normal document save
	# requires Submit permission and can also change unrelated quotation values.
	for name, item_code in changes.items():
		frappe.db.set_value("Savinda Quotation Item", name, "finish_good", item_code,
			update_modified=False)
	if changes:
		frappe.db.set_value("Savinda Quotation", doc.name, "modified", frappe.utils.now())
		doc.add_comment("Comment", "Linked FG items to {0} quotation row(s).".format(len(changes)))
	return {"updated": len(changes)}

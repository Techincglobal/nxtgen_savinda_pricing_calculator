"""One physical print run shared by several independently stocked finished goods."""
import json
import math
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt


BASE_ITEM = "BOM Base Item"
COSTING_ITEM = "Costing Item"


def is_gang_quote(quote):
	return getattr(quote, "is_gang_printing", 0) in (1, "1")


def selling_rows(quote):
	rows = quote.get("items") or []
	if is_gang_quote(quote):
		return [r for r in rows if r.get("item_purpose") == COSTING_ITEM]
	return rows


def quotation_groups(quote):
	"""Resolve a quote-local key, never a row index, product name or quantity."""
	groups = {}
	ids = set()
	for row in quote.get("items") or []:
		if row.get("custom_costing_bundle"):
			frappe.throw(_("A bundle quotation cannot also be a gang quotation."))
		if not flt(row.qty).is_integer() or flt(row.qty) <= 0:
			frappe.throw(_("Row {0} needs a positive whole gang quantity.").format(row.idx))
		if row.item_purpose == COSTING_ITEM:
			continue
		if row.item_purpose != BASE_ITEM:
			frappe.throw(_("Select Item Purpose in row {0}.").format(row.idx))
		if row.finish_good or row.linked_base_item:
			frappe.throw(_("Base row {0} cannot have an FG or another base item.").format(row.idx))
		if not row.calculation_breakdown or not row.cost_item:
			frappe.throw(_("Select a Cost Item and Calculation Breakdown in base row {0}.").format(row.idx))
		gang_id = (row.gang_id or "").strip()
		if not gang_id or len(gang_id) > 100 or gang_id.casefold() in ids:
			frappe.throw(_("Enter a unique Gang ID of up to 100 characters in base row {0}.").format(row.idx))
		ids.add(gang_id.casefold())
		if not row.gang_key or row.gang_key in groups:
			frappe.throw(_("Reselect BOM Base Item in row {0} to assign a unique base reference.").format(row.idx))
		groups[row.gang_key] = (row, [])
	if not groups:
		frappe.throw(_("Select at least one BOM Base Item for gang printing."))
	for row in selling_rows(quote):
		if row.linked_base_item not in groups:
			frappe.throw(_("Select a Linked Base Item from this quotation in row {0}.").format(row.idx))
		groups[row.linked_base_item][1].append(row)
	for base, rows in groups.values():
		if len(rows) < 2:
			frappe.throw(_("Link at least two costing items to base row {0}.").format(base.idx))
		linked = [r.finish_good for r in rows if r.finish_good]
		if len(linked) != len(set(linked)):
			frappe.throw(_("Use distinct FGs for the costing items of base row {0}.").format(base.idx))
		total = sum(flt(r.qty) for r in rows)
		if total != flt(base.qty):
			frappe.throw(_("Base row {0} requires {1} pieces. Its linked rows total {2}.").format(
				base.idx, base.qty, total))
	return groups


def validate_quotation(quote):
	if not is_gang_quote(quote):
		return
	for row in quote.items:
		if row.item_purpose == BASE_ITEM:
			row.gang_key = row.gang_key or frappe.generate_hash(length=16)
			row.gang_id = (row.gang_id or "").strip()
			row.base_qty = 0
	groups = quotation_groups(quote)
	bases = [base for base, rows in groups.values()]
	# A single saved CB may also price other quantity breaks. Check its ownership,
	# then let the builder recalculate at the selected tier when necessary.
	links = frappe.get_all("Cost Item Calculation", filters={
		"parenttype": "cost Item", "parentfield": "calculations",
		"parent": ["in", [r.cost_item for r in bases]]}, fields=["parent", "calculation_breakdown"])
	valid = {(r.parent, r.calculation_breakdown) for r in links}
	active = set(frappe.get_all("Calculation Breakdown", filters={
		"name": ["in", [r.calculation_breakdown for r in bases]], "docstatus": ["!=", 2],
		"unit_cost": [">", 0]}, pluck="name"))
	if quote.cost_sheet:
		allowed = set(frappe.get_all("Cost Sheet Items", filters={
			"parent": quote.cost_sheet, "parenttype": "Cost Sheet", "parentfield": "pricing_list"}, pluck="item"))
	for base, rows in groups.values():
		if (base.calculation_breakdown not in active or (base.cost_item, base.calculation_breakdown) not in valid
			or (quote.cost_sheet and base.cost_item not in allowed)):
			frappe.throw(_("Check the Cost Sheet, Cost Item and completed calculation in base row {0}.").format(base.idx))
		for row in rows:
			row.gang_key = ""
			row.gang_id = base.gang_id
			row.base_qty = base.qty
		base_value = round(flt(base.qty) * flt(base.base_selling_price), 2)
		sell_value = round(sum(flt(r.qty) * flt(r.base_selling_price) for r in rows), 2)
		if base_value != sell_value:
			frappe.msgprint(_("Base row {0} totals LKR {1:,.2f}. Customer rows total LKR {2:,.2f}. "
				"Difference LKR {3:,.2f}. Check the selling prices.").format(
					base.idx, base_value, sell_value, abs(base_value - sell_value)), indicator="orange", alert=True)


def quotation_sources(quote, order=None):
	"""Keep each tier separate even when the FGs or calculation repeat."""
	sources = []
	for base, rows in quotation_groups(quote).values():
		qtys = {r.finish_good: flt(r.qty) for r in rows if r.finish_good}
		problem = ""
		if len(qtys) != len(rows):
			problem = _("Link a distinct FG to every costing item in this gang before building.")
		if order:
			selected = [r for r in order.items if r.get("custom_gang_id") == base.gang_id]
			if not selected:
				continue
			by_row = {r.get("custom_savinda_quotation_item"): r for r in selected}
			if len(selected) != len(rows) or any(r.name not in by_row or
				by_row[r.name].item_code != r.finish_good or flt(by_row[r.name].qty) != flt(r.qty) for r in rows):
				problem = _("Sales Order rows must match the complete quoted gang and quantities.")
		sources.append(dict(key=base.gang_key, id=base.gang_id, quotation=quote.name, label=base.item_name,
			cb=base.calculation_breakdown, cost_item=base.cost_item, qty=flt(base.qty), quantities=qtys, problem=problem))
	return sources


def allocation_fields(after, bom=False):
	"""Use the same read-only allocation fields on the FG BOM and its planning row."""
	fields = []
	for key, label, kind in (
		("is_gang_printing", "Gang Printing", "Check"),
		("gang_id", "Gang ID", "Data"),
		("gang_calculation", "Gang Calculation Breakdown", "Link"),
		("gang_total_qty", "Total Gang Qty", "Float"),
		("gang_fg_qty", "Allocated FG Qty", "Float"),
		("gang_percent", "Allocation %", "Percent"),
		("gang_material_qty", "Allocated Base Material Qty", "Float"),
		("gang_material_uom", "Base Material UOM", "Link"),
		("gang_wastage", "Allocated Wastage (m² or cut sheets)", "Float"),
	):
		field = dict(fieldname="custom_" + key, label=label, fieldtype=kind, insert_after=after, read_only=1, no_copy=1)
		if kind == "Link":
			field["options"] = "UOM" if key.endswith("uom") else "Calculation Breakdown"
		if kind in ("Float", "Percent"):
			field["precision"] = "9"
		if fields:
			field["depends_on"] = "eval:doc.custom_is_gang_printing"
		fields.append(field)
		after = field["fieldname"]
	if bom:
		fields.append(dict(fieldname="custom_gang_run", label="Gang Run Details", fieldtype="Long Text",
			insert_after=after, read_only=1, hidden=1, no_copy=1))
	return fields


def allocation(fgs, quantities, total, ups):
	"""Each FG must occupy a whole number of positions on the shared print layout."""
	if len(fgs) < 2 or len(set(fgs)) != len(fgs) or set(quantities) != set(fgs):
		frappe.throw("Select at least two distinct finished goods and enter a quantity for each.")
	qtys = {fg: flt(quantities[fg]) for fg in fgs}
	if any(q <= 0 or not q.is_integer() for q in qtys.values()) or sum(qtys.values()) != flt(total):
		frappe.throw("Enter positive whole FG quantities that add up to the combined manufacturing quantity.")
	if ups <= 0 or any(int(q) * ups % int(total) for q in qtys.values()):
		frappe.throw(f"The selected quantities must fit whole positions across the {ups} ups of this gang layout.")
	return qtys


def prepare(fgs, gang, total, cb, overrides, active):
	"""Verify against the combined calculation. Never apply the first FG's library to the run."""
	from nxtgen_savinda_pricing_calculator.api import bom_builder as bb

	gang = frappe.parse_json(gang) if isinstance(gang, str) else gang
	gang_id = (gang.get("id") or "").strip()
	if gang.get("quotation") or gang.get("key"):
		quote = frappe.get_doc("Savinda Quotation", gang.get("quotation"))
		quote.check_permission("read")
		if not is_gang_quote(quote) or quote.docstatus == 2:
			frappe.throw(_("Select an active gang quotation."))
		source = next((s for s in quotation_sources(quote) if s["key"] == gang.get("key")), None)
		if (not source or source["problem"] or source["cb"] != cb or source["id"] != gang_id
			or source["quantities"] != gang.get("quantities")):
			frappe.throw(_("The gang differs from the quotation. Reload the BOM Builder."))
	if not cb or not gang_id or len(gang_id) > 100:
		frappe.throw("Select the combined Calculation Breakdown and enter a Gang ID (up to 100 characters).")
	if not frappe.get_meta("BOM").has_field("custom_gang_run"):
		frappe.throw("Migrate the site before creating gang BOMs.")
	frappe.has_permission("BOM", "create", throw=True)
	source = frappe.get_doc("Calculation Breakdown", cb)
	source.check_permission("read")
	if source.docstatus == 2:
		frappe.throw("The gang calculation has been cancelled.")
	drivers = dict(frappe.parse_json(overrides) if isinstance(overrides, str) else overrides or {})
	saved = drivers.pop("_use_saved_costing", True)
	data = bb.get_bom_data(cb, total, overrides=None if saved else drivers, recalculate=int(not saved))
	if data.get("needs_recalculation") or flt(data["mfg_qty"]) != flt(total):
		frappe.throw("Recalculate the combined costing at the selected total quantity.")
	flexo = data["pricing_type"] == "Flexo"
	sheet = data["sheet"]
	ups = cint(sheet.get("ups") if flexo else data["drivers"].get("no_of_ups"))
	qtys = allocation(fgs, gang.get("quantities") or {}, total, ups)
	for fg in sorted(fgs):
		item = frappe.db.get_value("Item", fg, ["disabled", "has_variants", "is_stock_item", "stock_uom"], as_dict=True, for_update=True)
		if not item or item.disabled or item.has_variants or not item.is_stock_item or item.stock_uom != "Nos":
			frappe.throw(f"Select an enabled stock FG in Nos for gang printing. Check {fg}.")
		if frappe.db.exists("BOM", {"item": fg, "docstatus": 1, "is_active": 1}) and not gang.get("variant"):
			frappe.throw(f"{fg} already has an active BOM. Choose Create as Variant to keep existing BOMs.")
	base = data["base_material"]
	if not base or active[0].get("input_item_code") != base or not math.isclose(
		flt(active[0].get("input_qty")), data["base_material_qty"], abs_tol=0.00001):
		frappe.throw("The base material or quantity differs from the combined costing. Reload the gang calculation.")
	if active[0].get("input_uom") != data["base_material_uom"]:
		frappe.throw("Use the combined costing's stock UOM for the gang base material.")
	pieces = False
	for op in active:
		pieces = pieces or op.get("split_to_item_unit") or op.get("output_is_fg")
		expected = flt(total) if pieces else flt(data["after_print_qty"])
		if expected <= 0 or not math.isclose(flt(op.get("output_qty")), expected, abs_tol=0.000051):
			frappe.throw("The operation quantities differ from the combined run. Recalculate before creating the BOM.")
	if not flexo and flt(active[-1]["output_qty"]) != flt(total):
		frappe.throw("Set Split to Item Unit on the Offset operation that produces individual pieces.")
	fields = bb._bom_calc_field_values("", cb, data["drivers"], total, reviewed_sheet=sheet)
	run = dict(key=frappe.generate_hash(length=12), quantities=qtys, sheet=sheet)
	return dict(id=gang_id, run=run, fields=fields, data=data, total=flt(total), flexo=flexo, variant=gang.get("variant"))


def fg_fields(group, fg):
	"""Snapshot quantities including wastage, so planning never applies setup twice."""
	data, run = group["data"], group["run"]
	qty = run["quantities"][fg]
	ratio = qty / group["total"]
	sheet = run["sheet"]
	fields = dict(group["fields"])
	fields.update(custom_is_gang_printing=1, custom_gang_id=group["id"],
		custom_gang_calculation=fields["custom_calculation_breakdown"],
		custom_gang_total_qty=group["total"], custom_gang_fg_qty=qty, custom_gang_percent=ratio * 100,
		custom_gang_material_qty=data["base_material_qty"] * ratio,
		custom_gang_material_uom=data["base_material_uom"],
		custom_gang_wastage=flt(sheet.get("wastage_area" if group["flexo"] else "wastage")) * ratio,
		custom_gang_run=json.dumps(run), custom_base_item_qty=qty, custom_base_material=data["base_material"])
	if group["flexo"]:
		fields.update(custom_reel_length_m=flt(sheet.get("reel_length")) * ratio,
			custom_required_reel_length_m=sheet["required_reel_length_m"] * ratio,
			custom_flexo_repeat_count=sheet["bom_repeat_count"] * ratio)
	return fields


def plan_values(bom, qty, flexo):
	"""Keep partial draft rows additive. Complete allocations are checked before release."""
	if not bom or not bom.get("custom_is_gang_printing"):
		return {f["fieldname"]: 0 if f["fieldtype"] in ("Check", "Float", "Percent") else "" for f in allocation_fields("")}
	sheet = json.loads(bom.custom_gang_run)["sheet"]
	ratio = qty / bom.custom_gang_total_qty
	values = {f["fieldname"]: bom.get(f["fieldname"]) for f in allocation_fields("")}
	values.update(custom_gang_material_qty=bom.custom_gang_material_qty * qty / bom.custom_gang_fg_qty,
		custom_gang_wastage=bom.custom_gang_wastage * qty / bom.custom_gang_fg_qty)
	if flexo:
		values.update(reel_area=sheet["reel_area"] * ratio, reel_width=bom.custom_reel_width_mm,
			reel_length=sheet["required_reel_length_m"] * ratio)
	else:
		values.update(full_sheet_qty=sheet["full_sheet_qty"] * ratio,
			required_cut_sheet_qty=sheet["cut_sheet_qty"] * ratio, wastage=values["custom_gang_wastage"],
			cut_sheet_qty=sheet["req_cut_sheets"] * ratio, cut_sheet_qty_includes_wastage=1, consolidated_run=0)
	return values


def validate_plan(doc, method=None):
	"""A partial run would use only a fraction of the shared setup and spoilage."""
	flexo = doc.get("custom_pricing_type") == "Flexo"
	rows = doc.get("custom_flexo_planning" if flexo else "custom_offset_planning") or []
	assembly = doc.get("po_items") or []
	names = {r.get("bom_no") for r in list(rows) + list(assembly) if r.get("bom_no")}
	if not names:
		return
	boms = {b.name: b for b in frappe.get_all("BOM", filters={"name": ["in", list(names)], "custom_is_gang_printing": 1},
		fields=["name", "item", "custom_gang_id", "custom_gang_run", "custom_gang_material_qty", "custom_base_material"])}
	groups = {}
	for table, item_key, qty_key in ((rows, "fg_item", "qty"), (assembly, "item_code", "planned_qty")):
		for row in table:
			bom = boms.get(row.get("bom_no"))
			if not bom:
				if row.get("custom_is_gang_printing"):
					frappe.throw("Select a gang BOM for each shared planning row.")
				continue
			if row.get(item_key) != bom.item:
				frappe.throw("A gang BOM must belong to the selected FG.")
			run = json.loads(bom.custom_gang_run)
			group = groups.setdefault(run["key"], {"qty": defaultdict(float), "planned_qty": defaultdict(float)})
			group[qty_key][row.get(item_key)] += flt(row.get(qty_key))
			group.update(expected=run["quantities"], id=bom.custom_gang_id)
			if qty_key == "qty" and (not row.get("custom_is_gang_printing") or row.get("planning_type") == "Assembly" or row.get("base_material") != bom.custom_base_material
				or not math.isclose(flt(row.get("custom_gang_material_qty")), bom.custom_gang_material_qty * flt(row.get("qty")) / run["quantities"][bom.item], abs_tol=1e-6)):
				frappe.throw("Refresh the gang Manufacturing Planning rows and save before approval.")
	for group in groups.values():
		if any(group[k] != group["expected"] for k in ("qty", "planned_qty")):
			expected = ", ".join(f"{fg} × {q:g}" for fg, q in group["expected"].items())
			frappe.throw(f"Gang {group['id']} requires {expected} in both Manufacturing Planning and Assembly Items. For a different run, recalculate and create a BOM variant.")


def build(group, active, extra_materials, item_group, is_default):
	"""Store full batches to avoid rounding a small per-label input to BOM Item precision."""
	from nxtgen_savinda_pricing_calculator.api import bom_builder as bb

	if group.get("variant") and is_default:
		frappe.throw("Clear Set as Default before creating a gang variant.")
	run = group["run"]
	common = [i for i, op in enumerate(active) if op.get("common_sfg_point")]
	end = len(active) - int(bool(active[-1].get("output_is_fg")))
	if len(common) > 1 or (common and common[0] >= end) or not end:
		frappe.throw("Include a shared SFG before the FG output. Mark at most one Final Common SFG.")
	boundary = common[0] + 1 if common else end
	created, fg_boms, children = [], [], {}
	first_fg = next(iter(run["quantities"]))

	def stage(i, op, previous, fg=None, member=0):
		code, name, amount, qi = previous
		is_fg = bool(op.get("output_is_fg"))
		share = run["quantities"][fg] / group["total"] if fg else 1
		output = run["quantities"][fg] if is_fg else flt(op["output_qty"]) * share
		target = fg
		if not is_fg:
			# Separate revisions must never pick up the default BOM of a different gang.
			target = f"GANG-{run['key']}-{member}-{i+1}-{bb._bb_code(op['spec_name'])}-SFG"
			uom = op.get("output_uom") or "Nos"
			if uom == "Nos" and not math.isclose(output, round(output), abs_tol=1e-8):
				frappe.throw("Move Final Common SFG after the split to pieces to avoid fractional SFG stock.")
			bb._create_sfg_item(target, op.get("sfg_name") or target, fg_item=fg or first_fg,
				item_group=item_group, stock_uom=uom)
			bb._enable_builder_sfg(target)
			if group["flexo"]:
				bb._validate_flexo_sfg(target, uom)
		materials = list(op.get("materials") or [])
		if i == 0:
			materials.extend(extra_materials or [])
		if any(m.get("include", True) and m.get("item_code") == data["base_material"] for m in materials):
			frappe.throw("The gang base material must only be included once.")
		materials = [dict(m, qty=flt(m.get("qty")) * share) for m in materials]
		stage_op = dict(op, time_in_mins=flt(op.get("time_in_mins")) * share)
		bn, _ = bb._make_stage_bom(target, code, name, amount, materials, stage_op, qi,
			is_default=is_default if is_fg else 1, allow_reuse=False, submit=1, child_boms=children,
			batch_qty=output, fields=fg_fields(group, fg) if is_fg else None)
		created.append(dict(bom_name=bn, item=target, is_fg=is_fg, common=not fg))
		if is_fg:
			fg_boms.append(bn)
		return target, op.get("sfg_name") or target, output, op.get("quality_inspection_template") if op.get("has_quality_inspection") else None

	data = group["data"]
	previous = (data["base_material"], data["base_material_name"], data["base_material_qty"], None)
	for i, op in enumerate(active[:boundary]):
		previous = stage(i, op, previous)
	tail = active[boundary:]
	if not active[-1].get("output_is_fg"):
		# The shared operations already carry all production time. This BOM
		# only converts the allocated SFG into its separately stocked FG.
		tail = tail + [dict(output_is_fg=True)]
	for member, (fg, qty) in enumerate(run["quantities"].items(), 1):
		code, name, amount, qi = previous
		part = (code, name, amount * qty / group["total"], qi)
		for i, op in enumerate(tail, boundary):
			part = stage(i, op, part, fg, member)
	return dict(created_boms=created, fg_boms=fg_boms)

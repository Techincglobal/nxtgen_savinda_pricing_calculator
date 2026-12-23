"""
BOM Builder API — serves the BOM Builder custom page.
Handles context loading, quantity recalculation, and ERPNext BOM creation.
"""
import json
from decimal import Decimal
import re
import frappe
from frappe.utils import flt, cint
from nxtgen_savinda_pricing_calculator.api import job_ticket as jt_api, gang_printing
from nxtgen_savinda_pricing_calculator.api.calculation_links import resolve_breakdown


@frappe.whitelist()
def get_uoms():
	"""Enabled UOM master names for the builder; respect the user's normal read permissions."""
	return frappe.get_list("UOM", filters={"enabled": 1}, pluck="name", order_by="name asc", limit_page_length=0)


def _library_sheet_size(value):
	"""Read an Offset size pair in the calculator's existing inch units.

	Do not extract arbitrary numbers from remarks, mm dimensions or set lists.
	Unusable/partial dimensions fall back together to the saved calculation.
	"""
	number = r"(\d+(?:\.\d+)?)"
	unit = r'(?:inches|inch|in|\")?'
	match = re.fullmatch(rf"\s*{number}\s*{unit}\s*[xX×*]\s*{number}\s*{unit}\s*", str(value or ""), re.IGNORECASE)
	if match:
		length, width = flt(match.group(1)), flt(match.group(2))
		if length > 0 and width > 0:
			return length, width
	return None


def _library_bom_inputs(fg_item, pricing_type):
	"""Technical inputs from the FG's own library; zero/unset numbers fall back.

	Library dimensions/counts override saved costing, not the production type,
	material selection or selected operation/machine assignments.
	"""
	if not fg_item:
		return {}
	pl_name = frappe.db.get_value("Item", fg_item, "custom_product_library")
	if not pl_name:
		pl_name = frappe.db.get_value("Product Library", {"fg_item": fg_item}, "name")
	if not pl_name:
		return {}
	pl = frappe.get_doc("Product Library", pl_name)
	pl.check_permission("read")
	# Never borrow another FG's reviewed technical specification.
	if pl.get("fg_item") != fg_item:
		return {}
	values = {}
	for field in ("no_of_colors", "no_of_ups", "no_of_cuts"):
		# no_of_cuts is optional for sites that have added it to their library.
		if cint(pl.get(field)) > 0:
			values[field] = cint(pl.get(field))
	if (pl.get("product_size") or "").strip():
		values["carton_size"] = pl.product_size.strip()
	if pricing_type == "Flexo":
		# Legacy FG popups populated library length_mm with reel length (metres).
		# Product L must retain the calculation's product_length_mm, never this
		# ambiguous library value. Explicit builder edits are applied afterwards.
		if flt(pl.get("width_mm")) > 0:
			values["reel_width_mm"] = flt(pl.get("width_mm"))
	else:
		for source, targets in (("full_sheet_size", ("full_sheet_l", "full_sheet_w")),
			("cut_sheet_size", ("cut_sheet_l", "cut_sheet_w")),
			("cut_sheet_size_2", ("cut_sheet_l_2", "cut_sheet_w_2"))):
			pair = _library_sheet_size(pl.get(source))
			if pair:
				values.update(zip(targets, pair))
	return values


def _flexo_repeat_basis(form, sheet, quantity):
	"""Repeat counts derive the SFG metre requirement and length per finished label."""
	ups = cint(sheet.get("ups"))
	width_m = flt(form.get("reel_width_mm")) / 1000
	if ups <= 0 or width_m <= 0 or flt(quantity) <= 0:
		frappe.throw("Set valid Flexo reel/product dimensions and manufacturing quantity before building the BOM.")
	repeats = flt(quantity) / ups
	area = flt(sheet.get("reel_area") or sheet.get("reel_area_net"))
	length = area / width_m
	return {"repeat_count": repeats, "required_reel_length_m": length,
		"length_per_repeat_m": length / repeats, "area_m2": area, "ups": ups}


def _builder_is_flexo(fg_item, calculation_breakdown=None):
	cb = calculation_breakdown or _find_cb_for_fg(fg_item)
	return bool(cb and frappe.db.get_value("Calculation Breakdown", cb, "pricing_type") == "Flexo")


def _validate_flexo_flow(operations):
	after_split = False
	for op in operations:
		if op.get("exclude_from_bom"):
			continue
		if op.get("split_to_item_unit"):
			after_split = True
		if not op.get("output_is_fg") and op.get("output_uom") != ("Nos" if after_split else "Meter"):
			frappe.throw("Flexo SFG output must be Meter before Split and Nos from Split onward. Recalculate the builder before creating this BOM.")


def _bom_calc_field_values(fg_item, calculation_breakdown=None, overrides=None, mfg_qty=None, reviewed_sheet=None):
	"""Reviewed costing/planning variables to stamp on the BOM's
	Calculation Details section — used to compute sheet counts in the Production Plan."""
	cb = calculation_breakdown or _find_cb_for_fg(fg_item)
	if not cb:
		return {}
	d = jt_api._cb_fields(cb)
	state = json.loads(d.get("ui_state") or "{}") or {}
	form = dict(state.get("form") or {})
	for key in ("cut_sheet_l_2", "cut_sheet_w_2"):
		form.setdefault(key, flt(d.get(key)))
	if isinstance(overrides, str):
		overrides = json.loads(overrides or "{}")
	overrides = dict(overrides or {})
	use_saved = overrides.pop("_use_saved_costing", False)
	inputs = {} if use_saved else _library_bom_inputs(fg_item, d.get("pricing_type") or "Offset")
	inputs.update({key: value for key, value in overrides.items() if value not in (None, "")})
	form.update(inputs)
	if mfg_qty is not None:
		form["item_qty"] = flt(mfg_qty)
		d["item_qty"] = flt(mfg_qty)
	for field, value in inputs.items():
		d[{"cut_sheet_w": "cut_sheetw", "reel_width_mm": "_reel_width"}.get(field, field)] = value
	pricing_type = d.get("pricing_type") or form.get("pricing_type") or "Offset"
	if pricing_type == "Flexo":
		from nxtgen_savinda_pricing_calculator.api.offset_calculator import _calc_flexo
		if reviewed_sheet is not None:
			sheet = reviewed_sheet
		elif use_saved:
			sheet = (state.get("calc_result") or state.get("calc") or {}).get("sheet") or {}
		else:
			sheet = _calc_flexo(form)
		d["_reel_length"] = sheet.get("reel_length") or 0
		d["_reel_width"] = form.get("reel_width_mm") or 0
		d["no_of_ups"] = sheet.get("ups") or 0
		repeat_basis = _flexo_repeat_basis(form, sheet, form.get("item_qty") or d.get("item_qty"))
	no_ups = cint(d.get("no_of_ups"))
	no_cuts = max(cint(d.get("no_of_cuts")) or 1, 1)
	# BOM remark entered on the costing form (Cost Sheet -> cost Item). Only stamped when set,
	# so re-applying never wipes a remark the BOM team edited directly on the BOM.
	vals = {}
	ci_name = fg_item and frappe.db.get_value("Item", fg_item, "custom_cost_item")
	if ci_name:
		remark = frappe.db.get_value("cost Item", ci_name, "bom_remark")
		if remark:
			vals["custom_bom_remark"] = remark
	vals.update({
		"custom_calculation_breakdown": cb,
		"custom_pricing_type": pricing_type,
		"custom_base_material": form.get("base_material") or d.get("base_material") or "",
		"custom_no_of_colors": cint(d.get("no_of_colors")),
		"custom_no_of_ups": no_ups,
		"custom_no_of_cuts": no_cuts,
		"custom_cut_sheet_ups": 0 if form.get("cut_sheet_l_2") and form.get("cut_sheet_w_2") else (max(no_ups // no_cuts, 1) if no_ups else 0),
		"custom_cut_sheet_size_2": jt_api._size_str(form.get("cut_sheet_l_2"), form.get("cut_sheet_w_2")),
		"custom_base_item_qty": flt(d.get("item_qty")),
		"custom_full_sheet_size": jt_api._size_str(d.get("full_sheet_l"), d.get("full_sheet_w")),
		"custom_cut_sheet_size": jt_api._size_str(d.get("cut_sheet_l"), d.get("cut_sheetw")),
		"custom_carton_size": d.get("carton_size") or "",
		"custom_reel_width_mm": flt(d.get("_reel_width")),
		"custom_reel_length_m": flt(d.get("_reel_length")),
		"custom_product_width_mm": flt(form.get("product_width_mm")),
		"custom_product_length_mm": flt(form.get("product_length_mm")),
	})
	if pricing_type == "Flexo":
		vals.update(custom_flexo_repeat_count=repeat_basis["repeat_count"],
			custom_required_reel_length_m=repeat_basis["required_reel_length_m"],
			custom_length_per_repeat_m=repeat_basis["length_per_repeat_m"])
	return vals


def _apply_bom_calc_fields(bom_name, fg_item, calculation_breakdown=None, overrides=None, mfg_qty=None):
	"""Store the reviewed builder details on the FG BOM; legacy calls are best-effort."""
	try:
		vals = _bom_calc_field_values(fg_item, calculation_breakdown, overrides, mfg_qty)
		if vals:
			frappe.db.set_value("BOM", bom_name, vals, update_modified=False)
	except Exception:
		if calculation_breakdown or overrides:
			raise  # A new builder run must not silently create an FG BOM without its details.
		frappe.log_error(frappe.get_traceback(), "apply BOM calc fields failed")



# ─────────────────────────────────────────────────────────────
#  CONTEXT LOADER
# ─────────────────────────────────────────────────────────────

def _quotation_gang_context(quote, order=None):
	quote.check_permission("read")
	if order:
		order.check_permission("read")
	if quote.docstatus == 2:
		frappe.throw(frappe._("Cannot build a gang from a cancelled quotation."))
	sources = gang_printing.quotation_sources(quote, order)
	if not sources:
		frappe.throw(frappe._("Check the Sales Order gang links against the quotation."))
	codes = {code for source in sources for code in source["quantities"]}
	names = dict(frappe.get_all("Item", filters={"name": ["in", list(codes)]},
		fields=["name", "item_name"], as_list=True)) if codes else {}
	return dict(quotation_gang=True, gang_sources=sources, customer=quote.customer_name,
		source_type="Sales Order" if order else "Savinda Quotation", source_name=(order or quote).name,
		fg_items=[dict(item_code=code, item_name=names.get(code) or code) for code in sorted(codes)])


@frappe.whitelist()
def get_bom_context(source_type, source_name):
	"""
	Return FG items for BOM building from a Sales Order or Savinda Quotation.
	When source is Sales Order, also accept a linked quotation name for better CB lookup.
	"""
	fg_items = []
	gang_sources = []
	quote = None
	customer = ""

	if source_type == "Product Library":
		library = frappe.get_doc("Product Library", source_name)
		library.check_permission("read")
		if not library.get("fg_item"):
			frappe.throw("Link a Finished Good to the Product Library first.")
		item = frappe.get_doc("Item", library.fg_item)
		item.check_permission("read")
		if item.disabled or item.has_variants:
			frappe.throw("BOM Builder requires an enabled FG item, not an Item template.")
		customer = library.get("customer") or ""
		if item.get("custom_costing_bundle"):
			from nxtgen_savinda_pricing_calculator.api.costing_bundle import builder_components
			cs = frappe.get_doc("Cost Sheet", item.custom_costing_bundle)
			cs.check_permission("read")
			fg_items = builder_components(cs)
		else:
			ci = library.get("cost_item") or item.get("custom_cost_item") or ""
			cb = resolve_breakdown(ci, library.get("calculation_breakdown"))
			cb = cb or _find_cb_for_fg(item.name)
			qty = flt(frappe.db.get_value("Calculation Breakdown", cb, "item_qty")) if cb else 0
			if not qty and ci:
				qty = flt(frappe.db.get_value("cost Item", ci, "item_qty"))
			fg_items.append({"item_code": item.name, "item_name": item.item_name or item.name,
				"qty": qty, "calculation_breakdown": cb, "cost_item": ci})

	elif source_type == "Sales Order":
		so = frappe.get_doc("Sales Order", source_name)
		if so.get("custom_savinda_quotation"):
			quote = frappe.get_doc("Savinda Quotation", so.custom_savinda_quotation)
			if gang_printing.is_gang_quote(quote):
				return _quotation_gang_context(quote, so)
		customer = so.customer or ""
		seen = set()
		for row in so.items:
			if not row.item_code or row.item_code in seen:
				continue
			seen.add(row.item_code)
			bundle = frappe.db.get_value("Item", row.item_code, "custom_costing_bundle")
			if bundle:
				from nxtgen_savinda_pricing_calculator.api.costing_bundle import builder_components
				fg_items.extend(builder_components(frappe.get_doc("Cost Sheet", bundle), row.qty))
				continue
			iname = frappe.db.get_value("Item", row.item_code, "item_name") or row.item_code
			cb    = _find_cb_for_fg(row.item_code)
			fg_items.append({
				"item_code":             row.item_code,
				"item_name":             iname,
				"qty":                   flt(row.qty),
				"gang_id": row.get("custom_gang_id") or "",
				"calculation_breakdown": cb,
				"cost_item":             frappe.db.get_value("Item", row.item_code, "custom_cost_item") or "",
			})

	elif source_type == "Cost Sheet":
		# FGs behind a Cost Sheet's cost items (used for the NPD → BOM Builder path).
		cs = frappe.get_doc("Cost Sheet", source_name)
		customer = cs.get("customer_name") or ""
		if cs.get("custom_quote_as_bundle"):
			from nxtgen_savinda_pricing_calculator.api.costing_bundle import builder_components
			return {"fg_items": builder_components(cs), "customer": customer, "source_type": source_type, "source_name": source_name}
		seen = set()
		for row in (cs.get("pricing_list") or []):
			ci = row.get("item")
			if not ci:
				continue
			cb = resolve_breakdown(ci)
			qty = flt(row.get("qty")) or flt(frappe.db.get_value("cost Item", ci, "item_qty")) or 0
			for it in frappe.get_all("Item", filters={"custom_cost_item": ci}, fields=["name", "item_name"]):
				if it.name in seen:
					continue
				seen.add(it.name)
				fg_items.append({
					"item_code":             it.name,
					"item_name":             it.item_name or it.name,
					"qty":                   qty,
					"calculation_breakdown": cb,
					"cost_item":             ci,
				})

	elif source_type == "Savinda Quotation":
		sq = quote = frappe.get_doc("Savinda Quotation", source_name)
		if gang_printing.is_gang_quote(sq):
			return _quotation_gang_context(sq)
		customer = sq.customer_name or ""
		if any(r.get("custom_costing_bundle") for r in sq.items):
			from nxtgen_savinda_pricing_calculator.api.costing_bundle import builder_components
			cs = frappe.get_doc("Cost Sheet", sq.cost_sheet)
			return {"fg_items": builder_components(cs), "customer": customer, "source_type": source_type, "source_name": source_name}
		seen = set()
		for row in sq.items:
			# FG(s) for this line: the direct finish_good link when set, otherwise the FG
			# item(s) created for the line's cost item (via Item.custom_cost_item) — same as
			# the Cost Sheet path, so NPD BOMs can be built before finish_good is stamped back.
			pairs = []  # (fg_item, calculation_breakdown, cost_item)
			if row.finish_good:
				pairs.append((row.finish_good, row.calculation_breakdown or "",
				              getattr(row, "cost_item", "") or ""))
			elif getattr(row, "cost_item", ""):
				for it in frappe.get_all("Item", filters={"custom_cost_item": row.cost_item}, pluck="name"):
					pairs.append((it, row.calculation_breakdown, row.cost_item))
			for fg, cb, ci in pairs:
				if not fg or fg in seen:
					continue
				seen.add(fg)
				iname = frappe.db.get_value("Item", fg, "item_name") or fg
				fg_ci = frappe.db.get_value("Item", fg, "custom_cost_item") or ci or ""
				cb = resolve_breakdown(ci or fg_ci, cb)
				fg_items.append({
					"item_code":             fg,
					"item_name":             iname,
					"qty":                   flt(row.qty),
					"calculation_breakdown": cb or _find_cb_for_fg(fg),
					"cost_item":             fg_ci,
				})

		# A row's direct FG link does not include separately created variants.
		# Include the Product Libraries linked to this quotation as additional FGs.
		for library in frappe.get_all("Product Library", filters={"quotation_no": source_name},
			fields=["name", "fg_item", "cost_item", "calculation_breakdown", "pricing_quotation_item"],
			order_by="creation asc"):
			fg = library.get("fg_item")
			if not fg or fg in seen:
				continue
			item = frappe.db.get_value("Item", fg, ["item_name", "custom_cost_item"], as_dict=True)
			if not item:
				continue
			ci = library.get("cost_item") or item.get("custom_cost_item") or ""
			row = next((r for r in sq.items if r.name == library.get("pricing_quotation_item")), None)
			if row is None:
				row = next((r for r in sq.items if ci and r.get("cost_item") == ci), None)
			preferred = library.get("calculation_breakdown") or (row.get("calculation_breakdown") if row else "")
			cb = resolve_breakdown(ci, preferred) or _find_cb_for_fg(fg)
			qty = flt(row.qty) if row else (flt(frappe.db.get_value("Calculation Breakdown", cb, "item_qty")) if cb else 0)
			if not qty and ci:
				qty = flt(frappe.db.get_value("cost Item", ci, "item_qty"))
			seen.add(fg)
			fg_items.append({"item_code": fg, "item_name": item.get("item_name") or fg,
				"qty": qty, "calculation_breakdown": cb, "cost_item": ci})

	# A combined quotation row is a source calculation even when it has no FG.
	if quote and quote.has_permission("read"):
		for row in quote.items:
			cb = resolve_breakdown(row.get("cost_item"), row.get("calculation_breakdown"))
			if cb:
				gang_sources.append(dict(cb=cb, label=row.get("item_name") or cb, qty=flt(row.get("qty"))))
	return {
		"gang_sources": gang_sources,
		"fg_items":    fg_items,
		"customer":    customer,
		"source_type": source_type,
		"source_name": source_name,
	}


def _find_cb_for_fg(fg_item_code):
	"""
	Multi-strategy CB lookup for a FG item:
	S0: FG Item's own Cost Item link (custom_cost_item) → its calculation breakdown
	S1: Savinda Quotation Item.finish_good
	S2: cost Item Calculation via Savinda Quotation Item.cost_item
	S3: cost Item Calculation via item_name pattern match
	"""
	# S0 — the FG's linked Cost Item (set at FG creation) is the authoritative source
	if frappe.db.has_column("Item", "custom_cost_item"):
		cost_item = frappe.db.get_value("Item", fg_item_code, "custom_cost_item")
		if cost_item:
			cb = resolve_breakdown(cost_item)
			if cb:
				return cb

	# S1/S2 — direct finish_good link and the corresponding quotation Cost Item
	r = frappe.db.sql("""
		SELECT cost_item, calculation_breakdown
		FROM `tabSavinda Quotation Item`
		WHERE finish_good = %s AND (IFNULL(calculation_breakdown,'') != '' OR IFNULL(cost_item,'') != '')
		ORDER BY modified DESC, idx
	""", fg_item_code)
	for ci, linked in r:
		cb = resolve_breakdown(ci, linked)
		if cb:
			return cb

	# S3 — by item_name substring in cost Item
	item_name = frappe.db.get_value("Item", fg_item_code, "item_name") or ""
	if item_name:
		r = frappe.db.sql("""
			SELECT cic.parent
			FROM `tabCost Item Calculation` cic
			JOIN `tabcost Item` ci ON ci.name = cic.parent
			WHERE ci.cost_item_name LIKE %s AND IFNULL(cic.calculation_breakdown,'') != ''
			ORDER BY cic.modified DESC LIMIT 1
		""", ("%" + item_name[:30] + "%",))
		if r and r[0][0]: return resolve_breakdown(r[0][0])

	return ""


@frappe.whitelist()
def search_cb_for_fg(fg_item_code, search_term=""):
	"""Return Calculation Breakdown options for manual selection."""
	item_name = frappe.db.get_value("Item", fg_item_code, "item_name") or fg_item_code
	kw = search_term or item_name[:20]

	# The picker pre-fills its first result. A stale quotation link must not
	# replace the completed calculation that the builder already selected.
	ci = frappe.db.get_value("Item", fg_item_code, "custom_cost_item") if fg_item_code else ""
	if ci:
		options = frappe.db.sql("""
			SELECT cb.name AS calculation_breakdown, cb.customer_name, cb.item_qty
			FROM `tabCost Item Calculation` cic
			JOIN `tabCalculation Breakdown` cb ON cb.name = cic.calculation_breakdown
			WHERE cic.parent = %s AND cb.docstatus != 2 AND cb.unit_cost > 0
			ORDER BY cic.idx
		""", (ci,), as_dict=True)
		if options:
			default = resolve_breakdown(ci)
			return sorted(options, key=lambda row: row.calculation_breakdown != default)

	r = frappe.db.sql("""
		SELECT DISTINCT sqi.calculation_breakdown, cb.customer_name, cb.item_qty
		FROM `tabSavinda Quotation Item` sqi
		JOIN `tabCalculation Breakdown` cb ON cb.name = sqi.calculation_breakdown
		WHERE sqi.finish_good = %s AND cb.docstatus != 2 AND cb.unit_cost > 0
		ORDER BY sqi.modified DESC LIMIT 20
	""", fg_item_code, as_dict=True)

	if not r:
		r = frappe.db.sql("""
			SELECT name AS calculation_breakdown, customer_name, item_qty
			FROM `tabCalculation Breakdown`
			WHERE (customer_name LIKE %s OR ref LIKE %s) AND docstatus != 2 AND unit_cost > 0
			ORDER BY modified DESC LIMIT 20
		""", ("%" + kw + "%", "%" + kw + "%"), as_dict=True)
	return r


# ─────────────────────────────────────────────────────────────
#  BOM DATA — operations + raw materials with SFG chain
# ─────────────────────────────────────────────────────────────

def _to_stock_uom(item_code, qty, from_uom):
	"""Convert a material qty from its calculation UOM (e.g. Square Inch) into the item's
	STOCK UOM, using ERPNext conversion factors — the Item's own UOM table (UOM Conversion
	Detail) first, then the global UOM Conversion Factor master.

	Returns (qty_in_stock_uom, stock_uom, converted). When the units differ and no factor is
	found, the qty is returned unchanged with converted=False so the caller can flag it.
	"""
	qty       = flt(qty)
	stock_uom = (frappe.db.get_value("Item", item_code, "stock_uom") if item_code else "") or from_uom or "Nos"
	from_uom  = (from_uom or "").strip()
	if not from_uom or from_uom == stock_uom:
		return qty, stock_uom, True

	# 1. Item-specific conversion (Item → UOMs table). conversion_factor = stock-uom per 1 from_uom.
	factor = 0.0
	if item_code:
		factor = flt(frappe.db.get_value(
			"UOM Conversion Detail", {"parent": item_code, "uom": from_uom}, "conversion_factor"))
	# 2. Global UOM Conversion Factor master (category-based, e.g. Area / Length).
	if not factor:
		try:
			from erpnext.stock.doctype.item.item import get_uom_conv_factor
			factor = flt(get_uom_conv_factor(from_uom, stock_uom))
		except Exception:
			factor = 0.0

	if factor:
		return qty * factor, stock_uom, True
	return qty, stock_uom, False


def _bom_material_row(material, quantity):
	"""Keep the user's UOM, with the real Item stock UOM and conversion factor."""
	code = material["item_code"]
	uom = material.get("uom") or frappe.db.get_value("Item", code, "stock_uom") or "Nos"
	if not frappe.db.exists("UOM", uom):
		frappe.throw(f"Select a valid UOM for material {code}: {uom}")
	factor, stock_uom, converted = _to_stock_uom(code, 1, uom)
	if not converted or factor <= 0:
		frappe.throw(f"Set a UOM conversion for {code}: {uom} to {stock_uom}, or select its stock UOM.")
	return {"item_code": code, "item_name": material.get("item_name") or code,
		"qty": flt(quantity), "uom": uom, "stock_uom": stock_uom,
		"conversion_factor": factor, "stock_qty": flt(quantity) * factor,
		"rate": flt(material.get("rate", 0))}


def _builder_splits(form, quantity=None):
	"""Allocate the new total by the original run weights, largest remainders first."""
	if form.get("board_count_mode") == "Required" or form.get("pricing_type") == "Flexo":
		return []
	runs = [flt(q) for q in form.get("breakdown_qtys") or [] if flt(q) > 0]
	if not runs or quantity is None or quantity == sum(runs):
		return runs
	weights = [Decimal(str(q)) for q in runs]
	total = sum(weights)
	# Whole pieces stay whole. Preserve fractional quantities at the entered precision.
	target = Decimal(str(quantity)).normalize()
	scale = 10 ** max(0, -target.as_tuple().exponent)
	units = int(target * scale)
	shares = [units * weight / total for weight in weights]
	counts = [int(share) for share in shares]
	order = sorted(range(len(shares)), key=lambda i: shares[i] - counts[i], reverse=True)
	for i in order[:units - sum(counts)]:
		counts[i] += 1
	return [n / scale for n in counts if n]


def _saved_sheet(cb, result):
	"""Older Offset records can have saved quantities only on the document."""
	sheet = dict(result.get("sheet") or {})
	for field in ("cut_sheet_ups", "cut_sheet_qty", "wastage", "req_cut_sheets", "full_sheet_qty"):
		if field not in sheet and cb.get(field) is not None:
			sheet[field] = flt(cb.get(field))
	return sheet


@frappe.whitelist()
def get_bom_data(calculation_breakdown, mfg_qty=None, fg_item="", overrides=None, recalculate=0):
	"""
	Open the saved costing, or explicitly recalculate at mfg_qty. Return:
	  • operations   — ALL selected specs with SFG chain pre-populated, ordered by the
	                   spec's BOM Operation Order (bom_sequence)
	  • raw_materials — base material + other material rows at mfg_qty
	  • base_material — item code/name/qty for first operation input

	`overrides` (dict / JSON) — editable BOM drivers (no_of_cuts, no_of_ups, cut_sheet_ups)
	that replace the stored calculation inputs; the whole sheet math + material consumption
	is recomputed through the calculator so quantities stay accurate.

	Quantities carry WASTAGE (full_sheet_qty / req_cut_sheets / total reel_area) so the BOM
	itself accounts for it — Work Order → Material Request does not add wastage.
	"""
	from nxtgen_savinda_pricing_calculator.api.offset_calculator import calculate

	if isinstance(overrides, str):
		overrides = frappe.parse_json(overrides) or {}
	overrides = overrides or {}
	recalculate = bool(cint(recalculate) or overrides)
	cb      = frappe.get_doc("Calculation Breakdown", calculation_breakdown)

	try:
		state = json.loads(cb.ui_state or "{}")
	except (TypeError, ValueError):
		frappe.throw("Cannot read the saved costing. Check the selected Calculation Breakdown.")

	form           = state.get("form", {}) or {}
	pricing_type = (form.get("pricing_type") or cb.pricing_type or "Offset").strip()
	form["pricing_type"] = pricing_type
	saved = state.get("calc_result") or state.get("calc") or {}
	costing_qty = flt(cb.get("item_qty") or form.get("item_qty") or (saved.get("pricing") or {}).get("item_qty"))
	mfg_qty = flt(mfg_qty) if recalculate else costing_qty
	if mfg_qty <= 0:
		frappe.throw("Enter a positive manufacturing quantity." if recalculate else "The costing has no order quantity.")
	splits = _builder_splits(form, mfg_qty if recalculate else None)
	form["item_qty"] = mfg_qty
	form["breakdown_qtys"] = splits
	for key in ("cut_sheet_l_2", "cut_sheet_w_2"):
		form.setdefault(key, flt(cb.get(key)))
	selected_specs = state.get("selected_specs", []) or []
	form.setdefault("base_material", cb.get("base_material") or "")
	if recalculate:
		form.update(_library_bom_inputs(fg_item, pricing_type))
		for key, value in overrides.items():
			if key not in ("item_qty", "breakdown_qtys", "board_count_mode", "pricing_type") and value not in (None, ""):
				form[key] = value
		state["form"] = form
		if splits:
			# A fixed overall override would replace the per-run waste and rounding.
			(state.get("sheet_overrides") or {}).pop("wastage", None)
		calc_result = calculate(json.dumps(state))
		sheet = calc_result["sheet"]
	else:
		calc_result = saved
		sheet = _saved_sheet(cb, saved)
		if not sheet.get("reel_area" if pricing_type == "Flexo" else "full_sheet_qty"):
			return {"needs_recalculation": True, "mfg_qty": mfg_qty, "operations": []}

	cost_rows  = calc_result.get("cost_rows", []) or []

	# ── Base material ─────────────────────────────────────────
	mat_type = (form.get("material_type") or "Existing").strip()
	if mat_type == "Custom":
		base_mat      = ""
		base_mat_name = (form.get("custom_material_name") or "").strip()
		base_mat_uom  = "Nos"
	else:
		base_mat      = form.get("base_material", "")
		base_mat_name = frappe.db.get_value("Item", base_mat, "item_name") or base_mat if base_mat else ""
		base_mat_uom  = frappe.db.get_value("Item", base_mat, "stock_uom") or "Nos" if base_mat else "Nos"

	# BOM carries WASTAGE so Work Order → Material Request pulls the wasted qty (that path
	# does not add wastage). Use Req Cut Sheets / Full Sheet Qty (net + wastage), NOT the
	# net Cut Sheet Qty.
	no_cuts        = max(cint(form.get("no_of_cuts")) or 1, 1)
	cut_sheet_qty  = flt(sheet.get("cut_sheet_qty") or 0)
	req_cut_sheets = flt(sheet.get("req_cut_sheets") or cut_sheet_qty)
	full_sheet_qty = flt(sheet.get("full_sheet_qty") or 0)

	if pricing_type == "Flexo":
		basis = _flexo_repeat_basis(form, sheet, mfg_qty)
		material_unit = re.sub(r"[\s.]", "", base_mat_uom.lower())
		# Keep quantities in the material's real stock UOM. Length-stocked film
		# consumes reel length; area-stocked film consumes length x reel width.
		if material_unit in ("meter", "metre", "m"):
			base_input_qty, base_input_uom = basis["required_reel_length_m"], base_mat_uom
		elif not base_mat or material_unit in ("m2", "m²", "sqm", "sqmt", "squaremeter", "squaremetre", "squaremeters", "squaremetres"):
			base_input_qty, base_input_uom = basis["area_m2"], base_mat_uom if base_mat else "M2"
		else:
			base_input_qty, base_input_uom, converted = _to_stock_uom(base_mat, basis["area_m2"], "M2")
			if not converted:
				frappe.throw(f"Set the M2 to {base_input_uom} UOM conversion on film Item {base_mat} before building its Flexo BOM.")
		after_print_qty, after_print_uom = basis["required_reel_length_m"], "Meter"
		sheet.update(bom_repeat_count=basis["repeat_count"],
			required_reel_length_m=basis["required_reel_length_m"], length_per_repeat_m=basis["length_per_repeat_m"])
	else:
		# Full sheets WITH wastage = ceil(req_cut_sheets / cuts-per-sheet)
		base_input_qty  = full_sheet_qty or ((req_cut_sheets / no_cuts) if no_cuts else req_cut_sheets)
		base_input_uom  = base_mat_uom
		# SFG flow qty = req cut sheets (includes wastage)
		after_print_qty = req_cut_sheets or mfg_qty
		after_print_uom = base_mat_uom

	# ── Sanitize for SFG naming ───────────────────────────────
	def _sfg_code(fg, spec):
		s = re.sub(r"[^A-Za-z0-9]+", "-", spec).strip("-")[:20].upper()
		ending = "-MTR-SFG" if pricing_type == "Flexo" else "-SFG"
		return f"{fg}-{s}{ending}" if fg else s + ending

	def _sfg_name(fg, fg_iname, spec):
		return f"{fg_iname or fg} — {spec}"

	# ── Build operations (ALL selected specs) ─────────────────
	operations   = []
	print_found  = False
	fg_iname     = (frappe.db.get_value("Item", fg_item, "item_name") or fg_item) if fg_item else calculation_breakdown

	for spec in selected_specs:
		spec_name = spec.get("spec_name", "")
		ma        = spec.get("machine_assignment") or {}
		machine   = ma.get("machine", "")

		# ── Fetch manufacturing settings from Offset Spec master ──────────
		spec_bom_include  = 1
		spec_bom_operation = ""
		spec_bom_qi       = ""
		spec_bom_sequence = 0
		if spec_name:
			try:
				sd = frappe.get_cached_doc("Offset Spec", spec_name)
				spec_bom_include   = cint(getattr(sd, "bom_include", 1))
				spec_bom_operation = (getattr(sd, "bom_operation", "") or "").strip()
				spec_bom_qi        = (getattr(sd, "bom_qi_template", "") or "").strip()
				spec_bom_sequence  = cint(getattr(sd, "bom_sequence", 0))
			except Exception:
				pass

		# Workstation from machine
		workstation = ""
		if machine:
			workstation = frappe.db.get_value("Offset Machine", machine, "workstation") or ""
		# If spec has an ERPNext Operation set, try to fill workstation from it
		if spec_bom_operation and not workstation:
			workstation = frappe.db.get_value("Operation", spec_bom_operation, "workstation") or ""

		# Time estimate comes from the costing rows; the operation COST (hour rate) comes from
		# the Workstation, never the calculation — if the workstation has no rate the operation
		# carries no cost. This mirrors what create_bom_chain writes onto the BOM.
		time_mins = 60.0
		for row in cost_rows:
			if row.get("spec_name") != spec_name:
				continue
			av = row.get("attribute_values") or {}
			if av.get("total_hrs") and time_mins == 60.0:
				time_mins = round(flt(av["total_hrs"]) * 60, 2)
		hour_rate = flt(frappe.db.get_value("Workstation", workstation, "hour_rate") or 0) if workstation else 0.0

		# Input qty — first "printing" spec gets base material; others get flow qty
		is_print = "print" in spec_name.lower()
		if is_print and not print_found:
			print_found   = True
			input_qty     = base_input_qty       # full_sheet_qty (or reel_area)
			input_uom     = base_input_uom       # board/material UOM
			output_qty    = after_print_qty      # req_cut_sheets (includes wastage)
			output_uom    = after_print_uom      # same as base material UOM
		else:
			input_qty  = after_print_qty
			input_uom  = after_print_uom
			output_qty = after_print_qty
			output_uom = after_print_uom

		sfg_code = _sfg_code(fg_item, spec_name)
		sfg_name = _sfg_name(fg_item, fg_iname, spec_name)

		# ── Materials for this operation ─────────────────────────────────
		op_materials = []
		no_of_colors = cint(form.get("no_of_colors", 0))

		if is_print:
			# Base material is shown in the Input column — NOT repeated in materials list
			# (removing duplication as per user feedback)

			# Inks supply consumption only; users select the actual Item in the builder.
			ma_inks = ma.get("inks", [])
			if ma_inks:
				for ci, ink_row in enumerate(ma_inks):
					ink_name = (ink_row.get("ink_name") or "").strip()
					ink_pct  = flt(ink_row.get("percentage", 100))
					if not ink_name:
						continue
					# Get linked ERPNext Item from Offset Ink master (may be empty)
					ink_erp_item = (frappe.db.get_value("Offset Ink", ink_name, "ink_item") or "").strip()
					# Qty from CB cost row for this ink
					ink_qty = 0
					for cr in cost_rows:
						if (cr.get("spec_name") == spec_name
								and (cr.get("cost_group") or "").lower() == "material"
								and cr.get("selected_item") != base_mat
								and (cr.get("selected_item_name") == ink_name
								     or (ink_erp_item and cr.get("selected_item") == ink_erp_item))):
							ink_qty = flt(cr.get("req_qty", 0))
							break
					# Fallback: calculate from consumption_per_sqinch (Offset)
					if recalculate and ink_qty == 0 and pricing_type == "Offset":
						consumption = flt(frappe.db.get_value("Offset Ink", ink_name, "consumption_per_sqinch") or 0)
						if consumption:
							cs_l   = flt(form.get("cut_sheet_l", 0))
							cs_w   = flt(form.get("cut_sheetw", 0)) or flt(form.get("cut_sheet_w", 0))
							cs_qty = req_cut_sheets
							ink_qty = cs_l * cs_w * cs_qty * consumption * (ink_pct / 100)
					# Fallback: consumption_per_sqm (Flexo)
					if recalculate and ink_qty == 0 and pricing_type == "Flexo":
						consumption = flt(frappe.db.get_value("Offset Ink", ink_name, "consumption_per_sqm") or 0)
						if consumption:
							ink_qty = flt(sheet.get("reel_area", 0)) * consumption * (ink_pct / 100)
					op_materials.append({
						"item_code": "",
						"item_name": "",
						"qty":       round(ink_qty, 8),
						"uom":       "KG",
						"cost_fact": f"Ink - {ink_name}",
						"include":   True,
						"label":     f"🎨 Color {ci+1}: {ink_name} ({ink_pct}%)",
					})
			elif no_of_colors > 0:
				# No inks assigned → generate N empty color slots
				for ci in range(no_of_colors):
					op_materials.append({
						"item_code": "",
						"item_name": "",
						"qty":       0,
						"uom":       "KG",
						"cost_fact": "Ink",
						"include":   True,
						"label":     f"🎨 Color {ci+1}",
					})

		else:
			# Cost Facts supply quantities/labels only; actual Items are selected in the builder.
			for cf_row in spec.get("cost_facts", []):
				cf_name  = cf_row.get("cost_fact", "")
				if not cf_name:
					continue
				# Only Material-group cost facts contribute physical raw materials
				cf_grp = frappe.db.get_value("Cost Fact", cf_name, "cost_group") or ""
				if cf_grp.lower() not in ("material", ""):
					continue
				# Qty from CB cost rows
				cf_qty = 0
				cf_uom = "Nos"
				for cr in cost_rows:
					if cr.get("spec_name") == spec_name and cr.get("cost_fact") == cf_name:
						cf_qty = flt(cr.get("req_qty", 0))
						cf_uom = cr.get("uom") or "Nos"
						break
				op_materials.append({
					"item_code": "", "item_name": "",
					"qty": round(cf_qty, 6), "uom": cf_uom,
					"cost_fact": cf_name, "include": True, "label": cf_name,
				})

			# Non-print ops: also include inks from Production Assignment (e.g. UV/WB Varnish)
			if not is_print:
				np_inks = ma.get("inks", [])
				for ci, ink_row in enumerate(np_inks):
					ink_name = (ink_row.get("ink_name") or "").strip()
					ink_pct  = flt(ink_row.get("percentage", 100))
					if not ink_name:
						continue
					ink_erp_item = (frappe.db.get_value("Offset Ink", ink_name, "ink_item") or "").strip()
					ink_qty = 0
					for cr in cost_rows:
						if (cr.get("spec_name") == spec_name
								and (cr.get("cost_group") or "").lower() == "material"
								and (cr.get("selected_item_name") == ink_name
								     or (ink_erp_item and cr.get("selected_item") == ink_erp_item))):
							ink_qty = flt(cr.get("req_qty", 0))
							break
					if recalculate and ink_qty == 0 and pricing_type == "Offset":
						consumption = flt(frappe.db.get_value("Offset Ink", ink_name, "consumption_per_sqinch") or 0)
						if consumption:
							cs_l   = flt(form.get("cut_sheet_l", 0))
							cs_w   = flt(form.get("cut_sheetw", 0)) or flt(form.get("cut_sheet_w", 0))
							cs_qty = req_cut_sheets
							ink_qty = cs_l * cs_w * cs_qty * consumption * (ink_pct / 100)
					if recalculate and ink_qty == 0 and pricing_type == "Flexo":
						consumption = flt(frappe.db.get_value("Offset Ink", ink_name, "consumption_per_sqm") or 0)
						if consumption:
							ink_qty = flt(sheet.get("reel_area", 0)) * consumption * (ink_pct / 100)
					op_materials.append({
						"item_code": "",
						"item_name": "",
						"qty":       round(ink_qty, 8),
						"uom":       "KG",
						"cost_fact": f"Ink - {ink_name}",
						"include":   True,
						"label":     f"🎨 {ink_name} ({ink_pct}%)",
					})

		sfg_code = _sfg_code(fg_item, spec_name)
		sfg_name = _sfg_name(fg_item, fg_iname, spec_name)

		operations.append({
			"spec_name":                   spec_name,
			"machine":                     machine,
			"workstation":                 workstation,
			"time_in_mins":                time_mins,
			"hour_rate":                   hour_rate,
			"input_item_code":             "",
			"input_item_name":             "",
			"input_qty":                   round(input_qty, 4),
			"input_uom":                   input_uom,
			"sfg_code":                    sfg_code,
			"sfg_name":                    sfg_name,
			"output_qty":                  round(output_qty, 4),
			"output_uom":                  output_uom,
			"materials":                   op_materials,
			"is_print":                    is_print,
			"no_of_colors":                no_of_colors if is_print else 0,
			"split_to_item_unit":          False,
			"output_is_fg":                False,
			# Printing operations are ALWAYS included by default; others follow the
			# Offset Spec's bom_include flag. Either way it's editable in the builder.
			"exclude_from_bom":            False if is_print else (not bool(spec_bom_include)),
			"erp_operation":               spec_bom_operation,
			"has_quality_inspection":      bool(spec_bom_qi),
			"quality_inspection_template": spec_bom_qi,
			"bom_sequence":                spec_bom_sequence,
		})

	# Default order = the spec's BOM Operation Order. Specs WITH a value sort to the top
	# (ascending); specs with no order (0/unset) sink to the BOTTOM. Stable sort → ties and
	# the unordered group keep their original selection order.
	operations.sort(key=lambda o: (1, 0) if cint(o.get("bom_sequence", 0)) <= 0
	                else (0, cint(o.get("bom_sequence", 0))))

	# ── Input chain is built by JS syncChain() AFTER sorting ─────
	# We only set base_material on the PRINT op here (it's the correct full_sheet_qty).
	# All other chaining (item_code, input_qty) is done client-side after sort.
	for op in operations:
		if op.get("is_print"):
			op["input_item_code"] = base_mat
			op["input_item_name"] = base_mat_name
			# input_qty already = full_sheet_qty (set during build)

	return {
		"operations":         operations,
		"raw_materials":      [],
		"sheet":              sheet,
		"from_costing":       not recalculate,
		"costing_qty":        costing_qty,
		"breakdown_qtys":     splits,
		"mfg_qty":            mfg_qty,
		"item_qty":           mfg_qty,    # canonical order quantity (used at split point)
		"after_print_qty":    round(after_print_qty, 4),
		"base_material":      base_mat,
		"base_material_name": base_mat_name,
		"base_material_qty":  round(base_input_qty, 4),
		"base_material_uom":  base_input_uom,
		"pricing_type":       pricing_type,
		# Effective calculation drivers — seed the builder's editable inputs (all inputs the
		# calculation depends on, offset + flexo; the UI shows the set for this pricing type).
		"drivers": {
			# common
			"carton_size":       form.get("carton_size") or "",
			"no_of_colors":      cint(form.get("no_of_colors") or 0),
			"material_rate":     flt(form.get("material_rate") or 0),
			"base_material":     form.get("base_material") or "",
			# offset
			"no_of_cuts":        cint(form.get("no_of_cuts") or 0),
			"no_of_ups":         cint(form.get("no_of_ups") or 0),
			"cut_sheet_ups":     flt(sheet.get("cut_sheet_ups") or 0),
			"full_sheet_l":      flt(form.get("full_sheet_l") or 0),
			"full_sheet_w":      flt(form.get("full_sheet_w") or 0),
			"cut_sheet_l":       flt(form.get("cut_sheet_l") or 0),
			"cut_sheet_w":       flt(form.get("cut_sheet_w") or 0),
			"cut_sheet_l_2": flt(form.get("cut_sheet_l_2")),
			"cut_sheet_w_2": flt(form.get("cut_sheet_w_2")),
			# flexo
			"reel_width_mm":     flt(form.get("reel_width_mm") or 0),
			"reel_length_m":     flt(form.get("reel_length_m") or 0),
			"product_width_mm":  flt(form.get("product_width_mm") or 0),
			"product_length_mm": flt(form.get("product_length_mm") or 0),
			"product_margin_mm": flt(form.get("product_margin_mm") or 0),
			"product_gap_mm":    flt(form.get("product_gap_mm") or 0),
		},
	}


# ─────────────────────────────────────────────────────────────
#  BOM CREATION — multi-level SFG chain
# ─────────────────────────────────────────────────────────────

@frappe.whitelist()
def create_bom_chain(fg_item, mfg_qty, operations, extra_materials, is_default=0, variant_suffix="", submit=1, sfg_item_group="", calculation_breakdown=None, overrides=None):
	"""
	Create the full SFG chain + FG BOM:
	1. Create ERPNext Items for each SFG (if not existing)
	2. Create sub-assembly BOM for each SFG
	3. Create FG BOM (raw material = last SFG, + FG-level ops)
	Returns list of all created/existing BOMs.

	variant_suffix — when set (variant BOM), it is appended to every SFG code so the variant
	gets its OWN independent sub-assembly chain (its base material / consumption never share a
	sub-BOM with the default). Variants are created with is_default=0 alongside the default.
	"""
	if isinstance(operations, str):     operations     = json.loads(operations)
	if isinstance(extra_materials, str): extra_materials = json.loads(extra_materials)

	mfg_qty    = flt(mfg_qty) or 1
	is_default = cint(is_default)
	fg_uom     = frappe.db.get_value("Item", fg_item, "stock_uom") or "Nos"

	if not operations:
		frappe.throw("No operations defined. Please add at least one operation.")
	operations = _normalise_operation_chain(operations)
	is_flexo = _builder_is_flexo(fg_item, calculation_breakdown)
	if is_flexo:
		_validate_flexo_flow(operations)
		for op in operations:
			if op.get("output_is_fg"):
				op["output_qty"], op["output_uom"] = mfg_qty, "Nos"

	# Variant → give every SFG code a unique suffix so its chain is fully independent.
	variant_suffix = re.sub(r"[^A-Za-z0-9]+", "", (variant_suffix or "")).upper()[:8]
	if variant_suffix:
		for op in operations:
			if op.get("sfg_code"):
				op["sfg_code"] = f"{op['sfg_code']}-{variant_suffix}"
			# Re-link inputs that pointed at another op's (now suffixed) SFG
			if op.get("input_item_code") and op["input_item_code"].endswith("-SFG"):
				op["input_item_code"] = f"{op['input_item_code']}-{variant_suffix}"

	_validate_materials(operations)

	created_boms = []
	child_boms = {}

	# ── Build active_ops: exclude flagged ops and re-link chain ──
	# Collect excluded SFG codes so downstream inputs can be re-linked
	excluded_sfg_codes = {
		(op.get("sfg_code") or "").strip()
		for op in operations
		if op.get("exclude_from_bom") and op.get("sfg_code")
	}
	# Original base material = input of first op (set by JS syncChain after sort)
	orig_first_input_code = (operations[0].get("input_item_code") or "").strip() if operations else ""
	orig_first_input_name = (operations[0].get("input_item_name") or "").strip() if operations else ""

	active_ops = []
	last_sfg_code = None
	last_sfg_name = None
	for op in operations:
		if op.get("exclude_from_bom"):
			continue
		op_copy = dict(op)
		# Re-link input if it pointed at an excluded op's SFG
		if op_copy.get("input_item_code") in excluded_sfg_codes:
			if last_sfg_code:
				op_copy["input_item_code"] = last_sfg_code
				op_copy["input_item_name"] = last_sfg_name or last_sfg_code
			else:
				# First active op: trace back to original base material
				op_copy["input_item_code"] = orig_first_input_code
				op_copy["input_item_name"] = orig_first_input_name
		active_ops.append(op_copy)
		last_sfg_code = op_copy.get("sfg_code")
		last_sfg_name = op_copy.get("sfg_name")

	if not active_ops:
		frappe.throw("All operations are excluded from BOM. Include at least one operation.")

	# ── FG-producer op (Output = FG). Usually the last step (sorting). ──
	# The chain ends there — anything after it is dropped, and NO separate FG BOM
	# is created (this op's BOM produces the FG directly).
	fg_idx = next((i for i, op in enumerate(active_ops) if op.get("output_is_fg")), None)
	if fg_idx is not None:
		active_ops = active_ops[:fg_idx + 1]

	# Guard: only ONE default BOM per FG. A variant (is_default=0) may be added alongside the
	# default as an additional active BOM — ERPNext allows many BOMs per item, one default.
	if is_default:
		existing_default = frappe.db.get_value(
			"BOM", {"item": fg_item, "docstatus": 1, "is_active": 1, "is_default": 1}, "name")
		if existing_default:
			frappe.throw(
				f"A default BOM <b>{existing_default}</b> already exists for {fg_item}. "
				"Deactivate it first, or create this as a variant (uncheck Default).",
				frappe.ValidationError,
			)

	# ── Step 1: ensure SFG items exist (skip the FG-producer op — it makes the FG) ─
	for idx, op in enumerate(active_ops):
		if fg_idx is not None and idx == fg_idx:
			continue
		sfg_code = (op.get("sfg_code") or "").strip()
		sfg_name = (op.get("sfg_name") or sfg_code).strip()
		if not sfg_code:
			continue
		if not frappe.db.exists("Item", sfg_code):
			_sfg_uom = "Meter" if (op.get("output_uom") == "Meter") else "Nos"
			_create_sfg_item(sfg_code, sfg_name, fg_item=fg_item, item_group=sfg_item_group, stock_uom=_sfg_uom)
		_enable_builder_sfg(sfg_code)
		if is_flexo:
			_validate_flexo_sfg(sfg_code, op.get("output_uom") or "Meter")
		# Set Quality Inspection Template on the SFG Item if required
		if op.get("has_quality_inspection") and op.get("quality_inspection_template"):
			try:
				frappe.db.set_value("Item", sfg_code, "quality_inspection_template",
				                    op["quality_inspection_template"])
			except Exception:
				pass

	# ── Step 2: create a BOM per operation ───────────────────
	# Every BOM is built at qty 1. Calculated inputs already include the applicable
	# setup/wastage allowances; do not add them again. Input + material
	# quantities are normalised to "per 1 output" using each op's output_qty.
	# The FG-producer op (fg_idx) builds a BOM whose item IS the FG.
	prev_qi_template = None

	for i, op in enumerate(active_ops):
		is_fg_op    = (fg_idx is not None and i == fg_idx)
		target_item = fg_item if is_fg_op else (op.get("sfg_code") or "").strip()
		if not target_item:
			prev_qi_template = op.get("quality_inspection_template") if op.get("has_quality_inspection") else None
			continue

		target_uom = frappe.db.get_value("Item", target_item, "stock_uom") or "Nos"
		out_qty    = flt(op.get("output_qty")) or 1        # per-unit divisor

		# Reuse an existing qty-1 SFG BOM; recreate if it was built at another qty.
		# (FG already guarded above, so only SFGs get this check.)
		if not is_fg_op and not is_flexo:
			existing_row = frappe.db.get_value(
				"BOM", {"item": target_item, "docstatus": 1, "is_active": 1},
				["name", "quantity"], as_dict=True
			)
			if existing_row:
				if abs(flt(existing_row.quantity) - 1) < 0.001:
					_reuse_builder_bom(existing_row.name, target_item, submit, child_boms)
					created_boms.append({"bom_name": existing_row.name, "item": target_item, "reused": True})
					prev_qi_template = op.get("quality_inspection_template") if op.get("has_quality_inspection") else None
					continue
				frappe.db.set_value("BOM", existing_row.name, "is_active", 0)
				created_boms.append({"bom_name": existing_row.name, "item": target_item,
				                     "reused": False, "deactivated": True})

		bom = frappe.get_doc({
			"doctype":         "BOM",
			"item":            target_item,
			"quantity":        1,
			"uom":             target_uom,
			"is_default":      (is_default if is_fg_op else 0),
			"is_active":       1,
			"with_operations": 1 if ((op.get("erp_operation") or "").strip() or (op.get("spec_name") or "").strip()) else 0,
			"rm_cost_as_per":  "Valuation Rate",
		})

		# Raw material = input item (base material or previous SFG), per 1 output
		input_code = (op.get("input_item_code") or "").strip()
		per_input  = (flt(op.get("input_qty") or 0) / out_qty) if out_qty else flt(op.get("input_qty") or 0)
		input_uom  = op.get("input_uom") or target_uom
		if input_code:
			item_uom = frappe.db.get_value("Item", input_code, "stock_uom") or input_uom
			input_row = {
				"item_code": input_code,
				"item_name": op.get("input_item_name") or input_code,
				"qty":       per_input or 1,
				"uom":       item_uom,
				"stock_uom": item_uom,
			}
			if prev_qi_template:
				input_row["quality_inspection_template"] = prev_qi_template
			bom.append("items", input_row)

		# Per-operation materials (inks, foils, lamination film, etc.), per 1 output
		op_mats = op.get("materials") or []
		if not op_mats and i == 0:
			op_mats = extra_materials or []
		for mat in op_mats:
			if not mat.get("include", True):
				continue
			ic = mat.get("item_code", "")
			if not ic or ic == input_code:
				continue
			per_mat = (flt(mat.get("qty", 0)) / out_qty) if out_qty else flt(mat.get("qty", 0))
			bom.append("items", _bom_material_row(mat, per_mat))

		# Operation — ERPNext requires a workstation; auto-create one from the machine
		# (or the operation name) when the machine has none. Operation COST comes from the
		# Workstation, never the costing: if the workstation has an hour rate we use it,
		# otherwise the operation carries no cost (the calculation's rate is not copied).
		op_name_key = (op.get("erp_operation") or "").strip() or (op.get("spec_name") or "").strip()
		if op_name_key:
			op_name = _get_or_create_operation(op_name_key)
			ws  = (op.get("workstation") or "").strip() or _get_or_create_workstation(
				(op.get("machine") or "").strip() or op_name_key)
			ws_rate = flt(frappe.db.get_value("Workstation", ws, "hour_rate") or 0) if ws else 0
			# Per-unit time: whole-run minutes ÷ output qty (BOM is qty 1)
			_per_time = (flt(op.get("time_in_mins") or 0) / out_qty) if out_qty else flt(op.get("time_in_mins") or 0)
			if ws:
				bom.append("operations", {
					"operation":      op_name,
					"workstation":    ws,
					"time_in_mins":   _per_time,
					"hour_rate":      ws_rate,
					"base_hour_rate": ws_rate,
					"description":    f"{op.get('machine','')} — {op.get('spec_name','')}".strip(" —"),
				})

		_insert_builder_bom(bom, submit, child_boms)
		created_boms.append({"bom_name": bom.name, "item": target_item, "reused": False, "is_fg": is_fg_op})
		prev_qi_template = op.get("quality_inspection_template") if op.get("has_quality_inspection") else None

	# ── Step 3: final FG BOM — ONLY if no op was marked "Output = FG" ─────
	if fg_idx is not None:
		fg_bom_name = next((b["bom_name"] for b in created_boms if b.get("is_fg")), None)
		for _b in created_boms:
			if _b.get("is_fg") and _b.get("bom_name"):
				_apply_bom_calc_fields(_b["bom_name"], _b.get("item"), calculation_breakdown, overrides, mfg_qty)
		return {"created_boms": created_boms, "fg_bom": fg_bom_name}

	last_op      = active_ops[-1]
	last_sfg     = (last_op.get("sfg_code") or "").strip()
	last_sfg_uom = (frappe.db.get_value("Item", last_sfg, "stock_uom") or "Nos") if last_sfg else fg_uom

	fg_bom = frappe.get_doc({
		"doctype":         "BOM",
		"item":            fg_item,
		"quantity":        1,
		"uom":             fg_uom,
		"is_default":      is_default,
		"is_active":       1,
		"with_operations": 0,
		"rm_cost_as_per":  "Valuation Rate",
	})
	if last_sfg:
		fg_item_row = {
			"item_code": last_sfg,
			"item_name": last_op.get("sfg_name") or last_sfg,
			"qty":       (flt(last_op.get("output_qty")) / mfg_qty) if is_flexo else 1,
			"uom":       last_sfg_uom,
			"stock_uom": last_sfg_uom,
		}
		if prev_qi_template:
			fg_item_row["quality_inspection_template"] = prev_qi_template
		fg_bom.append("items", fg_item_row)

	_insert_builder_bom(fg_bom, submit, child_boms)
	created_boms.append({"bom_name": fg_bom.name, "item": fg_item, "reused": False, "is_fg": True})

	for _b in created_boms:
		if _b.get("is_fg") and _b.get("bom_name"):
			_apply_bom_calc_fields(_b["bom_name"], _b.get("item"), calculation_breakdown, overrides, mfg_qty)
	return {"created_boms": created_boms, "fg_bom": fg_bom.name}


def _validate_flexo_sfg(item_code, output_uom):
	if frappe.db.get_value("Item", item_code, "stock_uom") != output_uom:
		frappe.throw(f"Flexo SFG {item_code} must use {output_uom}. Use a new SFG code instead of an existing Item with a different stock UOM.")


def _enable_builder_sfg(item_code):
	"""Enable only the builder's manufacturing SFGs through the existing workflow.

	Having Item Manager does not run a transition automatically on insert. Do it
	here, with normal workflow permissions/conditions and no workflow edits.
	"""
	from frappe.model.workflow import apply_workflow, get_transitions, get_workflow_name

	item = frappe.get_doc("Item", item_code)
	if not cint(item.disabled):
		return
	if (not cint(item.is_stock_item) or cint(item.is_sales_item) or cint(item.is_purchase_item)
		or cint(item.get("custom_fg_approval_required"))):
		frappe.throw(f"Item {item_code} is not a manufacturing-only SFG. Enable it through its normal approval process.")
	if frappe.session.user != "Administrator" and "Item Manager" not in frappe.get_roles():
		frappe.throw(f"Item Manager role is required to enable SFG {item_code} before creating its BOM.")
	item.check_permission("write")
	if get_workflow_name("Item"):
		if not any(t.action == "Enable" for t in get_transitions(item)):
			frappe.throw(f"No permitted Enable action for SFG {item_code} in Item Group {item.item_group}. Complete its existing Item approval process, or use the WIP group where applicable.")
		# apply_workflow enforces the action's condition, role and self-approval.
		apply_workflow(item, "Enable")
	else:
		item.disabled = 0
		item.save()
	item.reload()
	if cint(item.disabled):
		frappe.throw(f"SFG {item_code} is still disabled after Enable. Complete its existing Item approval process before building the BOM.")


def _create_sfg_item(item_code, item_name, fg_item="", item_group="", stock_uom="Nos"):
	"""
	Create a Semi-Finished Good ERPNext Item.
	Inherits Department and Item Group abbreviations from the FG item
	(or falls back to system defaults) to satisfy mandatory custom fields.
	"""
	# ── Resolve item group ───────────────────────────────────
	item_group = item_group or "WIP" or "Semi Finished Goods"
	if not frappe.db.exists("Item Group", item_group):
		item_group = (frappe.db.get_value("Item Group", {"item_group_name": "WIP"}, "name")
			or frappe.db.get_value("Item Group", {"item_group_name": "Semi Finished Goods"}, "name")
			or frappe.db.get_value("Item", fg_item, "item_group") or "All Item Groups")

	ig_abbr = frappe.db.get_value("Item Group", item_group, "custom_abbr") or ""

	# ── Resolve department from FG item → system default ────
	dept = ""
	dept_abbr = ""
	if fg_item:
		dept = frappe.db.get_value("Item", fg_item, "custom_department") or ""
	if not dept:
		company = frappe.defaults.get_global_default("company") or ""
		if company:
			dept = frappe.db.get_value("Department", {"company": company, "is_group": 0}, "name") or ""
		if not dept:
			dept = frappe.db.get_value("Department", {"is_group": 0}, "name") or ""
	if dept:
		dept_abbr = frappe.db.get_value("Department", dept, "custom_abbr") or ""

	stock_uom = stock_uom if (stock_uom and frappe.db.exists("UOM", stock_uom)) else "Nos"
	fields = {
		"doctype":                "Item",
		"item_code":              item_code,
		"item_name":              item_name,
		"description":            item_name,
		"item_group":             item_group,
		"stock_uom":              stock_uom,
		"is_stock_item":          1,
		"is_sales_item":          0,
		"is_purchase_item":       0,
	}
	if dept:
		fields["custom_department"]      = dept
		fields["custom_department_abbr"] = dept_abbr
	if ig_abbr:
		fields["custom_item_group_abbr"] = ig_abbr

	doc = frappe.get_doc(fields)
	doc.insert(ignore_permissions=True)


def _get_or_create_operation(op_name):
	"""Get or create an ERPNext Operation record."""
	if frappe.db.exists("Operation", op_name):
		return op_name
	try:
		frappe.get_doc({"doctype": "Operation", "name": op_name}).insert(ignore_permissions=True)
	except Exception:
		pass
	return op_name


def _validate_materials(operations):
	"""Refuse to build if any INCLUDED material row (on a non-excluded op) has no
	actual item selected — e.g. empty ink/colour slots. Warns the user to pick items."""
	missing = []
	for op in (operations or []):
		if op.get("exclude_from_bom"):
			continue
		for mat in (op.get("materials") or []):
			if mat.get("include", True) and not (mat.get("item_code") or "").strip():
				missing.append("<b>{}</b> → {}".format(
					op.get("spec_name") or "?",
					mat.get("label") or mat.get("cost_fact") or "material"))
	if missing:
		frappe.throw(
			"Select an actual item for these material rows before creating the BOM "
			"(or untick them):<br>• " + "<br>• ".join(missing),
			title="Material item not selected",
		)


def _get_or_create_workstation(ws_name, hour_rate=0):
	"""Get or create a Workstation. ERPNext requires a workstation on a BOM
	operation, so when a machine has none we auto-create one named after it,
	carrying the costing hour-rate."""
	ws_name = (ws_name or "").strip()
	if not ws_name:
		return ""
	if frappe.db.exists("Workstation", ws_name):
		return ws_name
	try:
		doc = frappe.get_doc({
			"doctype": "Workstation",
			"workstation_name": ws_name,
			"hour_rate": flt(hour_rate),
		})
		doc.insert(ignore_permissions=True)
		return doc.name
	except Exception:
		frappe.log_error(title="pricing_calculator: workstation create failed",
		                 message=frappe.get_traceback())
		return ""


# ─────────────────────────────────────────────────────────────
#  BOM BUILDER CONFIG — save / load per FG
# ─────────────────────────────────────────────────────────────

@frappe.whitelist()
def save_bom_config(fg_item, operations, pricing_type="Offset"):
	"""Persist the BOM Builder operations chain for a given FG item."""
	config = {
		"doctype":      "BOM Builder Config",
		"fg_item":      fg_item,
		"pricing_type": pricing_type,
		"config_json":  operations if isinstance(operations, str) else json.dumps(operations),
	}
	if frappe.db.exists("BOM Builder Config", fg_item):
		doc = frappe.get_doc("BOM Builder Config", fg_item)
		doc.pricing_type = pricing_type
		doc.config_json  = config["config_json"]
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc(config).insert(ignore_permissions=True)
	frappe.db.commit()
	return {"saved": True}


@frappe.whitelist()
def load_bom_config(fg_item):
	"""Load saved BOM Builder operations chain for a given FG item."""
	if not frappe.db.exists("BOM Builder Config", fg_item):
		return None
	doc = frappe.get_doc("BOM Builder Config", fg_item)
	ops = []
	try:
		ops = json.loads(doc.config_json or "[]")
	except Exception:
		pass
	return {"operations": ops, "pricing_type": doc.pricing_type or "Offset"}


@frappe.whitelist()
def check_existing_bom(fg_item):
	"""Return the active BOM for this FG if one exists. Prefer the DEFAULT BOM when several
	active BOMs exist (default + variants), so downstream flows use the default."""
	bom = frappe.db.get_value(
		"BOM",
		{"item": fg_item, "docstatus": 1, "is_active": 1, "is_default": 1},
		["name", "item", "quantity"],
		as_dict=True,
	)
	if not bom:
		bom = frappe.db.get_value(
			"BOM",
			{"item": fg_item, "docstatus": 1, "is_active": 1},
			["name", "item", "quantity"],
			as_dict=True,
		)
	return bom or None


@frappe.whitelist()
def disable_bom(bom_name):
	"""Deactivate an existing BOM so a new one can be created."""
	frappe.db.set_value("BOM", bom_name, "is_active", 0)
	frappe.db.commit()
	return {"disabled": bom_name}


@frappe.whitelist()
def get_erpnext_operations(search_term=""):
	"""Return ERPNext Operation list for the BOM Builder operation picker."""
	filters = {}
	if search_term:
		filters["name"] = ["like", f"%{search_term}%"]
	return frappe.get_all(
		"Operation",
		filters=filters,
		fields=["name", "workstation"],
		order_by="name asc",
		limit=50,
	)


# keep old create_bom for backward compat (single-level BOM)
@frappe.whitelist()
def create_bom(fg_item, mfg_qty, operations, raw_materials, is_default=0, submit=1):
	"""Legacy single-level BOM creation (flat, no SFG chain)."""
	if isinstance(operations, str):    operations    = json.loads(operations)
	if isinstance(raw_materials, str): raw_materials = json.loads(raw_materials)
	mfg_qty = flt(mfg_qty) or 1
	fg_uom  = frappe.db.get_value("Item", fg_item, "stock_uom") or "Nos"

	existing = frappe.db.get_value("BOM", {"item": fg_item, "docstatus": 1, "is_active": 1}, "name")
	if existing:
		frappe.throw(f"Active BOM {existing} exists for {fg_item}. Deactivate it first.")

	bom = frappe.get_doc({
		"doctype": "BOM", "item": fg_item, "quantity": mfg_qty, "uom": fg_uom,
		"is_default": cint(is_default), "is_active": 1,
		"with_operations": 1 if operations else 0, "rm_cost_as_per": "Valuation Rate",
	})
	for mat in raw_materials:
		ic = mat.get("item_code", "")
		if not ic or flt(mat.get("qty", 0)) <= 0: continue
		bom.append("items", _bom_material_row(mat, mat["qty"]))
	for i, op in enumerate(operations):
		if not op.get("workstation"): continue
		bom.append("operations", {"operation": _get_or_create_operation(op.get("spec_name", f"Op {i+1}")),
		                           "workstation": op["workstation"],
		                           "time_in_mins": flt(op.get("time_in_mins", 60))})
	bom.insert(ignore_permissions=True)
	if cint(submit):
		bom.submit()
	frappe.db.commit()
	_apply_bom_calc_fields(bom.name, fg_item)
	return {"bom_name": bom.name, "item": fg_item}


# ─────────────────────────────────────────────────────────────
#  MULTI-FG BOM — common SFGs shared, per-FG tail (consolidated)
# ─────────────────────────────────────────────────────────────

def _bb_code(s):
	return re.sub(r"[^A-Za-z0-9]+", "-", (s or "")).strip("-").upper()[:20]


def _insert_builder_bom(bom, submit, child_boms=None):
	"""Build in leaf-first order, rolling submitted child costs into each parent.

	No commit here: a failure must roll back the entire builder request.
	"""
	child_boms = child_boms if child_boms is not None else {}
	bom.set_rate_of_sub_assembly_item_based_on_bom = 1
	for row in bom.items:
		child = child_boms.get(row.item_code)
		if child or not row.get("bom_no"):
			row.bom_no = child or _active_submitted_bom(row.item_code) or ""
	bom.insert(ignore_permissions=True)
	if cint(submit):
		bom.update_cost(update_parent=False, from_child_bom=True, update_hour_rate=True)
		bom.submit()
		child_boms[bom.item] = bom.name


def _reuse_builder_bom(name, item, submit, child_boms):
	if cint(submit):
		# Refresh costs before the new parent consumes an existing submitted SFG.
		bom = frappe.get_doc("BOM", name)
		bom.set_rate_of_sub_assembly_item_based_on_bom = 1
		bom.update_cost(update_parent=False, from_child_bom=True, update_hour_rate=True)
		child_boms[item] = name


def _make_stage_bom(item_code, input_code, input_name, input_qty, materials, op,
                    prev_qi=None, is_default=0, allow_reuse=True, submit=1, child_boms=None,
                    batch_qty=None, fields=None):
	"""Input, materials and time are per unit unless a complete gang batch is supplied."""
	if allow_reuse:
		ex = frappe.db.get_value("BOM", {"item": item_code, "docstatus": 1, "is_active": 1},
		                         ["name", "quantity"], as_dict=True)
		if ex:
			if abs(flt(ex.quantity) - 1) < 0.001:
				_reuse_builder_bom(ex.name, item_code, submit, child_boms if child_boms is not None else {})
				return ex.name, True
			frappe.db.set_value("BOM", ex.name, "is_active", 0)

	uom = frappe.db.get_value("Item", item_code, "stock_uom") or "Nos"
	bom = frappe.get_doc({
		"doctype": "BOM", "item": item_code, "quantity": batch_qty or 1, "uom": uom,
		**(fields or {}),
		"is_default": cint(is_default), "is_active": 1,
		"with_operations": 1 if ((op.get("erp_operation") or "").strip() or (op.get("spec_name") or "").strip()) else 0,
		"rm_cost_as_per": "Valuation Rate",
	})
	if input_code:
		iu = frappe.db.get_value("Item", input_code, "stock_uom") or "Nos"
		row = {"item_code": input_code, "item_name": input_name or input_code,
		       "qty": input_qty or 1, "uom": iu, "stock_uom": iu}
		if prev_qi:
			row["quality_inspection_template"] = prev_qi
		bom.append("items", row)
	for mat in (materials or []):
		if not mat.get("include", True):
			continue
		ic = mat.get("item_code", "")
		if not ic or ic == input_code:
			continue
		bom.append("items", _bom_material_row(mat, mat.get("qty", 0)))
	_op_key = (op.get("erp_operation") or "").strip() or (op.get("spec_name") or "").strip()
	if _op_key:
		opn = _get_or_create_operation(_op_key)
		_hr = 0  # operation cost is taken from the Workstation below, not the calculation
		_ws = (op.get("workstation") or "").strip() or _get_or_create_workstation(
			(op.get("machine") or "").strip() or _op_key)
		_hr = flt(frappe.db.get_value("Workstation", _ws, "hour_rate") or 0) if _ws else 0
		_ot = 1 if batch_qty else (flt(op.get("output_qty")) or 1)
		_per_time = (flt(op.get("time_in_mins") or 0) / _ot) if _ot else flt(op.get("time_in_mins") or 0)
		if _ws:
			bom.append("operations", {"operation": opn, "workstation": _ws,
			          "time_in_mins": _per_time,
			          "hour_rate": _hr, "base_hour_rate": _hr,
			          "description": f"{op.get('machine','')} — {op.get('spec_name','')}".strip(" —")})
	_insert_builder_bom(bom, submit, child_boms)
	return bom.name, False


def _active_ops(operations):
	"""Exclude flagged ops and re-link the chain across the gaps."""
	excluded = {(op.get("sfg_code") or "").strip() for op in operations
	            if op.get("exclude_from_bom") and op.get("sfg_code")}
	first_in  = (operations[0].get("input_item_code") or "").strip() if operations else ""
	first_inn = (operations[0].get("input_item_name") or "").strip() if operations else ""
	out, last, lastn = [], None, None
	for op in operations:
		if op.get("exclude_from_bom"):
			continue
		c = dict(op)
		if c.get("input_item_code") in excluded:
			c["input_item_code"] = last or first_in
			c["input_item_name"] = lastn or first_inn
		out.append(c)
		last, lastn = c.get("sfg_code"), c.get("sfg_name")
	return out, first_in, first_inn


def _normalise_operation_chain(operations):
	"""Validate and make the submitted SFG chain safe independently of the browser.

	The builder normally links inputs in JavaScript after a drag/drop.  Rebuilding it here
	means a stale browser state, a manual operation, or an excluded operation cannot leave a
	BOM consuming the wrong SFG.  An operation marked ``Output = FG`` must be last: otherwise
	the old implementation stopped at that operation and silently omitted the remaining steps.
	"""
	operations = [dict(op) for op in (operations or [])]
	active = [op for op in operations if not op.get("exclude_from_bom")]
	if not active:
		frappe.throw("All operations are excluded from BOM. Include at least one operation.")

	# An FG-producing operation terminates the chain. Do not silently discard any later steps.
	fg_positions = [i for i, op in enumerate(active) if op.get("output_is_fg")]
	if len(fg_positions) > 1:
		frappe.throw("Only one operation can be marked 'Output = FG'.")
	if fg_positions and fg_positions[0] != len(active) - 1:
		frappe.throw(
			"'Output = FG' is on <b>{0}</b>, but it is not the final active operation. "
			"Move that operation to the end or clear the marker before creating the BOM."
			.format(frappe.utils.escape_html(active[fg_positions[0]].get("spec_name") or "this operation"))
		)

	# Active SFG codes identify actual ERPNext items, so duplicates would merge two stages.
	seen = set()
	for op in active:
		code = (op.get("sfg_code") or "").strip()
		if not code:
			frappe.throw("Every included operation needs an Output SFG code.")
		if code in seen:
			frappe.throw("Duplicate Output SFG code: <b>{0}</b>. Give each operation a unique code.".format(
				frappe.utils.escape_html(code)))
		seen.add(code)

	# Preserve the base-material input of the first stage, then force every later active stage
	# to consume exactly the previous active stage's SFG. Quantities/UOM remain user-editable.
	all_sfg_codes = {(op.get("sfg_code") or "").strip() for op in operations}
	base_code = base_name = ""
	for op in operations:
		candidate = (op.get("input_item_code") or "").strip()
		if candidate and candidate not in all_sfg_codes:
			base_code = candidate
			base_name = op.get("input_item_name") or candidate
			break
	if not base_code:
		base_code = (active[0].get("input_item_code") or "").strip()
		base_name = active[0].get("input_item_name") or base_code

	for index, op in enumerate(active):
		if index == 0:
			op["input_item_code"] = base_code
			op["input_item_name"] = base_name
		else:
			previous = active[index - 1]
			op["input_item_code"] = previous["sfg_code"]
			op["input_item_name"] = previous.get("sfg_name") or previous["sfg_code"]
	return operations


def _per_unit_mats(op):
	out_qty = flt(op.get("output_qty")) or 1
	res = []
	for m in (op.get("materials") or []):
		mm = dict(m)
		mm["qty"] = flt(m.get("qty", 0)) / out_qty if out_qty else flt(m.get("qty", 0))
		res.append(mm)
	return res


@frappe.whitelist()
def create_multi_bom(fg_items, cost_item, mfg_qty, operations, extra_materials, is_default=0, submit=1, sfg_item_group="", calculation_breakdown=None, overrides=None, gang=None):
	"""Build BOMs for several FGs of one family in one pass.

	Operations up to the 🧩 Final-Common-SFG marker build ONE shared SFG chain
	(codes based on the Cost Item). Operations after it build per-FG SFGs, ending
	at the 🏁 Output=FG op (or a final FG BOM). All BOMs are qty 1 (per-unit).
	A single FG falls back to the normal create_bom_chain.
	"""
	if isinstance(fg_items, str):      fg_items      = json.loads(fg_items or "[]")
	if isinstance(operations, str):    operations    = json.loads(operations or "[]")
	if isinstance(extra_materials, str): extra_materials = json.loads(extra_materials or "[]")
	fg_items = [f for f in (fg_items or []) if f]
	if not fg_items:
		frappe.throw("Select at least one FG item.")
	if gang and (len(fg_items) < 2 or not cint(submit)):
		frappe.throw("Gang printing requires at least two FGs and submitted BOMs.")
	if len(fg_items) == 1:
		return create_bom_chain(fg_items[0], mfg_qty, json.dumps(operations),
		                        json.dumps(extra_materials), is_default, submit=submit, sfg_item_group=sfg_item_group,
		                        calculation_breakdown=calculation_breakdown, overrides=overrides)
	if not operations:
		frappe.throw("No operations defined.")
	operations = _normalise_operation_chain(operations)
	is_flexo = _builder_is_flexo(fg_items[0], calculation_breakdown)
	if is_flexo:
		_validate_flexo_flow(operations)

	_validate_materials(operations)

	active, first_in, first_inn = _active_ops(operations)
	if is_flexo:
		for op in active:
			if op.get("output_is_fg"):
				op["output_qty"], op["output_uom"] = flt(mfg_qty), "Nos"
	if not active:
		frappe.throw("All operations are excluded from BOM.")

	if gang:
		group = gang_printing.prepare(fg_items, gang, mfg_qty, calculation_breakdown, overrides, active)
		return gang_printing.build(group, active, extra_materials, sfg_item_group, cint(is_default))

	fg_idx = next((i for i, op in enumerate(active) if op.get("output_is_fg")), None)
	cidx   = next((i for i, op in enumerate(active) if op.get("common_sfg_point")), None)
	if cidx is None:
		# default: everything before the FG-producer is common (all SFGs shared)
		cidx = (fg_idx - 1) if fg_idx is not None else (len(active) - 1)

	created, fg_boms = [], []
	child_boms = {}
	subj = _bb_code(cost_item) or "COMMON"

	# ── Common SFG chain (built once) ──
	prev_qi = None
	last_code = last_name = None
	for i in range(0, cidx + 1):
		op = active[i]
		ending = ("-MTR-SFG" if op.get("output_uom") == "Meter" else "-PCS-SFG") if is_flexo else "-SFG"
		code = f"{subj}-{_bb_code(op.get('spec_name'))}" + ending
		name = op.get("sfg_name") or code
		if not frappe.db.exists("Item", code):
			_create_sfg_item(code, name, fg_item=fg_items[0], item_group=sfg_item_group, stock_uom=("Meter" if op.get("output_uom") == "Meter" else "Nos"))
		_enable_builder_sfg(code)
		if is_flexo:
			_validate_flexo_sfg(code, op.get("output_uom") or "Meter")
		out_qty = flt(op.get("output_qty")) or 1
		in_code = first_in if i == 0 else last_code
		in_name = first_inn if i == 0 else last_name
		per_in  = (flt(op.get("input_qty") or 0) / out_qty) if out_qty else flt(op.get("input_qty") or 0)
		mats    = _per_unit_mats(op) if i > 0 else (_per_unit_mats(op) or extra_materials)
		bn, reused = _make_stage_bom(code, in_code, in_name, per_in, mats, op, prev_qi,
			allow_reuse=not is_flexo, submit=submit, child_boms=child_boms)
		created.append({"bom_name": bn, "item": code, "reused": reused, "common": True})
		last_code, last_name = code, name
		prev_qi = op.get("quality_inspection_template") if op.get("has_quality_inspection") else None

	tail = active[cidx + 1:]

	# ── Per-FG tail ──
	for fg in fg_items:
		if frappe.db.get_value("BOM", {"item": fg, "docstatus": 1, "is_active": 1}, "name"):
			created.append({"item": fg, "skipped": "active BOM exists"})
			continue
		fg_uom = frappe.db.get_value("Item", fg, "stock_uom") or "Nos"

		if not tail:
			# FG consumes the last common SFG directly
			fg_ratio = flt(active[cidx].get("output_qty")) / flt(mfg_qty) if is_flexo else 1.0
			bn, _ = _make_stage_bom(fg, last_code, last_name, fg_ratio, [], {"spec_name": "Assembly"},
			                     prev_qi, is_default=is_default, allow_reuse=False, submit=submit, child_boms=child_boms)
			created.append({"bom_name": bn, "item": fg, "is_fg": True})
			fg_boms.append(bn)
			continue

		p_qi, p_code, p_name = prev_qi, last_code, last_name
		produced_fg = False
		for j, op in enumerate(tail):
			is_fg_op = bool(op.get("output_is_fg"))
			ending = ("-MTR-SFG" if op.get("output_uom") == "Meter" else "-PCS-SFG") if is_flexo else "-SFG"
			target = fg if is_fg_op else f"{_bb_code(fg)}-{_bb_code(op.get('spec_name'))}" + ending
			if not is_fg_op and not frappe.db.exists("Item", target):
				_create_sfg_item(target, op.get("sfg_name") or target, fg_item=fg, item_group=sfg_item_group, stock_uom=("Meter" if op.get("output_uom") == "Meter" else "Nos"))
			if not is_fg_op:
				_enable_builder_sfg(target)
				if is_flexo:
					_validate_flexo_sfg(target, op.get("output_uom") or "Meter")
			out_qty = flt(op.get("output_qty")) or 1
			per_in  = (flt(op.get("input_qty") or 0) / out_qty) if out_qty else 1.0
			bn, _ = _make_stage_bom(target, p_code, p_name, per_in, _per_unit_mats(op), op,
			                     p_qi, is_default=(is_default if is_fg_op else 0),
			                     allow_reuse=(not is_fg_op and not is_flexo), submit=submit, child_boms=child_boms)
			created.append({"bom_name": bn, "item": target, "is_fg": is_fg_op})
			p_code, p_name = target, (op.get("sfg_name") or target)
			p_qi = op.get("quality_inspection_template") if op.get("has_quality_inspection") else None
			if is_fg_op:
				fg_boms.append(bn); produced_fg = True; break

		if not produced_fg:
			# No FG-producer op → final FG BOM consuming the last per-FG SFG
			fg_ratio = flt(tail[-1].get("output_qty")) / flt(mfg_qty) if is_flexo else 1.0
			bn, _ = _make_stage_bom(fg, p_code, p_name, fg_ratio, [], {"spec_name": "Assembly"},
			                     p_qi, is_default=is_default, allow_reuse=False, submit=submit, child_boms=child_boms)
			created.append({"bom_name": bn, "item": fg, "is_fg": True})
			fg_boms.append(bn)

	for _b in created:
		if _b.get("is_fg") and _b.get("bom_name"):
			_apply_bom_calc_fields(_b["bom_name"], _b.get("item"), calculation_breakdown, overrides, mfg_qty)
	return {"created_boms": created, "fg_boms": fg_boms}


def _active_submitted_bom(item_code):
	"""An existing active, submitted BOM for a component item — so a parent can link a sub-BOM
	that was already submitted in an earlier build/session."""
	return (frappe.db.get_value("BOM", {"item": item_code, "docstatus": 1, "is_active": 1, "is_default": 1}, "name")
	        or frappe.db.get_value("BOM", {"item": item_code, "docstatus": 1, "is_active": 1}, "name"))


def _topo_order_boms(names, docs):
	"""Order BOM names children(leaf)-first by dependency: a BOM depends on the BOMs in the set
	whose `item` appears as one of its component item_codes (its sub-assemblies). Guarantees a
	parent is submitted only after the sub-BOMs it consumes — independent of the input order.
	Reject cycles before submitting any BOM."""
	producer = {}
	for n in names:
		producer.setdefault(docs[n].item, n)
	remaining = {n: set() for n in names}
	for n in names:
		for it in docs[n].items:
			p = producer.get(it.item_code)
			if p and p != n:
				remaining[n].add(p)
	order, seen = [], set()
	ready = [n for n in names if not remaining[n]]
	while ready:
		ready.sort(key=lambda x: names.index(x))  # stable within the ready set
		n = ready.pop(0)
		if n in seen:
			continue
		seen.add(n)
		order.append(n)
		for m in names:
			if n in remaining[m]:
				remaining[m].discard(n)
				if not remaining[m] and m not in seen and m not in ready:
					ready.append(m)
	if len(order) != len(names):
		frappe.throw("Circular BOM dependencies found. Correct the chain before submitting BOMs.")
	return order


@frappe.whitelist()
def submit_boms(bom_names):
	"""Submit a set of DRAFT BOMs and auto-link the multi-level chain. The BOMs are ordered
	children(leaf)-first BY DEPENDENCY here (not by the order passed in), so each parent's
	sub-assembly rows (bom_no) are pointed at the child BOMs already submitted in this pass —
	the chain links reliably no matter what order the caller supplies."""
	if isinstance(bom_names, str):
		bom_names = json.loads(bom_names or "[]")
	names = []
	seen_n = set()
	for n in (bom_names or []):
		if n and n not in seen_n and frappe.db.exists("BOM", n):
			seen_n.add(n)
			names.append(n)
	if not names:
		return {"submitted": [], "failed": []}

	docs = {n: frappe.get_doc("BOM", n) for n in names}
	order = _topo_order_boms(names, docs)
	producer = {docs[n].item: n for n in names if docs[n].docstatus != 2}

	item_to_bom = {}   # component item_code -> submitted BOM (children submitted first)
	for n in names:    # seed with any already-submitted BOMs in the set
		if docs[n].docstatus == 1:
			item_to_bom.setdefault(docs[n].item, docs[n].name)

	submitted, failed = [], []
	for name in order:
		bom = docs[name]
		if bom.docstatus == 1:
			item_to_bom[bom.item] = bom.name
			continue
		if bom.docstatus == 2:
			continue
		try:
			changed = not bom.set_rate_of_sub_assembly_item_based_on_bom
			bom.set_rate_of_sub_assembly_item_based_on_bom = 1
			for it in bom.items:
				dependency = producer.get(it.item_code)
				if dependency and dependency != name and it.item_code not in item_to_bom:
					frappe.throw(f"Child BOM {dependency} has not submitted successfully; parent BOM {name} cannot be submitted.")
				child = item_to_bom.get(it.item_code) or (None if it.bom_no else _active_submitted_bom(it.item_code))
				if child and child != it.bom_no:
					it.bom_no = child
					changed = True
			if changed:
				bom.save(ignore_permissions=True)
			bom.update_cost(update_parent=False, from_child_bom=True, update_hour_rate=True)
			bom.submit()
			item_to_bom[bom.item] = bom.name
			submitted.append(bom.name)
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), "submit_boms failed: %s" % name)
			failed.append({"bom": name, "error": str(e)})
	return {"submitted": submitted, "failed": failed}


def _gather_chain_boms(fg_item):
	"""Every active BOM in an FG's sub-assembly tree (the FG BOM + its SFG sub-BOMs), found by
	walking each BOM's component item_codes to whichever items have their own BOM. Returns the
	names (draft + submitted) so the whole chain can be submitted/linked together."""
	fg_bom = frappe.db.get_value(
		"BOM", {"item": fg_item, "docstatus": ["<", 2], "is_active": 1}, "name",
		order_by="docstatus asc, creation desc")
	if not fg_bom:
		return []
	found, stack, seen = [], [fg_bom], set()
	while stack:
		bn = stack.pop()
		if bn in seen or not frappe.db.exists("BOM", bn):
			continue
		seen.add(bn)
		found.append(bn)
		bom = frappe.get_doc("BOM", bn)
		for it in bom.items:
			# A component that has its own active BOM is a sub-assembly — follow it.
			child = frappe.db.get_value(
				"BOM", {"item": it.item_code, "docstatus": ["<", 2], "is_active": 1}, "name",
				order_by="docstatus asc, creation desc")
			if child and child not in seen:
				stack.append(child)
	return found


@frappe.whitelist()
def submit_fg_chain(fg_item):
	"""Submit + link the full BOM chain for one FG (its FG BOM + all SFG sub-BOMs), including
	chains built in an earlier session (when the post-build 'Submit BOMs' button is gone).
	Collects the whole sub-assembly tree and submits it children-first."""
	names = _gather_chain_boms(fg_item)
	if not names:
		return {"submitted": [], "failed": [], "message": "No BOM chain found for %s." % fg_item}
	res = submit_boms(json.dumps(names))
	res["fg_item"] = fg_item
	return res


@frappe.whitelist()
def has_draft_chain(fg_item):
	"""True when the FG has any draft BOM in its chain — drives the 'Submit BOM Chain' button."""
	for bn in _gather_chain_boms(fg_item):
		if frappe.db.get_value("BOM", bn, "docstatus") == 0:
			return True
	return False


@frappe.whitelist()
def get_builder_cost_sheet(source_type, source_name, calculation_breakdown=None, cost_item=None):
	"""Resolve the costing document for the builder's View Costing action."""
	if source_type not in ("Cost Sheet", "Savinda Quotation", "Sales Order", "Product Library"):
		frappe.throw("Unsupported BOM Builder source.")
	source = frappe.get_doc(source_type, source_name)
	source.check_permission("read")
	name = source.name if source_type == "Cost Sheet" else source.get("cost_sheet")
	if name:
		frappe.get_doc("Cost Sheet", name).check_permission("read")
		return name
	items = []
	if calculation_breakdown:
		frappe.get_doc("Calculation Breakdown", calculation_breakdown).check_permission("read")
		items = frappe.get_all("Cost Item Calculation",
			filters={"calculation_breakdown": calculation_breakdown, "parenttype": "cost Item"}, pluck="parent")
	if not items and cost_item:
		frappe.get_doc("cost Item", cost_item).check_permission("read")
		items = [cost_item]
	if not items:
		return None
	parents = frappe.get_all("Cost Sheet Items",
		filters={"item": ["in", items], "parenttype": "Cost Sheet"}, pluck="parent")
	if not parents:
		return None
	# Permission-filtered lookup; prefer the latest live sheet over cancelled copies.
	sheets = frappe.get_list("Cost Sheet", filters={"name": ["in", parents], "docstatus": ["<", 2]},
		fields=["name"], order_by="modified desc", page_length=1)
	return sheets[0].name if sheets else None

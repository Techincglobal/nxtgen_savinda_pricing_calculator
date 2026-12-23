# Savinda pricing and manufacturing handover

**Snapshot 18 December 2026** · Repository `Techincglobal/nxtgen_savinda_pricing_calculator` · Local branch `all-depandancy-app` · HEAD `690ea7b`

## 1. Start here

Savinda estimates printed products, quotes customers, approves finished goods (FGs), builds manufacturing bills of materials (BOMs), plans production, packs and delivers orders. It also develops samples through New Product Development (NPD). The business needs traceability from a customer inquiry to the actual production inputs and selling price. A selling unit, a printing run, a sheet, a reel and a manufactured item can each have different quantities.

This handover combines the conversation, earlier site observations and a read-only source review. **Implemented** means present in this checkout. **Reported** describes a prior observation that may have changed. **Proposed** identifies design ideas without an established implementation. **Pending** marks recovery, verification or a decision. There was no fresh database inspection, deployment or application test run for this document. Frappe Cloud has historically followed `main` after a merge. Check its deployed commit, installed apps, migrations and assets before assuming parity.

**Immediate blocker — pause retries of Create FG for `SQ-202612-00123`.** An external Item insertion hook can commit an Item before the quotation and Product Library links are saved. Two partial Items were previously found. Read section 2 before resuming. The last request about this incident was diagnosis. No data repair or change to the integration was authorized by that request.

| Area | Status in this checkout | Next check |
| --- | --- | --- |
| Inquiry, Offset and Flexo costing, quotation and pricing | Implemented | Reconcile saved costs, display precision and quotation tiers on real examples |
| Combined products, variant FGs and BOM Builder | Implemented | Verify permissions and external Item hooks with CS and BOM users |
| Gang printing | Implemented in `690ea7b` after `f9677c1` and `0b1c347` | Complete real quotation-to-production test after incident recovery |
| Production Plan (PP), packing and delivery | Implemented | Verify active workflow, installed custom fields, transfer totals and PDFs |
| NPD, GMG samples and handover | Implemented | Verify warehouses, units, stock and workflow on target site |
| External Item sync isolation and duplicate recovery | Pending, separate repository | Coordinate with integration and infrastructure owners |

## 2. Open incident and safe recovery

**Reported on 17 December.** Creating the front label FG from Savinda Quotation `SQ-202612-00123` raised an Error Log Title length error (140 characters). The supplied response contained a Cloudflare managed browser challenge at `api.sgs.savinda.lk/auth`. The integration expected a machine authentication response. The HTML appeared in the title because the error logger used positional arguments. The pricing name and artwork fields do not explain this message.

**Source path confirmed in the local checkouts**

1. Pricing `api/manufacturing.py` → `create_fg_item` → `api/fg_approval.py` → `insert_pending_fg` calls `item.insert()`. Product Library upsert and quotation linking still have to finish.
2. Separate app `apps/nxtgen_savinda_integration`, observed at `56de29b` on `main`, registers Item `after_insert` → `api/item.py` → `sync_item`. When Savinda Integration Settings is active, `api/client.py` calls the inventory Item endpoint `inventory-item/Nxt`.
3. `api/logger.py` → `create_log` commits on the caller’s transaction before authentication. `api/auth.py` → `login_and_cache` receives the challenge. `frappe.log_error(response.text, "External API Login Failed")` puts the response in the title on this version. Failure logging can also commit. An exception can therefore leave a persisted Item without Product Library or quotation links. Check other Item creation paths including SFGs and samples for the same exposure.

**Previously observed evidence** on the restored site, to recheck before acting

| Record | Observation |
| --- | --- |
| `COST-26-12.120772` | Together `CI-26-12.120777` / `mvld2mcrnr` for 60,000. Front `CI-26-12.120778` / `ppt06h3ktc` and Back `CI-26-12.120779` / `rqdp0usnnk` for 30,000 each |
| `FLX-FLX-000095` and `FLX-FLX-000096` | Two disabled, approval-required front Items. No corresponding library, BOM or stock ledger entries found then. Quotation FG links were empty |
| Savinda API Log `odqhdskh71` and `oqqkm4il2l` | Failed. The latter matched the challenge. The displayed Error Log `oqt8t19ktv` was not found in that check |

**Proposed remediation, pending authorization**

- Verify the affected environment, external inventory records and Cloudflare security events with the service owner. Restore supported server authentication with a narrowly scoped policy. Keep secrets and raw challenge bodies out of logs and chat.
- In the integration app, use short named `title=` and sanitized `message=` arguments. Remove commits from the caller's transaction. Queue external work after successful commit, with durable status, idempotent retries and failure tests. Changing the log title alone leaves the transaction hazard.
- Inventory both Items, links, approvals, ledger, ordering and remote references again. Agree which record to keep. Recover its complete library, quotation line links and normal approval, then reconcile the duplicate with authorization. **Link Existing Item alone does not guarantee reconstruction of the library.** Avoid blind deletion, renaming, force enabling or creating another front FG. Preserve unrelated edits in the integration repository.
- Recheck Back before creating it. Verify both sellable FGs and the shared calculation, then run section 8. Previous isolated tests suppressed external sync and commits.

## 3. Architecture, repository and data model

The working directory is a Frappe Bench. The Git project and this document are under `apps/nxtgen_savinda_pricing_calculator/`. In paths below, `P` means `nxtgen_savinda_pricing_calculator/` inside that repository and `M` means `P/nxtgen_savinda_pricing_calculator/`. Paths starting `api/` or `public/` are relative to `P`. Python RPCs normally start with `nxtgen_savinda_pricing_calculator.api`. DocType module paths contain the package name twice.

- Local source versions were Frappe 15.123.1 and ERPNext 15.123.0. App version 0.0.1, Python ≥3.10 in `pyproject.toml`, Flit build. Use the bench environment. Site and Cloud runtimes may differ.
- Frappe Documents and child tables in MariaDB, Python controllers, whitelisted RPCs, Desk form scripts, Vue 3 global from unpkg, Redis queues, Jinja and PDF generation. The calculator page serves both print types.
- `P/hooks.py` is the integration index. See `doc_events`, `doctype_js`, `app_include_js`, `jinja` and both override maps. `P/install.py` owns site setup. `M/doctype/<slug>/` holds JSON schema, controller, form JS and some tests. `M/page/` holds calculator and BOM Builder pages. `M/print_format/` holds template JSON.
- `public/js/opportunity.js`, `sales_order.js`, `production_plan.js`, `delivery_note.js` and `item.js` extend ERPNext forms. Shared assets include `offset_calculator.js`, `fg_pl_dialog.js` and `pricing_rule_dialog.js`. Inspect both the page and shared assets when debugging a popup.

### Record relationships

| Owner or source | Links and data to follow |
| --- | --- |
| Opportunity (Inquiry) | Customer, type, exact quantity or range, dimensions, board/paper, operations, TIEP, VAT, remarks, gift/page rows. Some fields are site customizations |
| Cost Sheet | `inquiry`, `pricing_list` (Cost Sheet Items), operations, `qty_breaks`, bundle fields. `pricing_list[].item` links to the unusually capitalized DocType `cost Item` |
| cost Item | `calculations` → Cost Item Calculation → `calculation_breakdown`. Inspect actual child links and parent before choosing a calculation |
| Calculation Breakdown (CB) | `ui_state` JSON holds saved form, spec selections, machines and results. Inspect `calc_result`, including sheet, cost rows and pricing, and older snapshot fallbacks |
| Savinda Quotation (SQ) | Cost Sheet, inquiry, customer and currency. Savinda Quotation Item rows carry price/quantity, costing references and `finish_good` |
| Item and Product Library (PL) | `fg_item`, `quotation_no`, `pricing_quotation_item`, `cost_item`, `calculation_breakdown`, customer, artwork, technical values and Product Library Finishing children |
| BOM and BOM Item | Output item and batch quantity, input quantities, stock UOM conversions, child BOMs, operations, costs, technical and gang allocation fields |
| Sales Order (SO) → Production Plan | SO Item identity matters even for repeated item codes. PP has ticket, type-specific planning, assembly, subassembly, tolerance and raw material tables |
| NPD Request | Inquiry/quotation, technical fields, finishing rows, `required_materials`, `sample_fg`, `sample_bom`, `sample_batch_signature`, `sample_work_order`, `gmg_stock_entry`, production status |
| Packing → Delivery Note (DN) | PP and packing references, delivery quantities and zero-rate extras. ERPNext Sales Order links remain available |

Frappe child rows use `parent`, `parenttype`, `parentfield` and `idx`. Use the persistent child `name` for exact links. A document in Python can require `row.get("field")` instead of subscription. Check installed metadata as well as repository JSON. Draft, submitted and cancelled are `docstatus` 0, 1 and 2. Workflow state and business status are separate.

## 4. Inquiry through saved costing — implemented

1. Create the Cost Sheet from Opportunity. `api/quantity_range.py` retains Exact or Range and validates bounds. For 10,000–15,000 the estimator can cost 13,000. The quotation presents the inquiry range and an indicative rate based on the exact run. The SO checks the final quantity against the identified quotation row.
2. `api/tax_status.py` carries TIEP/non-TIEP and VAT status through costing to quotation. TIEP maps to duty free, otherwise duty paid. Keep user-entered values where the mapping is a fallback. Show tax and inquiry material guidance in the calculator and creation dialog. Quotation creation also takes inquiry remarks.
3. For gifts, calendars and books, `api/inquiry_combined_costing.py` preview/create uses Gift Box Types or Page Types. Editable descriptions, component quantities, board, colours and individual finishings guide pricing rows. The estimator adds calculations manually to choose raw materials, actual cut sizes, cuts and ups. Combined costing does not automatically turn on bundle quotation.
4. `M/page/offset_calculator/offset_calculator.js` and `api/offset_calculator.py` implement `get_specs`, `calculate`, `save_costing`, `load_costing` and `get_calc_switcher`. The page includes remarks, finishing selection, material and ink details, splits, quantity alternatives and finishing variants. A split is a set of runs within a calculation. A quantity break is another price scenario. A finishing variant can become another FG.
5. For duplicates inspect `duplicate_cost_item`, `copy_calculation` and `isolate_calculation_for_cost_item`. Retain split quantities, prevent excessive totals and keep each editable calculation isolated. For stale prices trace `sync_cost_item_unit_cost`, the persisted pricing row and switcher response in order. Cost and selling values should reflect the saved Cost Sheet row, including negotiated below-cost prices. Quotation value is separate. Match by links before quantity, since two rows can share a quantity.
6. Cost Sheet submission rejects multiple linked breakdowns for a cost item. This guard alone does not guarantee one exists. Submission attempts to submit linked drafts and reports failures. For historical duplicates `api/calculation_links.py` → `resolve_breakdown` prioritizes usable data, positive unit cost and selected specs, then preferred/order fallbacks. Verify links and CB documents separately after removing a row.
7. Active linked quotations (docstatus below 2) block Cost Sheet cancellation. In `M/doctype/cost_sheet/cost_sheet.py`, `on_cancel` cancels linked submitted CBs and `after_insert` calls `_amend_linked_cbs` on an amendment. `_sync_bom_remarks` propagates pricing-row BOM remarks to the linked cost item. Never refresh historic costs wholesale to fix a display issue.

## 5. Calculation rules and configuration — implemented

### Offset

`api/offset_calculator.py` → `_calc_sheet` applies calculations per positive split, otherwise to the total. Use fractional percentages in the equations. Let `q` be the run quantity, `U` the full sheet ups and `C` the number of cuts.

| Step | Regular sheets | Two cut sizes, full sheet first |
| --- | --- | --- |
| Net cut sheets | `ceil(q / max(floor(U / C), 1))` | `ceil(q / U) × C` |
| Initial waste in cuts | `max(ceil(net × configured percentage), minimum cuts)` | Same rule |
| Full sheets | `ceil((net + waste) / C)` | Same rounding |
| Gross cut sheets | `net + waste` | `full sheets × C`, so effective waste includes rounding |

The second path requires both positive `cut_sheet_l_2` and `cut_sheet_w_2`, valid ups and at least two cuts. Preserve the second size through CB, PL and BOM. Sum run results after applying each run’s waste. In calculator results `req_cut_sheets` includes waste. PP uses different field meanings, see section 9.

- Manual Per Cut Sheet and Per Full Sheet costs include waste. Machine Cycles scales machine running time. Ink consumption uses its own coverage and quantity calculation.
- Plate and similar dependent rates use Offset Spec Cost Fact with `rate_source = Selected Machine Rate` and `machine_source = Parent Spec` when the press is selected on the parent. Check Cost Fact Machine Rate, Offset Machine, enabled state, spec specificity, priority and latest applicable valid-from date. Blank bounds are open.
- Important masters include Costing Configuration, Cost Fact and its details, Offset Spec, Offset Machine, Offset Printing Machine, Offset Ink, Flexo Ink, Flexo Foil and wastage bands.

### Flexo

Use `_calc_flexo` and `_flexo_wastage_settings`. Widths, product dimensions and gaps are in mm, length in metres, area in m².

- Printable margin comes from Costing Configuration `no_color` or `has_color` with 10 / 24 mm fallbacks. Ups are at least one, using integer `(reel width − printable margin) / (product width + product margin)`.
- Material wastage width = reel width − [ups × (product width + product margin) + printable margin].
- Net length = `q / ups × (product length + gap) / 1000` unless a positive reel length override applies. Net area = length × reel width / 1000. This excludes waste.
- Choose the configured percentage band and check spec Wastage Overwrite. The highest applicable override replaces the percentage. **Add setup metres before taking the minimum**. Waste length = `max(setup + net length × percentage, applicable minimum)`.
- Defaults for 1–2 colours are 100 m and for more than 3 colours 250 m. Exactly 3 and zero use the normal calculation without a floor. This supersedes an earlier request to include three. Check the site's configurable bands and migration patch.
- Waste area = waste length × reel width / 1000. At 250 m and 250 mm this is 62.5 m². Total area = net + waste. Do not add setup again. `flexo_foil_area_basis` selects Net Reel Area or Total Reel Area for applicable foil/automatic varnish costs. Check foil-specific factors. A general die-cutting basis switch remains unconfirmed.
- The Flexo UI starts extra production cost at zero. Inspect saved inputs if older records have an extra percentage.

### Pricing

Sum material, preparation, production, outsourcing and applicable extras, then divide by output quantity. Include SSCL where enabled at the appropriate pricing stage and VAT after the selling calculation. For a pre-margin basis of 45 and 25%, Offset markup gives `45 × 1.25 = 56.25`. Flexo margin gives `45 / (1 − 0.25) = 60`. Preserve precision until the correct display or saving step. Use the saved fields for reconciliation.

## 6. Quotation, FG approval and pricing — implemented

### Commercial quotation

- Read `M/doctype/savinda_quotation/savinda_quotation.py` and its JS. `find_live_quotation` and `_check_single_live_quotation` guard against concurrent live business quotations for the same sheet. `_fetch_from_cost_sheet` and `_fetch_from_inquiry` populate rows and customer information. `_apply_common_material` uses `api/offset_calculator.py` → `resolve_common_material_name` as a fallback. Preserve a manually changed material.
- At creation `_fetch_creation_exchange_rate` uses the ERPNext selling exchange rate on the quotation date, LKR per unit of foreign currency in this setup. Base currency uses 1. Missing or invalid foreign rates require a valid Currency Exchange entry. `_sync_item_currency` keeps `base_selling_price` as the LKR anchor. `selling_price = base_selling_price / conversion_rate`. A genuine manual edit updates the anchor using the selected rate. Avoid deriving cost comparisons from rounded USD display values.
- `_apply_lowest_profit_margin` sets header `profit_margin` to the lowest current row percentage on edits, additions and deletions. Offset uses `100 × (LKR sell − cost) / cost`. Flexo divides by LKR sell. Zero-priced positive-cost rows must still affect approval. The seeded workflow permits direct submission at ≥10%, otherwise routes to Quotation Approver. Check the active site workflow before changing thresholds.
- `quote_by_pieces` and `price_basis_qty` allow a submitted quotation to display a group price, default group 1,000. Check the header and currency precision (base 2, foreign 4) using the Jinja helpers. SO and rules use **per-piece** rates.
- Submission sets the inquiry to Quotation. Marking Won updates it to Converted, Lost updates it to Lost. Accepted keeps it at Quotation. Cancellation reopens the inquiry and attempts cancellation of the linked submitted sheet when no other submitted quote uses it. Review the cost-sheet guards and cascade before cancelling.

### Finished goods and Product Library

1. From a saved eligible quotation, use Manufacturing → Create / Link FG Items. Inspect `M/doctype/savinda_quotation/savinda_quotation.js`, `public/js/fg_pl_dialog.js`, `api/production_plan.py` → `get_cost_item_fg_defaults` and `api/manufacturing.py`. The grouped UI uses item names to cover multiple price rows. Skip non-sellable calculation rows. The button is hidden when relevant rows are already linked.
2. Choose an existing Item or create an FG. Review customer, department, artwork, editable finishing table, product size, colours and ups. Technical fields vary by type. Offset keeps sheet dimensions. Flexo includes cylinder teeth, repeat count/gap, across ups, up margin, slit, winding direction, pieces per roll and core size where available. Check quotation and costing defaults, then the actual `_upsert_product_library` payload. Existing-item linking and creating a full new FG have different side effects.
3. Require artwork number for an ordinary FG and for every variant. Main artwork is optional for a variant template. The first variant may occupy the quotation row while additional FGs are found via library links. Check `_link_fg_to_rows` and `link_quotation_fg_items` for the constrained submitted-document update, modified timestamp and permissions. Reload the SQ and verify persisted child links. Do not grant general amendment or costing write access to solve a linking problem.
4. A normal new commercial FG starts disabled and pending review. `api/fg_approval.py`, FG Approval Settings and the PL form handle role-based notifications, email templates, return, resubmission, pricing checks and `review_fg` activation. Keep ordinary ERPNext Item creation independent. Sample, component and builder SFG activation are narrowly scoped exceptions.
5. Artwork validation is a separate business concern. Inspect `api/artwork.py` → `validate_fg_artwork`, PL state and the site's roles for approval/reuse. The earlier request for a mandatory PP artwork gate is **unverified** in the current PP submit hooks. Check the deployed workflow before claiming it is enforced. Cost Sheet artwork status is separate.

### Pricing rules and Sales Order

- Approval and the rule editor use different quantity sources. `check_pricing_for_approval` checks today's active positive rules for the FG/customer at the linked cost item's quantities or `bundle_quantities`. If the quotation tiers look correct but approval still fails, compare these sets. Reviewers can return a Pending Validation FG with remarks. The creator, CS or reviewers can resend a Returned for Correction FG. The configured approver checks mandatory PL fields and matching Item links before enabling it.
- Manage Pricing Rules on Product Library uses `api/pricing_rule.py` → `get_quotation_price_tiers`. Use the linked quotation and `pricing_quotation_item` to identify the intended product group. Legacy library records with a quotation but no row link may show **all quotation rows**. Review carefully before saving, especially with several products. Check cancelled/Lost documents and duplicate quantities. In a selected group the last rate at a repeated quantity wins. `get_qty_price_tiers` is a separate costing-based path.
- Review editable currency, exchange rate, unit cost, per-piece rate, customer, dates and priority, then `create_qty_pricing_rules`. For integer quantities 8,000 and 9,000, use 8,000–8,999 then 9,000–unlimited (max 0). The next minimum less one avoids overlapping inclusive ranges. A blank customer broadens applicability.
- SO validation calls `enforce_sales_order_pricing`. Missing applicable automatic pricing can set a costing FG's rate to zero. `validate_sales_order_fg_rates` blocks submission for zero, negative or nonfinite rates on covered lines. Check customer, currency, validity, priority and quantity before editing Item Price. Packing extras on DN have a distinct zero-rate rule.

## 7. Gift boxes, books and calendars — implemented assembly model

A bundle sells **one assembled product**. A gang run makes **several separately stocked products**. A PP consolidation is a third mechanism for sharing planning totals. Choose the model before costing.

1. Enter component descriptions, materials and finishing on the inquiry. Create Combined Costing, edit the rows and save each component calculation. Example `COST-26-10.00643-1` uses component factors 1 and 2 for a 1,000-unit bundle.
2. On the sheet set `custom_quote_as_bundle`, name, quantity and UOM. Load `custom_bundle_components` (Costing Bundle Component), review the calculation link and `qty_per_bundle`. `api/costing_bundle.py` and the Cost Sheet JS calculate preview unit cost as the sum of component unit costs × required quantity plus assembly/packing unit cost. Selling uses component selling prices and the separate assembly selling add-on. Multiply each by bundle quantity for amounts. Avoid adding the aggregate itself into the assembly fields.
3. Quote one bundle with distinct finishings and component specifications. Use `api/quotation_bundle_fg.py` for the quotation-scoped CS flow without redirecting CS to a restricted Cost Sheet. Components are enabled for manufacture without individual commercial approval or pricing rules. The sellable parent retains approval and pricing.
4. Build each component BOM as needed, then assemble the parent with the correct component quantities. Verify component FG links and a submitted assembly BOM before loading PP. An error asking for component FGs and a submitted assembly BOM indicates these prerequisites need checking. Do not assume generating Items also creates an assembly BOM.

## 8. BOM Builder and gang printing

### Standard builder — implemented

- `M/page/bom_builder/bom_builder.js` and `api/bom_builder.py`. Start from SQ, SO, Cost Sheet or enabled PL FG. `get_bom_context` resolves direct quotation links, costing references and extra PL FGs including variants. View Costing routes to the sheet. Check `_find_cb_for_fg`, `search_cb_for_fg` and the valid breakdown resolver if operations are missing.
- `get_bom_data` initially loads saved costing quantity, sheet/area, base material, operations and waste. A deliberate recalculation can use PL technical data, costing fallbacks and user edits. Distinguish this from changing the saved estimate. `_builder_splits` rescales Offset split quantities proportionally with integer remainder distribution and per-run waste when total changes. Check whether recalc is required before building.
- Choose actual stock materials and UOMs. Only the base material should prefill as a stock input. A Cost Fact rate item may be a costing proxy. `get_uoms` and `_to_stock_uom` use ERPNext UOM configuration. Select operations and workstations, review extra materials, Split to Item Unit and Output FG. Check BOM Builder Config when saved operation choices differ. Select the site's WIP/SFG group in the header.
- Flexo Product L means product length. `_flexo_repeat_basis` uses `repeats = quantity / ups`, `gross metres = gross m² / (width mm / 1000)`, `metres per repeat = gross metres / repeats`. 10,000 labels at four ups means 2,500 repeats. Film is area-based, early SFGs use metres, the split changes output to pieces and the FG is in Nos. Preserve setup and waste once. Check Item UOM conversions for local spellings such as `M2` and `sqmt`.
- `create_bom_chain` or `create_multi_bom` builds the stages. Inspect `_create_sfg_item` and `_enable_builder_sfg` for the site's Item workflow and Enable transition. `_insert_builder_bom`, `submit_boms` and `submit_fg_chain` handle bottom-up submission and costing. Verify default/active status and component quantities after a revision. Read BOM output quantity before interpreting an input quantity as per unit or batch.

### Gang printing — implemented locally, pending end-to-end acceptance

`api/gang_printing.py` → `prepare`, `allocation`, `build`, `fg_fields`, `plan_values` and `validate_plan`. Both Offset and Flexo are covered. This is the shared-run design chosen after discussing a disassembly alternative.

1. In the incident example, skip the Together row when creating FGs. Keep its 60,000 calculation as the common source. Front and Back are separate enabled, stock, non-template FGs in Nos, 30,000 each. A skipped unlinked row may leave the creation action visible.
2. In the builder select both FGs, shared calculation, Gang ID and quantities. Positive whole quantities must sum to the run and occupy whole positions across the ups. Use the combined calculation's base material, quantity and stock UOM. Recalculate if the total changed. For existing active BOMs choose Create as Variant and review the default selection.
3. The builder shares intermediate stages and allocates gross material and waste by quantity ratio. Batch quantities preserve precision. Inspect `custom_gang_run` (JSON including a run key and expected quantities), `custom_gang_calculation`, `custom_gang_fg_qty`, `custom_gang_material_qty` and `custom_gang_wastage` on BOM and the corresponding planning fields. The visible Gang ID alone does not define membership.
4. Include all FGs of that run in one PP. Manufacturing Planning and Assembly Items must each match the expected quantities by FG. Reject partial or incompatible runs. Use a recalculated BOM variant for a different mix or total. Check gang validation at confirmation, material fetch and submission. Avoid independently applying full setup to each FG.

**Prior isolated regression example.** A rollback test with two stand-in FGs reported four submitted BOMs, two shared SFG stages at 2,202.6248 m and 1,101.3124 m per FG. Each share was 275.3281 m² including 80.0656 m² waste. Combined `FLX-BDP-000183` usage was 550.6562 m² including 160.1312 m² waste. Test ink and varnish were 1.65 kg each. An 80,000 recalculation returned 713.375 m². These are comparison values for that setup. They do not establish real FG creation, stock posting or Cloud deployment.

## 9. Production Plan — implemented

Read `public/js/production_plan.js` alongside `api/production_plan.py`. A PP with custom job-ticket fields is different from the legacy Job Ticket DocType. Trace `custom_ticket_type` and `custom_pricing_type` separately.

### Getting items and quantities

1. SO → `get_sales_order_planning_items` / `create_plan_from_sales_order`, with `api/production_plan_coverage.py`. The first selection lists eligible rows. Subsequent selections show uncovered SO lines/quantities. Filter on the remaining `custom_gang_id` values. Choose one combined plan or separate PPs for selected rows. Check existing PPs when no rows remain.
2. Job Ticket Items (`custom_ticket_items`) can be split with `split_job_ticket_item`, for example 1,675 into 1,600 and 75. Preserve the total and SO references. `get_manufacture_fg_list` and `add_planning_items` use ticket selections. The custom popup's Consolidate Sales Order Items option puts shared Offset full/cut/waste totals on the first row only. Keep per-item cuts, ups and descriptions. Tolerance material has its own table. Do not add tolerance to the ordered line.
3. `add_bom_items_for_manufacture` loads the relevant first-level manufactured items for an assembly. Avoid exploding every SFG into the job ticket. Preserve parent/component relationships and use the gang path for shared runs.
4. The **standard** Get Finished Goods for Manufacture action is overridden through `api/production_plan_controller.py` → `PricingProductionPlan.get_items`. On pricing drafts it validates the selected planning table, replaces `po_items`, clears references and subassemblies and recalculates planned quantity. Re-fetch subassemblies afterwards. Ambiguous multiple SO row links require separate plans. Initial source mapping and ordinary ERPNext plans use the parent implementation.
5. `custom_offset_planning` uses Production Planning Item. `custom_flexo_planning` uses Flexo Production Planning Item. `get_planning_row_details`, `api/planning_bom_details.py`, `get_pp_library_specifications` and `_refresh_manual_planning_rows` support manual and fetched rows. Check FG, selected BOM, quantity and PL fields after an edit. Track base material on the applicable table. Machine selection uses Workstation.
6. Offset `required_cut_sheet_qty` is net. `cut_sheet_qty` is gross including waste for updated rows. Check `cut_sheet_qty_includes_wastage` and consolidated flags for older plans. Full sheets round gross cuts up by cuts per full sheet. Editing full sheets derives gross cuts by multiplication and net by subtracting waste. Flexo reel length in metres = required area in m² × 1,000 / width in mm. Gross area already includes waste.

### Workflow and validation

These are seeded transitions. Installed workflows can differ.

| Action | Role and resulting state | Checks |
| --- | --- | --- |
| Send for BOM | CS Team → BOM Validation | Start from Draft |
| Confirm BOM | BOM Team → Supply Chain Validation | `validate_confirm_bom` requires the relevant manufacturing table, Assembly Items (`po_items`) and Sub Assembly Items (`sub_assembly_items`). Check gang completeness |
| Validate Stock | Supply Chain → Approved | `validate_stock_materials` requires Raw Materials (`mr_items`) and every row as Material Transfer. Approved remains a draft |
| Submit Plan | Manufacturing User → Submitted | Date, conditional production details and gang validation run on submission |

- Reject BOM and Reopen cover correction. Check workflow history, PP before-save/update hooks and comments when tracing generated stock-validation text.
- CS supplies `custom_req_date` on the PP. Require it at submission. It drives expected `exp_date` across ticket and planning rows and `custom_exp_date` on assembly rows. Product `expiry_date` is a different value.
- Both types require Color Reference. Flexo also requires Sheet or Reel packing and Core Size. Reel requires winding direction and positive Pcs per Roll. The winding guide expects `/files/Windings.png` on the site.

### Raw materials and transfers

- ERPNext `get_items_for_material_requests` is overridden by the same-named function in `api/production_plan.py`. It calls ERPNext first, then replaces each base material result with one quantity per Item from the active planning table. Different boards stay separate. Other materials retain ERPNext BOM results. Avoid adding the old percentage wastage on top.
- The initial Material Request (MR) follows ERPNext. After a submitted MR, `get_base_material_request_rows` and `create_base_material_request` support an additional draft Material Transfer for selected FG quantities and editable positive base-material quantities. Required-by date is at least today's transaction date.
- `api/manufacturing.py` → `validate_base_material_transfer_cap` limits applicable Work Order/PP Material Transfer for Manufacture stock entries using planned full sheets plus re-issue count. Distinguish the requested amount from permission to transfer it.

## 10. NPD, sample manufacture and GMG — implemented

Start with `M/doctype/npd_request/`. Source methods in `api/production_plan.py` include `create_npd_request_from_inquiry`, `create_npd_request_from_quotation` and `create_npd_request_from_cost_sheet`. Technical details belong to NPD Request. Keep the commercial PP and artwork workflow separate.

- `npd_request.py` → `before_insert` uses explicit company, then user's default, then Global Defaults. Inquiry dimensions supply missing size, board supplies material and finishing rows are copied when empty. Enter technical fields by type. Offset uses full/cut sizes, counts, cuts and ups. Flexo uses reel, repeat and across details. Fill the required-material table with real stock Items, UOMs and total batch quantities.
- The operating guidance was about 50 cut sheets for unprinted Offset and 200–300 for printed samples. Flexo may use leftover stock and Digital may use department bulk stock. These are planning guidelines. Account for consumption through actual warehouses and stock Items. Replenishment is a separate stock decision.
- CS sends for Pending NPD Approval. NPD Approver approves and submits or rejects for reopening. `before_submit` requires Approved and runs type-specific validation. `sample_manufacturing.py` checks the department, company, positive sample quantity, enabled raw-material stock Items in the correct hierarchy, quantities and conversions.
- For non-GMG, approval creates/reuses an enabled sample FG under `sample-fg` and a submitted active default single-level BOM. Carry department and NPD identity. The specific sample activation exception does not change general Item workflow. Output `sample_qty = 20 Nos` with 50 Sheets and 0.5 Kg means exactly those totals for a 20-unit order. No automatic SFG chain, commercial FG substitution or automatic manufacture MR.
- On the approved document, Create Work Order selects enabled company warehouses and inserts a draft against `sample_bom` and `sample_fg`, flagged `custom_is_npd` and `custom_npd_request`. `create_work_order` is a **document method**. Invoke it through the document rather than a module-level RPC. Link/reuse the existing noncancelled order. Submit and manufacture through ERPNext. See `production_status.py` and Work Order / Stock Entry hooks for completion updates.
- Batch signatures detect changed inputs. Revise the NPD and its manufacturing documents through the authorized process. Preserve submitted BOM history. `complete_sample_manufacturing` uses a row lock and savepoint for interrupted approvals. Audit any partial Items and the integration issue first.
- `enable_npd_sample` is the explicitly authorized NPD-only exception to Ledger and Supply Chain Item verification. With an active Item workflow it requires one unambiguous enabled draft state. It checks the group and department and records a comment. `submit_with_workflow` requires a permitted direct submission transition if a BOM workflow exists. Separate approval stages can block automation.
- GMG uses `gmg.py` and a separate approved sample FG/Repack path. Pre-Press records actual printed length in inches and the material. Width is fixed at 24 in. `area = 24 × length` in `sqins`. `gmg_rate_per_sqi` defaults to LKR 4.60 per square inch. `gmg_cost` is the calculated print cost. Stock valuation and Item UOM conversion are separate. `create_gmg_repack` links the Stock Entry. Submission updates Printed. `confirm_gmg_handover` records internal handover without dispatch. Inspect cancellation and `revise_gmg` before retrying. A Price List as the GMG cost source was discussed and remains a proposal.

## 11. Packing, dispatch and print formats — implemented

- `M/doctype/packing/packing.py` and the Packing JS own packing details. Stock User sends Packing Draft to Pending Packing Approval. Normal preparer editing is locked. Approval submits. Reject & Reopen returns the draft for editing. Standard cancellation remains separate.
- `public/js/delivery_note.js` selects PP and its eligible packings. Keep native SO links. `enforce_packing_extra_rates` ensures separately added extra rows have zero rate. `mark_packings_delivered` handles submit/cancel.
- `api/dispatch.py` → `build_dispatch_payload` groups physical `stock_qty` including extras by Packing `job__npd_number` (PP). Reject missing packing and mixed stock UOMs for one job. DN is `dispatchNumber`, PP is `jobNumber`. The submitted save/update path queues POST `/dispatch` after commit. Cancellation queues PATCH `/dispatch/status/dispatch-number/{DN}` with cancelled status. Check existing production tracker settings, logs and deduplication before replaying. No automatic retry is promised. This integration is separate from section 2. Do not call live endpoints from tests.
- The registered `queue_delivery_note_sync` skips returns, drafts and sites without enabled Savinda Production Tracker Settings. It enqueues `sync_delivery_note` on the short queue. Workers take a Redis lock per DN. `_send_logged_dispatch` handles the outbound audit and duplicate-success check. Avoid calling the worker directly inside document hooks because the outbound logger commits.
- `M/utils/jinja.py` exposes `get_ticket_print_data`, `get_cb_print_data`, `get_cb_finishings`, `get_quotation_price_basis`, `get_quotation_print_rate`, `get_npd_print_data`, `get_npd_ticket_barcode` and `get_aod_data` through hooks. Compare the actual site Print Format HTML with the repository JSON by **exact name**, including any copied suffix.
- Job tickets prefer the applicable PP planning data. Check ticket/assembly fallback rows and BOM, PL and SO enrichment for missing values. Assembly lines can contain `line_item_bk` children for geometry. Check unique header base materials, consolidated other raw materials, gang totals and duplicated board filtering. Offset size column uses variant where present, header holds actual product size, and Exp Date uses expiry. Flexo length should reconcile to gross area and width. Quotation Offset size falls back to product size.
- Relevant formats include Product Costing Summary, Savinda Quotation and combined layout, Offset/Flexo Job Ticket, NPD sample tickets by type and AOD with letterhead spacing. Earlier failures included unavailable `frappe.parse_json` in sandboxed Jinja, stale formats, landscape issues, unpatched Qt warnings and `wkhtmltopdf` HostNotFoundError even for Standard. Inspect rendered asset URLs, DNS from the PDF process and the PDF binary before editing templates. Verify `MFG-PP-2026-00006-1` if available. Production PDF behavior remains unconfirmed.

## 12. Installation, configuration and engineering rules

- Work in the pricing repository. Keep changes independent of `nxtgen_costing` and `nxtgen_manufacturing`. No ERPNext or Frappe source edits. Inspect actual custom fields supplied by companion apps such as `savindha_nxtgen`. Verify hooks from other installed apps and site Server Scripts, especially on Item, BOM, PP and Stock Entry.
- `P/install.py` runs before/after install and migration. `fixtures = []` in hooks is intentional. Installation uses ordered, missing-only seeding for roles, item groups, rate Items, Cost Facts, machines, ink, specs, configuration and selected UI. `apply_install_only_configuration` is an explicit one-time repair. Keep customer-edited rates, master records, saved CB snapshots and workflow changes intact.
- Migration ensures roles, custom fields, property setters, sample group, GMG defaults, approval and bundle setup, and missing workflows. Inspect `_migrate_offset_cut_sheet_totals` for legacy PP backfill and `P/patches` for Flexo minimum changes. Review before migrating a production copy. Avoid running legacy conversion utilities as routine fixes.
- **Print templates can be overwritten.** `CODE_PRINT_FORMATS`, `_sync_code_print_formats`, quotation layout upgrades, Offset variant/expiry updates and the combined format refresh are active. Earlier requests to avoid sync were superseded by allowing managed layout updates. Export site-only customizations before migration. Confirm the actual format after migration, including sync errors.
- Confirm Company and department defaults, LKR base currency, selling exchange rates, stock/WIP/FG warehouses, raw material hierarchy, Item UOM conversions, costing masters and workstation mappings. Configure approver roles, notifications, email templates, background workers and asset access. Check the Vue CDN, print fonts and images. Keep credentials in the site's approved settings.
- Follow nearby Frappe v15 controller and event patterns. Use tabs, double quotes and the project's Ruff settings (110 columns). Validate on the server, restrict whitelisted methods, check document and role permissions, validate child ownership and use parameterized queries. Keep UI feedback and server formulas aligned. Scope exceptions narrowly. Avoid manual commits in document hooks, broad permission bypasses or direct changes to submitted commercial history.
- For idempotency, lock the source, reload and check existing links. Handle duplicate retries, rollback and cancellation. Schedule external effects after a successful transaction. Test with integration calls safely replaced. Never copy site configuration, tokens, challenge responses, personal contact details or raw production payloads into documentation or fixtures.

### Operational checklist

The commonly used development restore is `savinda-restore.local`. `savinda.local` was also used. Confirm the site and installed apps before any work. Use an isolated disposable test site with the pricing app and matching metadata for tests. The commands below are examples from the bench root. Replace placeholders before use.

```sh
git -C apps/nxtgen_savinda_pricing_calculator status --short --branch
bench version
bench --site <development-site> list-apps
bench --site <test-site> run-tests --app nxtgen_savinda_pricing_calculator
bench --site <test-site> run-tests --module nxtgen_savinda_pricing_calculator.api.test_gang_printing
node --test apps/nxtgen_savinda_pricing_calculator/nxtgen_savinda_pricing_calculator/public/js/tests/*.test.js
```

For an authorized release, back up the target and site-specific formats, review the branch diff, migrate a staging copy, build assets with `bench build --app nxtgen_savinda_pricing_calculator`, run `bench --site <site> migrate` and `bench --site <site> clear-cache` in the appropriate deployment process. Refresh workers/web processes and browser assets. On Cloud confirm the merged commit and successful build/migration in the deployment dashboard. A previously failing FG dialog worked after a cache clear. Cache clearing cannot repair missing records or an unavailable external service.

## 13. Pending work, testing and next-session priorities

1. **Highest priority** — resolve section 2 with the integration owner. Verify the database and external system before approving any recovery action. Reproduce failure safely on an isolated site and assert no partial links or duplicate Items on retry.
2. **Gang acceptance** — verify quotation skip/grouping and variant behavior with CS permissions. Build the real two-label case after recovery. Reconcile PL → FG BOM → PP planning and assembly → subassemblies → MR → test Work Orders. Compare totals to the combined costing once. Test partial-run rejection, new quantity variants, non-default BOMs and rounding.
3. **Regression checks** — cover a regular Offset job, two cut sizes, split reload/duplicate, Flexo colours 0/1/2/3/4, foil area basis, exchange-rate and margin edits, approved and returned FGs, duplicate tiers, below-cost prices, bundles and NPD/GMG completion and cancellation. Test SO and PP validations under business roles. Confirm PDF output and dispatch deduplication without live sends.
4. **Verify unresolved reports** — check the production PDF environment, site-managed print variants, permissions for submitted SQ linking, old PL records without source rows, PP artwork expectations and external Item workflows. Example references from earlier reports include `SQ-202611-00168` for missing BOM operations, `COST-26-11.118760` for below-cost selling price, `PL-118862` for quotation tier mapping and `SQ-202611-00103` for foreign-currency margin. Recheck availability and data before treating these as current failures.
5. **Decisions still open** — wider Flexo area-basis configurability, GMG price-list sourcing, and any new requirement for automatic department stock allocation need explicit business confirmation. Earlier suggestions for automatic NPD MRs, separate PP technical storage for samples and using disassembly for gang printing have been superseded by the current flows.

Prior work reported 99 targeted tests plus `bom_builder_repeat.test.js` and `production_plan_bom_change.test.js`. This handover did not rerun those tests. Look in `P/api/test_*.py`, `M/doctype/npd_request/test_*.py` and `P/public/js/tests/` for executable cases. Passing isolated tests leaves live workflows, other installed apps, production assets and remote integrations to be checked separately.

### Further reading in this repository

- [BOM Builder input sources](bom-builder-input-sources.md) and [FG approval](fg-approval.md)
- [Inquiry combined costing](inquiry-combined-costing.md), [bundle quotation](bundle-quotation.md) and [combined quotation specifications](combined-quotation-specifications.md)
- [Pricing rule currency](pricing-rule-currency.md), [delivery from PP and packing](delivery-from-pp-packing.md) and [update data policy](update-data-policy.md)

Use these documents for background. For a specific discrepancy compare the deployed revision, installed metadata, active workflow, persisted source rows and current controller before choosing a fix.

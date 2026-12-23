// Copyright (c) 2026, Techincglobal.com
// BOM Builder — SFG Chain Edition
// Route: /app/bom-builder?so=SO-xxx  OR  ?quotation=SQ-xxx

frappe.pages['bom-builder'].on_page_load = function (wrapper) {
	var page = frappe.ui.make_app_page({
		parent: wrapper,
		title: 'BOM Builder',
		single_column: true,
	});
	$(wrapper).addClass('bb-page-wrapper');
	$(wrapper).find('.page-head').hide();
	var mountEl = document.createElement('div');
	mountEl.id = 'bb-mount';
	page.main[0].appendChild(mountEl);
	bb_inject_styles();
	bb_mount_app(mountEl);
};

frappe.pages['bom-builder'].on_page_show = function (wrapper) {
	if (window.__bb_app__) window.__bb_app__.loadFromUrl();
};

// ─────────────────────────────────────────────────────────────
function bb_mount_app(el) {

	var API = {
		getContext:      'nxtgen_savinda_pricing_calculator.api.bom_builder.get_bom_context',
		getBomData:      'nxtgen_savinda_pricing_calculator.api.bom_builder.get_bom_data',
		createBomChain:  'nxtgen_savinda_pricing_calculator.api.bom_builder.create_bom_chain',
		createMultiBom:  'nxtgen_savinda_pricing_calculator.api.bom_builder.create_multi_bom',
		submitBoms:      'nxtgen_savinda_pricing_calculator.api.bom_builder.submit_boms',
		submitFgChain:   'nxtgen_savinda_pricing_calculator.api.bom_builder.submit_fg_chain',
		searchCB:        'nxtgen_savinda_pricing_calculator.api.bom_builder.search_cb_for_fg',
		saveBomConfig:   'nxtgen_savinda_pricing_calculator.api.bom_builder.save_bom_config',
		loadBomConfig:   'nxtgen_savinda_pricing_calculator.api.bom_builder.load_bom_config',
		checkExistingBom:'nxtgen_savinda_pricing_calculator.api.bom_builder.check_existing_bom',
		disableBom:      'nxtgen_savinda_pricing_calculator.api.bom_builder.disable_bom',
	};

	function fmt(v) { return parseFloat(v || 0).toLocaleString('en-LK', { minimumFractionDigits: 2, maximumFractionDigits: 4 }); }
	function fmtq(v) { var n = parseFloat(v || 0); if (n === 0) return '0'; if (Math.abs(n) >= 1) return n.toLocaleString('en-LK', {minimumFractionDigits: 0, maximumFractionDigits: 4}); return n.toPrecision(4); }
	function fmtN(v) { return Math.round(parseFloat(v) || 0).toLocaleString('en-LK'); }
	function sanitize(s) { return (s || '').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').toUpperCase().substring(0, 20); }

	var app = Vue.createApp({
		data() {
			return {
				uoms: [],
				loading: false, saving: false, error: '',
				sourceType: '', sourceName: '', customer: '',
				fgItems: [], selectedFG: '', selectedFGs: [], calcBreakdown: '', mfgQty: 0,
				itemQty: 0, costingQty: 0, breakdownQtys: [], fromCosting: false,
				loadedCB: '', loadVersion: 0,
				globalCB: '',
				gang: false, gangId: '', gangSources: [], quotationGang: false, gangKey: '', gangQty: {}, gangVariant: false,
				isDefault: false,
				sfgItemGroup: 'WIP',
				operations: [],
				extraMaterials: [],
				baseMat: '', baseMatName: '', baseMatQty: 0, baseMatUom: 'Nos',
				sheetData: {},    // sheet calculation results for display
				sheetExpanded: true,
				dragIdx: null,
				compact: false,   // collapsed chain view for easy reordering
				// All calculation-dependency inputs — editable, recompute via calculator.
				pricingType: 'Offset',
				drivers: {
					carton_size: '',
					no_of_colors: 0, material_rate: 0, base_material: '',
					no_of_cuts: 0, no_of_ups: 0, cut_sheet_ups: 0,
					full_sheet_l: 0, full_sheet_w: 0, cut_sheet_l: 0, cut_sheet_w: 0, cut_sheet_l_2: 0, cut_sheet_w_2: 0,
					reel_width_mm: 0, reel_length_m: 0, product_width_mm: 0,
					product_length_mm: 0, product_margin_mm: 0, product_gap_mm: 0,
				},
				driversDirty: false,
				variantName: '',
			};
		},
		computed: {
			selectedFGData() { return this.fgItems.find(function (f) { return f.item_code === this.selectedFG; }, this) || null; },
			quotedRun() { return this.quotationGang && this.gangSources.find(s => s.key === this.gangKey); },
			gangTotal() { return this.selectedFGs.reduce((sum, fg) => sum + Number(this.gangQty[fg] || 0), 0); },
			gangUps() { return Number(this.pricingType === 'Flexo' ? this.sheetData.ups : this.drivers.no_of_ups); },
			gangError() {
				if (!this.gang) return '';
				if (!this.gangId.trim()) return 'Enter a Gang ID.';
				if (!this.calcBreakdown || this.loadedCB !== this.calcBreakdown) return 'Load the combined costing first.';
				if (this.selectedFGs.some(fg => !Number.isInteger(this.gangQty[fg]) || this.gangQty[fg] <= 0))
					return 'Enter positive whole quantities for each FG.';
				if (this.gangTotal !== this.itemQty || this.driversDirty) return 'Recalculate the combined run to refresh the allocation.';
				if (!this.gangUps || this.selectedFGs.some(fg => this.gangQty[fg] * this.gangUps % this.gangTotal))
					return 'Quantities must fit whole print positions across ' + this.gangUps + ' ups.';
				return '';
			},
			canCreate() { return this.selectedFG && this.mfgQty > 0 && this.operations.length > 0; },
			qtyChanged() { return this.operations.length > 0 && (this.mfgQty !== this.itemQty || this.loadedCB !== this.calcBreakdown); },
			outputFgOrderError() {
				var active = this.operations.filter(function (op) { return !op.exclude_from_bom; });
				var index = active.findIndex(function (op) { return op.output_is_fg; });
				return index >= 0 && index !== active.length - 1;
			},
			costItem() {
				if (this.quotedRun) return this.quotedRun.cost_item;
				var fg = this.selectedFGData;
				return fg ? (fg.cost_item || '') : '';
			},
		},

		mounted() { this.loadUoms(); this.loadFromUrl(); },
		methods: {
			loadUoms() {
				frappe.call({
					method: 'nxtgen_savinda_pricing_calculator.api.bom_builder.get_uoms',
					callback: (r) => { this.uoms = r.message || []; },
					error: () => { frappe.msgprint(__('Unable to load UOM master records. Check UOM read permissions.')); }
				});
			},
			fmt, fmtq, fmtN,
			selectSfgItemGroup() {
				var self = this;
				frappe.prompt([{fieldtype: 'Link', fieldname: 'item_group', label: 'SFG Item Group', options: 'Item Group', reqd: 1, default: self.sfgItemGroup || 'WIP'}], function (v) {
					self.sfgItemGroup = v.item_group;
				}, 'Select SFG Item Group', 'Set');
			},

			// A spec name is not a safe identity: it can be repeated and a manually-added
			// operation does not exist in the calculation at all. Keep a stable key so saved
			// order/customisations survive a reload.
			ensureOperationKeys(ops) {
				var seen = {};
				(ops || []).forEach(function (op) {
					if (op.operation_key) return;
					var base = op.manual ? 'manual' : ('spec:' + (op.spec_name || 'operation'));
					seen[base] = (seen[base] || 0) + 1;
					op.operation_key = base + ':' + seen[base];
				});
				return ops;
			},

			loadFromUrl() {
				var p = new URLSearchParams(window.location.search);
				var so = p.get('so'), q = p.get('quotation'), cs = p.get('cost_sheet') || p.get('cs'), pl = p.get('product_library');
				if (so)      { this.sourceType = 'Sales Order';       this.sourceName = so; }
				else if (q)  { this.sourceType = 'Savinda Quotation'; this.sourceName = q; }
				else if (cs) { this.sourceType = 'Cost Sheet';        this.sourceName = cs; }
				else if (pl) { this.sourceType = 'Product Library'; this.sourceName = pl; }
				else         { this.error = 'No source document. Open from Product Library, a Sales Order, Cost Sheet or Savinda Quotation.'; return; }
				this.loadContext();
			},

			loadContext() {
				var self = this; self.loading = true; self.error = '';
				frappe.call({
					method: API.getContext,
					args: { source_type: self.sourceType, source_name: self.sourceName },
					callback: function (r) {
						self.loading = false;
						if (!r.message) return;
						self.customer = r.message.customer;
						self.fgItems  = r.message.fg_items || [];
						self.gangSources = r.message.gang_sources || [];
						self.quotationGang = !!r.message.quotation_gang;
						self.gangKey = '';
						self.gang = self.quotationGang;
						self.gangQty = {};
						self.gangId = '';
						self.selectedFGs = [];
						self.selectedFG = '';
						self.operations = [];
						self.sheetData = {};
						self.calcBreakdown = '';
						self.loadVersion++;
						if (self.quotationGang) {
							if (self.gangSources.length === 1) {
								self.gangKey = self.gangSources[0].key;
								self.selectQuotedRun();
							}
						} else if (self.fgItems.length === 1) {
							self.selectedFG = self.fgItems[0].item_code;
							self.selectedFGs = [self.selectedFG];
							self.$nextTick(function () { self.onFGChange(); });
						}
					},
					error: function () { self.loading = false; self.error = 'Failed to load context.'; },
				});
			},

			selectQuotedRun() {
				const run = this.quotedRun;
				this.gangVariant = false;
				this.gangId = run?.id || '';
				this.gangQty = {...(run?.quantities || {})};
				this.selectedFGs = Object.keys(this.gangQty);
				this.selectedFG = this.selectedFGs[0] || '';
				this.error = run?.problem || '';
				this.calcBreakdown = this.error ? '' : (run?.cb || '');
				this.loadGang();
			},
			toggleGang() {
				if (!this.gang) { this.onFGChange(); return; }
				const rows = this.fgItems.filter(f => this.selectedFGs.includes(f.item_code));
				this.gangQty = Object.fromEntries(rows.map(f => [f.item_code, Number(f.qty || 0)]));
				const ids = [...new Set(rows.map(f => f.gang_id).filter(Boolean))];
				this.gangId = ids.length === 1 ? ids[0] : this.sourceName;
				this.gangVariant = false;
				const matches = this.gangSources.filter(r => r.qty === this.gangTotal);
				this.calcBreakdown = matches.length === 1 ? matches[0].cb : '';
				this.loadGang();
			},
			loadGang() {
				this.loadVersion++;
				this.loadedCB = '';
				this.operations = [];
				this.extraMaterials = [];
				this.sheetData = {};
				this.mfgQty = this.gangTotal;
				if (this.calcBreakdown) this.loadBomData();
			},
			gangAmount(fg, total) {
				if (!this.gangTotal || this.qtyChanged || this.driversDirty || !this.loadedCB) return '—';
				return (Number(total || 0) * this.gangQty[fg] / this.gangTotal).toLocaleString('en-US', {maximumFractionDigits: 6});
			},

			// Dropdown selection = single-FG build
			onFGDropdown() {
				this.selectedFGs = this.selectedFG ? [this.selectedFG] : [];
				this.onFGChange();
			},

			onFGChange() {
				var self = this;
				self.gang = false;
				var fg = self.selectedFGData;
				if (!fg) return;
				self.mfgQty        = fg.qty || 0;
				self.calcBreakdown = fg.calculation_breakdown || self.globalCB || '';
				self.operations    = [];
				self.extraMaterials= [];
				self.baseMat = ''; self.baseMatName = '';

				self.sheetData = {};
				self.loadedCB = '';
				if (self.calcBreakdown) {
					self.loadBomData();
				} else {
					frappe.show_alert({ message: 'No CB linked for ' + self.selectedFG + '. Set "Global CB" or click 🔍.', indicator: 'orange' }, 6);
				}
			},

			// Multi-select FG popup — one checkbox per FG (all pre-ticked = select all)
			openFGPicker() {
				var self = this;
				if (!self.fgItems.length) { frappe.msgprint('No FG items to select.'); return; }
				var had = self.selectedFGs.length > 0;
				var fields = [{
					fieldtype: 'HTML',
					options: '<div style="font-size:12px;color:#555;margin-bottom:4px">Tick the FGs to build. Selecting several variants of the same product builds a <b>consolidated multi-level BOM</b> that shares the common SFGs.</div>',
				}];
				self.fgItems.forEach(function (f, i) {
					fields.push({
						fieldtype: 'Check', fieldname: 'fg_' + i,
						// default: keep prior selection if any, else select all
						default: had ? (self.selectedFGs.indexOf(f.item_code) > -1 ? 1 : 0) : 1,
						label: f.item_code + ' — ' + (f.item_name || '')
							+ (f.cost_item ? '   [Cost Item: ' + f.cost_item + ']' : ''),
					});
				});
				var d = new frappe.ui.Dialog({
					title: 'Select Finished Goods to build',
					size: 'large',
					fields: fields,
					primary_action_label: 'Select',
					primary_action: function (v) {
						var picked = self.fgItems
							.filter(function (f, i) { return v['fg_' + i]; })
							.map(function (f) { return f.item_code; });
						if (!picked.length) { frappe.msgprint('Tick at least one FG.'); return; }
						d.hide();
						self.selectedFGs = picked;
						self.selectedFG = picked[0];   // chain loads from the first
						self.$nextTick(function () { self.onFGChange(); });
					},
				});
				d.show();
			},

			saveConfig() {
				var self = this;
				if (!self.selectedFG || !self.operations.length) {
					frappe.msgprint('No operations to save.'); return;
				}
				frappe.call({
					method: API.saveBomConfig,
					args: {
						fg_item:       self.selectedFG,
						operations:    JSON.stringify(self.operations),
						pricing_type:  self.sourceType === 'Savinda Quotation' ? 'Offset' : 'Offset',
					},
					callback: function () {
						frappe.show_alert({ message: 'BOM config saved for ' + self.selectedFG, indicator: 'green' });
					},
				});
			},

			// ── Editable drivers → recompute consumption via the calculator ──
			onDriverChange() { this.driversDirty = true; },
			openCosting() {
				frappe.call({
					method: 'nxtgen_savinda_pricing_calculator.api.bom_builder.get_builder_cost_sheet',
					args: {
						source_type: this.sourceType, source_name: this.sourceName,
						calculation_breakdown: this.calcBreakdown || '',
						cost_item: this.costItem || '',
					},
					callback: function (r) {
						if (r.message) frappe.set_route('Form', 'Cost Sheet', r.message);
						else frappe.msgprint(__('No accessible Cost Sheet is linked to this FG.'));
					},
				});
			},

			changeBaseMaterial() {
				var self = this;
				frappe.prompt(
					[{ fieldtype: 'Link', fieldname: 'item', label: 'Base Material (Item)', options: 'Item', default: self.drivers.base_material,
					   description: 'Use a different board/paper (e.g. a different full-sheet size) for a variant.' }],
					function (v) { self.drivers.base_material = v.item || ''; self.driversDirty = true; },
					'Change Base Material', 'Set'
				);
			},

			recomputeDrivers() {
				// Re-run the calculator with the edited drivers/base material; keep the arranged order.
				this.loadBomData(true, true);
			},

			// ── Create a VARIANT BOM from the current (recomputed) chain ──
			// First BOM stays the default; this is an additional non-default active BOM with its
			// own independent SFG codes (variant tag suffix).
			createVariant() {
				var self = this;
				if (self.loading) return;
				if (self.driversDirty || self.qtyChanged) { frappe.msgprint('Recompute the edited dimensions / quantity before creating the BOM.'); return; }
				if (!self.selectedFG || !self.operations.length) { frappe.msgprint('Load a BOM first.'); return; }
				frappe.prompt(
					[{ fieldtype: 'Data', fieldname: 'suffix', label: 'Variant Tag (e.g. SMALL, A3)', reqd: 1,
					   description: 'Appended to the variant sub-assembly (SFG) codes so the variant stays independent of the default BOM.' }],
					function (v) {
						var suffix = (v.suffix || '').trim();
						if (!suffix) { frappe.msgprint('Enter a variant tag.'); return; }
						self.saving = true;
						frappe.call({
							method: API.createBomChain,
							args: {
								fg_item:         self.selectedFG,
									calculation_breakdown: self.calcBreakdown,
									overrides: self.bomOverrides(),
								mfg_qty:         self.mfgQty,
								operations:      JSON.stringify(self.operations),
								extra_materials: JSON.stringify(self.extraMaterials),
								is_default:      0,
								variant_suffix:  suffix,
									submit:          1,
							},
							freeze: true, freeze_message: 'Creating variant BOM…',
							callback: function (r) {
								self.saving = false;
								if (!r.message) return;
								var result = r.message;
								self._showBomResult('Variant BOM Created', 'Variant FG BOM: <a href="/app/bom/' + result.fg_bom + '" target="_blank"><b>' + result.fg_bom + '</b></a> (non-default). The default BOM is unchanged.', result);
							},
							error: function () { self.saving = false; },
						});
					},
					'Create Variant BOM', 'Create Variant'
				);
			},

			applyGlobalCB() {
				// Stamp globalCB on all fg items that don't have their own CB
				var self = this;
				if (!self.globalCB) return;
				self.fgItems.forEach(function (fg) {
					if (!fg.calculation_breakdown) fg.calculation_breakdown = self.globalCB;
				});
				// If current FG has no CB, load now
				if (!self.calcBreakdown && self.selectedFG) {
					self.calcBreakdown = self.globalCB;
					self.loadBomData();
				}
				frappe.show_alert({ message: 'Global CB applied to all FGs.', indicator: 'green' });
			},

			pickCB() {
				var self = this;
				var target = self.selectedFG || 'all FGs';
				frappe.call({
					method: API.searchCB,
					args: { fg_item_code: self.selectedFG || '', search_term: '' },
					callback: function (r) {
						var rows = r.message || [];
						var d = new frappe.ui.Dialog({
							title: 'Select Calculation Breakdown',
							fields: [
								{
									fieldtype: 'Link', fieldname: 'cb',
									label: 'Calculation Breakdown', options: 'Calculation Breakdown', reqd: 1,
									description: rows.length ? rows.map(function(r){ return r.calculation_breakdown; }).join(', ') : '',
								},
								{
									fieldtype: 'Check', fieldname: 'apply_all',
									label: 'Apply to all FGs in this list (use when all FGs share one CB)',
									default: 1,
								},
							],
							primary_action_label: 'Use CB',
							primary_action: function (v) {
								d.hide();
								var cb = (v.cb || '').trim();
								if (!cb) return;
								if (v.apply_all) {
									self.globalCB = cb;
									self.fgItems.forEach(function (fg) { fg.calculation_breakdown = cb; });
								}
								self.calcBreakdown = cb;
								self.loadBomData();
							},
						});
						d.show();
						// Pre-fill if rows found
						if (rows.length) {
							self.$nextTick(function () {
								try { d.set_value('cb', rows[0].calculation_breakdown); } catch(e) {}
							});
						}
					},
				});
			},

			bomOverrides() {
				return JSON.stringify(Object.assign({}, this.drivers, { _use_saved_costing: this.fromCosting }));
			},

			// Refresh generated quantities while retaining chosen stock items, manual
			// additions and quantities entered in a different UOM.
			mergeMaterials(current, fresh) {
				const remaining = (fresh || []).slice();
				const rows = (current || []).map(function (mat) {
					if (!mat.cost_fact) return mat;
					const index = remaining.findIndex(r => r.cost_fact === mat.cost_fact);
					if (index < 0) return mat;
					const source = remaining.splice(index, 1)[0];
					if (mat.uom && mat.uom !== source.uom) return mat;
					return Object.assign({}, mat, { qty: source.qty, uom: source.uom });
				});
				return rows.concat(remaining);
			},

			loadBomData(recalculate = false, useDrivers = false) {
				var self = this;
				if (!self.calcBreakdown || (recalculate && !(self.mfgQty > 0))) return;
				const version = ++self.loadVersion;
				const preserveOrder = recalculate && self.loadedCB === self.calcBreakdown;
				self.error = '';
				self.loading = true;
				var args = { calculation_breakdown: self.calcBreakdown, fg_item: self.gang ? '' : self.selectedFG, recalculate: recalculate ? 1 : 0 };
				if (recalculate) args.mfg_qty = self.mfgQty;
				if (preserveOrder && (useDrivers || self.driversDirty || !self.fromCosting)) args.overrides = JSON.stringify(self.drivers);
				frappe.call({
					method: API.getBomData,
					args: args,
					callback: function (r) {
						if (version !== self.loadVersion) return;
						self.loading = false;
						if (!r.message) return;
						var d = r.message;
						// A tier can reuse a base CB saved at a different quantity.
						if (self.quotationGang && !recalculate && Number(d.mfg_qty) !== self.gangTotal) {
							self.loadedCB = '';
							return self.loadBomData(true);
						}
						self.mfgQty = self.gang ? self.gangTotal : d.mfg_qty;
						self.loadedCB = args.calculation_breakdown;
						self.fromCosting = !!d.from_costing;
						self.costingQty = d.costing_qty;
						self.breakdownQtys = d.breakdown_qtys || [];
						self.driversDirty = false;
						if (d.needs_recalculation) {
							self.error = 'No saved sheet or reel quantities. Click Recalculate to calculate them.';
							self.operations = [];
							self.sheetData = {};
							self.loadedCB = '';
							return;
						}
						// Seed the editable drivers from the effective calculation.
						if (d.pricing_type) self.pricingType = d.pricing_type;
						if (d.drivers) self.drivers = d.drivers;
						var ops = self.ensureOperationKeys(d.operations || []);
						ops.forEach(function (op) {
							if (!Array.isArray(op.materials))          op.materials = [];
							if (!('split_to_item_unit' in op))         op.split_to_item_unit = false;
						});
						// Always refresh header/sheet + base material from the fresh calc
						self.itemQty     = d.item_qty || self.mfgQty;
						self.sheetData   = d.sheet || {};
						self.baseMat     = d.base_material      || '';
						self.baseMatName = d.base_material_name || '';
						self.baseMatQty  = d.base_material_qty  || 0;
						self.baseMatUom  = d.base_material_uom  || 'Nos';

						// ── Recalculate WITHOUT changing the arranged order ──
						// Repeated specs and manual operations must remain independent.
						if (preserveOrder && self.operations.length) {
							var freshMap = new Map(ops.map(op => [op.operation_key, op]));
							self.operations.forEach(function (op) {
								var fo = freshMap.get(op.operation_key);
								if (!fo) return;
								op.materials = self.mergeMaterials(op.materials, fo.materials);
								op.input_qty    = fo.input_qty;
								op.input_uom    = fo.input_uom;
								op.output_qty   = fo.output_qty;
								op.output_uom   = fo.output_uom;
								op.time_in_mins = fo.time_in_mins;
								op.hour_rate    = fo.hour_rate;
								if (fo.machine)     op.machine     = fo.machine;
								if (fo.workstation) op.workstation = fo.workstation;
							});
							self.syncChain();
							frappe.show_alert({ message: '✓ Quantities recalculated — order kept.', indicator: 'green' }, 3);
							return;
						}

						// Fresh load: specs WITH an order value first (ascending); unset (0) sink to the bottom.
						ops.sort(function (a, b) {
							var sa = a.bom_sequence || 0, sb = b.bom_sequence || 0;
							if (sa <= 0 && sb <= 0) return 0;   // both unset — keep selection order
							if (sa <= 0) return 1;               // a unset → below b
							if (sb <= 0) return -1;              // b unset → below a
							return sa - sb;                       // both set → ascending
						});
						self.operations  = ops;
						self.extraMaterials = d.raw_materials || [];
						self.syncChain();

						if (self.gang) return; // A single FG configuration would replace the shared routing.
						// Overlay saved customisations (SFG names, split points, material selections)
						// We do NOT restore qtys from saved config — those always come from the CB
						frappe.call({
							method: API.loadBomConfig,
							args:   { fg_item: self.selectedFG },
							callback: function (rc) {
								if (version !== self.loadVersion) return;
								if (!rc.message || !rc.message.operations) return;
								var rawSavedOps = rc.message.operations || [];
								var legacySavedOps = rawSavedOps.filter(function (op) { return !op.operation_key; });
								var savedOps = self.ensureOperationKeys(rawSavedOps);
								var savedByKey = {};
								savedOps.forEach(function (op) { savedByKey[op.operation_key] = op; });
								// Match by the stable operation key. Older saved configurations do not
								// have keys, so retain the former spec-name fallback for them.
								self.operations.forEach(function (op) {
									var saved = savedByKey[op.operation_key]
										|| legacySavedOps.find(function(s){ return s.spec_name === op.spec_name; });
									if (!saved) return;
									if (saved.sfg_code && (self.pricingType !== 'Flexo' || /-(MTR|PCS)-SFG$/.test(saved.sfg_code))) op.sfg_code = saved.sfg_code;
									if (saved.sfg_name)          op.sfg_name = saved.sfg_name;
									if (saved.split_to_item_unit) op.split_to_item_unit = true;
									if (saved.common_sfg_point)  op.common_sfg_point = true;
									if (saved.output_is_fg)      op.output_is_fg = true;
									if (Array.isArray(saved.materials) && saved.materials.length)
										op.materials = self.mergeMaterials(saved.materials, op.materials);
									// Use 'in' so explicit false/empty from saved config wins over spec defaults
									if ('exclude_from_bom' in saved)            op.exclude_from_bom            = saved.exclude_from_bom;
									if ('erp_operation' in saved)               op.erp_operation               = saved.erp_operation;
									if ('has_quality_inspection' in saved)      op.has_quality_inspection      = saved.has_quality_inspection;
									if ('quality_inspection_template' in saved) op.quality_inspection_template = saved.quality_inspection_template;
								});
								// Manual operations are not returned from the calculator; add them back
								// before restoring the saved order.
								savedOps.forEach(function (saved) {
									if (!saved.manual || self.operations.some(function (op) { return op.operation_key === saved.operation_key; })) return;
									self.operations.push(Object.assign({}, saved, { materials: (saved.materials || []).slice() }));
								});
								// Restore the user's SAVED operation order.
								var savedOrder = {};
								savedOps.forEach(function (s, i) { savedOrder[s.operation_key] = i; });
								self.operations.sort(function (a, b) {
									var ai = (a.operation_key in savedOrder) ? savedOrder[a.operation_key] : 9999;
									var bi = (b.operation_key in savedOrder) ? savedOrder[b.operation_key] : 9999;
									return ai - bi;
								});
								self.syncChain();
								frappe.show_alert({ message: '✓ Saved order + customisations restored', indicator: 'blue' }, 3);
							},
						});
					},
					error: function () { if (version === self.loadVersion) self.loading = false; },
				});
			},

			// ── SFG chain sync — called after any order/name change ──
			syncChain() {
				var self = this;
				var afterSplit = false;
				var previousActive = null;

				self.operations.forEach(function (op, i) {
					if (!Array.isArray(op.materials))           op.materials = [];
					if (!('split_to_item_unit' in op))          op.split_to_item_unit = false;
					if (!('exclude_from_bom' in op))            op.exclude_from_bom = false;
					if (!('common_sfg_point' in op))            op.common_sfg_point = false;
					if (!('output_is_fg' in op))                op.output_is_fg = false;
					if (!('erp_operation' in op))               op.erp_operation = '';
					if (!('has_quality_inspection' in op))      op.has_quality_inspection = false;
					if (!('quality_inspection_template' in op)) op.quality_inspection_template = '';

					// Auto-generate SFG names
					if (!op.sfg_code && self.selectedFG)
						op.sfg_code = self.selectedFG + '-' + sanitize(op.spec_name) + (self.pricingType === 'Flexo' ? '-MTR-SFG' : '-SFG');
					if (!op.sfg_name && self.selectedFG)
						op.sfg_name = (self.selectedFGData ? self.selectedFGData.item_name : self.selectedFG) + ' — ' + op.spec_name;
					if ((self.gang || self.pricingType === 'Flexo') && op.exclude_from_bom) return;

					// Update input chain
					if ((self.gang || self.pricingType === 'Flexo') ? !previousActive : i === 0) {
						// The FIRST operation always consumes the base material (full sheet),
						// at the full-sheet quantity from the costing calculation — whatever
						// operation ends up first after reordering.
						if (self.baseMat) {
							op.input_item_code = self.baseMat;
							op.input_item_name = self.baseMatName;
						}
						if (self.baseMatQty > 0) {
							op.input_qty = self.baseMatQty;
							op.input_uom = self.baseMatUom;
						}
					} else {
						var prev = (self.gang || self.pricingType === 'Flexo') ? previousActive : self.operations[i - 1];
						op.input_item_code = prev.sfg_code;
						op.input_item_name = prev.sfg_name;
						if (!afterSplit) {
							op.input_qty = prev.output_qty;
							op.input_uom = prev.output_uom;
						} else {
							// After split: qty is item_qty
							op.input_qty = self.itemQty || self.mfgQty;
							op.input_uom = 'Nos';
						}
					}

					// Handle split point: output changes to item_qty
					if ((op.split_to_item_unit || ((self.gang || self.pricingType === 'Flexo') && op.output_is_fg)) && !afterSplit) {
						op.output_qty = self.itemQty || self.mfgQty;
						op.output_uom = 'Nos';
						afterSplit = true;
					} else if (afterSplit) {
						op.output_qty = self.itemQty || self.mfgQty;
						op.output_uom = 'Nos';
					} else if (self.gang && self.pricingType !== 'Flexo') {
						op.output_qty = self.sheetData.req_cut_sheets;
						op.output_uom = 'Nos';
					} else if (self.pricingType === 'Flexo') {
						op.output_qty = self.sheetData.required_reel_length_m || 0;
						op.output_uom = 'Meter';
					}
					if (self.pricingType === 'Flexo') {
						op.sfg_code = op.sfg_code.replace(/-(MTR|PCS)-SFG$/, op.output_uom === 'Meter' ? '-MTR-SFG' : '-PCS-SFG');
					}
					previousActive = op;
				});
			},

			setSplitPoint(idx) {
				// Toggle split_to_item_unit — only ONE can be active
				var wasActive = this.operations[idx].split_to_item_unit;
				this.operations.forEach(function (op) { op.split_to_item_unit = false; });
				if (!wasActive) this.operations[idx].split_to_item_unit = true;
				this.syncChain();
			},

			// Final Common SFG point — ops up to & incl. this one share a common SFG
			// across all FGs; ops after it get per-FG SFGs. Only ONE can be active.
			setCommonSfg(idx) {
				var wasActive = this.operations[idx].common_sfg_point;
				this.operations.forEach(function (op) { op.common_sfg_point = false; });
				if (!wasActive) this.operations[idx].common_sfg_point = true;
				this.syncChain();
			},

			// Output is FG — this operation produces the Finished Good (no separate
			// final FG BOM). Usually the last/sorting step. Only ONE can be active.
			setOutputFg(idx) {
				var wasActive = this.operations[idx].output_is_fg;
				this.operations.forEach(function (op) { op.output_is_fg = false; });
				if (!wasActive) this.operations[idx].output_is_fg = true;
				this.syncChain();
			},

			// ── Drag-and-drop ──
			onDragStart(idx) { this.dragIdx = idx; },
			onDragOver(e)    { e.preventDefault(); },
			onDrop(targetIdx) {
				if (this.dragIdx === null || this.dragIdx === targetIdx) return;
				var ops = this.operations.slice();
				var moved = ops.splice(this.dragIdx, 1)[0];
				ops.splice(targetIdx, 0, moved);
				this.operations = ops;
				this.dragIdx = null;
				this.syncChain();
			},
			// Move one step up/down — precise reordering without dragging.
				moveOp(idx, dir) {
					var j = idx + dir;
					if (j < 0 || j >= this.operations.length) return;
					var ops = this.operations.slice();
					var moved = ops.splice(idx, 1)[0];
					ops.splice(j, 0, moved);
					this.operations = ops;
					this.syncChain();
				},
				onSFGChange(op) {
				// When user changes SFG name/code, re-sync downstream
				this.syncChain();
			},
			removeOp(idx) { this.operations.splice(idx, 1); this.syncChain(); },

			// Add an operation / SFG that isn't in the costing breakdown
			addOperation() {
				var self = this;
				frappe.prompt([
					{ fieldtype: 'Data', fieldname: 'name', label: 'Operation / SFG Name', reqd: 1 },
					{ fieldtype: 'Link', fieldname: 'workstation', label: 'Workstation', options: 'Workstation' },
					{ fieldtype: 'Link', fieldname: 'erp_operation', label: 'ERPNext Operation', options: 'Operation',
					  description: 'Leave blank to auto-create from the name.' },
				], function (v) {
					var nm = v.name;
					self.operations.push({
						spec_name: nm, machine: '', workstation: v.workstation || '',
						time_in_mins: 60,
						input_item_code: '', input_item_name: '', input_qty: 0, input_uom: 'Nos',
						sfg_code: (self.selectedFG ? self.selectedFG + '-' : '') + sanitize(nm) + (self.pricingType === 'Flexo' ? '-MTR-SFG' : '-SFG'),
						sfg_name: (self.selectedFGData ? self.selectedFGData.item_name + ' — ' : '') + nm,
						output_qty: self.itemQty || self.mfgQty, output_uom: 'Nos',
						materials: [], is_print: false, no_of_colors: 0,
						split_to_item_unit: false, exclude_from_bom: false, output_is_fg: false,
						erp_operation: v.erp_operation || '', has_quality_inspection: false, quality_inspection_template: '',
						manual: true,
						operation_key: 'manual:' + Date.now() + ':' + self.operations.length,
					});
					self.syncChain();
					frappe.show_alert({ message: 'Operation added — drag it to the right position in the chain.', indicator: 'blue' }, 4);
				}, 'Add Operation / SFG', 'Add');
			},
			removeExtraMat(idx) { this.extraMaterials.splice(idx, 1); },
			addExtraMat() { this.extraMaterials.push({ item_code: '', item_name: '', qty: 0, rate: 0, uom: 'Nos' }); },
			addOpMat(op) { op.materials.push({ item_code: '', item_name: '', qty: 0, uom: 'Nos', include: true }); },
			removeOpMat(op, idx) { op.materials.splice(idx, 1); },

			searchOpMatItem(mat) {
				frappe.prompt([{
					fieldtype: 'Link', fieldname: 'item', label: 'Item', options: 'Item', reqd: 1,
					default: mat.item_code,
				}], function (v) {
					mat.item_code = v.item;
					frappe.call({
						method: 'frappe.client.get_value',
						args: { doctype: 'Item', fieldname: ['item_name', 'stock_uom'], filters: { name: v.item } },
						callback: function (r) {
							if (r.message) {
								mat.item_name = r.message.item_name;
								mat.uom = mat.uom || r.message.stock_uom || 'Nos';
							}
						},
					});
				}, 'Select Item', 'Set');
			},

			pickOperation(op) {
				frappe.prompt([{
					fieldtype: 'Link', fieldname: 'operation', label: 'ERPNext Operation',
					options: 'Operation', reqd: 0,
					default: op.erp_operation || op.spec_name,
					description: 'Select from Manufacturing › Operation. Leave blank to auto-create from spec name.',
				}], function (v) {
					if (!v.operation) return;
					op.erp_operation = v.operation;
					// Auto-fill workstation from the selected operation if not already set
					frappe.call({
						method: 'frappe.client.get_value',
						args: { doctype: 'Operation', fieldname: 'workstation', filters: { name: v.operation } },
						callback: function (r) {
							if (r.message && r.message.workstation && !op.workstation)
								op.workstation = r.message.workstation;
						},
					});
				}, 'Select ERPNext Operation', 'Set');
			},

			pickWorkstation(op) {
				frappe.prompt([{
					fieldtype: 'Link', fieldname: 'workstation', label: 'Workstation',
					options: 'Workstation', reqd: 0, default: op.workstation || '',
					description: 'Select the machine/workstation that will run this operation.',
				}], function (v) {
					op.workstation = v.workstation || '';
				}, 'Select Workstation', 'Set');
			},

			pickQITemplate(op) {
				frappe.prompt([{
					fieldtype: 'Link', fieldname: 'template', label: 'Quality Inspection Template',
					options: 'Quality Inspection Template', reqd: 0,
					default: op.quality_inspection_template || '',
					description: 'Will be set on the SFG Item master when BOM chain is created.',
				}], function (v) {
					if (v.template) op.quality_inspection_template = v.template;
				}, 'Quality Inspection Template', 'Set');
			},

			// ── Create BOM chain ──
			// Submit + link the full draft BOM chain for the selected FG (children-first). Use
			// this to finish a chain built in an earlier session (post-build popup is gone).
			submitChain() {
				var self = this;
				if (!self.selectedFG) return;
				frappe.confirm(
					'Submit and link the full BOM chain (FG + all SFG sub-BOMs) for <b>' + self.selectedFG + '</b>?',
					function () {
						self.saving = true;
						frappe.call({
							method: API.submitFgChain,
							args: { fg_item: self.selectedFG },
							freeze: true, freeze_message: 'Submitting BOM chain…',
							callback: function (r) {
								self.saving = false;
								var m = r.message || {};
								if (m.message && !(m.submitted || []).length) {
									frappe.msgprint({ title: 'Submit BOM Chain', message: m.message, indicator: 'orange' });
									return;
								}
								var msg = '✔ Submitted <b>' + (m.submitted || []).length + '</b> BOM(s) and linked the chain.';
								if ((m.failed || []).length) {
									msg += '<br>⚠ Failed: ' + m.failed.map(function (f) { return f.bom; }).join(', ');
								}
								frappe.msgprint({ title: 'Submit BOM Chain', message: msg, indicator: (m.failed || []).length ? 'orange' : 'green' });
							},
							error: function () { self.saving = false; },
						});
					}
				);
			},

			createBOM() {
				var self = this;
				if (!self.canCreate) return;
				if (self.loading) return;
				if (self.driversDirty || self.qtyChanged) { frappe.msgprint('Recompute the edited dimensions / quantity before creating the BOM.'); return; }

				if (self.gangError) { frappe.msgprint(self.gangError); return; }
				if (self.gang && self.gangVariant && self.isDefault) {
					frappe.msgprint('Clear Set as Default before creating a gang variant.'); return;
				}
				// Multiple FGs → consolidated multi-FG build (backend guards per-FG)
				if (self.selectedFGs.length > 1) { self._doCreateMulti(); return; }

				// Check for existing active BOM first
				frappe.call({
					method: API.checkExistingBom,
					args:   { fg_item: self.selectedFG },
					callback: function (r) {
						if (r.message && r.message.name) {
							var bom = r.message;
							var d = new frappe.ui.Dialog({
								title: 'Existing BOM Found',
								fields: [{
									fieldtype: 'HTML',
									options: '<div style="padding:10px;background:#fff3cd;border-radius:5px;margin-bottom:10px">'
										+ '<b>⚠ Active BOM exists:</b> <a href="/app/bom/' + bom.name + '" target="_blank">' + bom.name + '</a><br>'
										+ 'Qty: ' + bom.quantity + ' | Item: ' + bom.item
										+ '</div>'
										+ '<p>What would you like to do?</p>',
								}],
								primary_action_label: '🔴 Disable Old → Create New',
								primary_action: function () {
									d.hide();
									frappe.call({
										method: API.disableBom,
										args:   { bom_name: bom.name },
										callback: function () {
											frappe.show_alert({ message: 'BOM ' + bom.name + ' disabled.', indicator: 'orange' });
											self._doCreateBOM();
										},
									});
								},
								secondary_action_label: 'Cancel',
								secondary_action: function () { d.hide(); },
							});
							d.show();
						} else {
							self._doCreateBOM();
						}
					},
				});
			},

			// Consolidated build for several FGs (common SFGs shared)
			// New builder runs submit and cost the chain bottom-up on the server.
			_showBomResult(title, message, result) {
				frappe.msgprint({
					title: title,
					message: message + '<br><br><b>New BOMs submitted automatically, bottom-up.</b> Sub-BOM links and costs have been updated.',
					indicator: 'green',
				});
			},

			_doCreateMulti() {
				var self = this;
				var msg = (self.gang ? 'Gang printing for ' + self.gangTotal + ' pieces. Check the shared layout and operation order before continuing.<br>' : '') + 'Create a <b>consolidated BOM</b> for <b>' + self.selectedFGs.length + ' FGs</b>?<br>'
					+ 'Common SFGs (up to the 🧩 point) are shared; each FG gets its own tail + FG BOM.<br>'
					+ 'BOMs will be submitted automatically from bottom to top, with costs updated.<br>'
					+ 'FGs: ' + self.selectedFGs.join(', ');
				frappe.confirm(msg, function () {
					self.saving = true;
					frappe.call({
						method: API.createMultiBom,
						args: {
							fg_items:        JSON.stringify(self.selectedFGs),
							gang: self.gang ? JSON.stringify({id: self.gangId, quantities: self.gangQty, variant: self.gangVariant,
								quotation: self.quotedRun?.quotation, key: self.quotedRun?.key}) : null,
							calculation_breakdown: self.calcBreakdown,
							overrides: self.bomOverrides(),
							cost_item:       self.costItem || '',
							mfg_qty:         self.mfgQty,
							operations:      JSON.stringify(self.operations),
							extra_materials: JSON.stringify(self.extraMaterials),
							is_default:      self.isDefault ? 1 : 0,
							sfg_item_group: self.sfgItemGroup || '',
							submit:          1,
						},
						freeze: true,
						freeze_message: 'Creating consolidated BOM…',
						callback: function (r) {
							self.saving = false;
							if (!r.message) return;
							var result = r.message;
							var lines = (result.created_boms || []).map(function (b) {
								if (b.skipped) return '⏭ Skipped ' + b.item + ' (' + b.skipped + ')';
								var tag = b.common ? '🧩 Common: ' : (b.is_fg ? '🏁 FG: ' : '✓ SFG: ');
								return (b.reused ? '♻ ' : '') + tag
									+ '<a href="/app/bom/' + b.bom_name + '" target="_blank"><b>' + b.bom_name + '</b></a> for ' + b.item;
							}).join('<br>');
							self._showBomResult('Consolidated BOM Created', lines + '<br><br>FG BOMs: ' + (result.fg_boms || []).length, result);
						},
						error: function () { self.saving = false; },
					});
				});
			},

			_doCreateBOM() {
				var self = this;
				var active_ops = self.operations.filter(function (op) { return !op.exclude_from_bom; });
				var excluded_count = self.operations.length - active_ops.length;
				var missing_ws = active_ops.filter(function (op) { return !op.workstation; });
				var msg = 'Create <b>' + active_ops.length + ' SFG BOM(s)</b> + 1 FG BOM for <b>'
					+ self.selectedFG + '</b>?<br>Mfg Qty: <b>' + self.mfgQty + '</b>'
					+ '<br>BOMs will be submitted automatically from bottom to top, with costs updated.';
				if (excluded_count) {
					msg += '<br><span style="color:#6b7280">ℹ ' + excluded_count + ' operation(s) excluded from BOM chain.</span>';
				}
				if (missing_ws.length) {
					msg += '<br><span style="color:#b45309">⚠ ' + missing_ws.length + ' operation(s) without Workstation — those SFG BOMs will have no operations entry.</span>';
				}
				frappe.confirm(msg, function () {
					self.saving = true;
					frappe.call({
						method: API.createBomChain,
						args: {
							fg_item:          self.selectedFG,
							calculation_breakdown: self.calcBreakdown,
							overrides: self.bomOverrides(),
							mfg_qty:          self.mfgQty,
							operations:       JSON.stringify(self.operations),
							extra_materials:  JSON.stringify(self.extraMaterials),
							is_default:       self.isDefault ? 1 : 0,
							sfg_item_group:  self.sfgItemGroup || '',
							submit:           1,
						},
						freeze: true,
						freeze_message: 'Creating BOM chain…',
						callback: function (r) {
							self.saving = false;
							if (!r.message) return;
							var result = r.message;
							var lines = (result.created_boms || []).map(function (b) {
								return (b.reused ? '♻ Reused: ' : '✓ Created: ')
									+ '<a href="/app/bom/' + b.bom_name + '" target="_blank"><b>' + b.bom_name + '</b></a> for ' + b.item;
							}).join('<br>');
							self._showBomResult('BOM Chain Created', lines + '<br><br>FG BOM: <a href="/app/bom/' + result.fg_bom + '" target="_blank"><b>' + result.fg_bom + '</b></a>', result);
						},
						error: function () { self.saving = false; },
					});
				});
			},
		},

		template: `
<div class="bb-app">

  <!-- UOM datalist (shared) -->
  <datalist id="bb-uom-list">
    <option v-for="uom in uoms" :key="uom" :value="uom"></option>
  </datalist>


  <!-- Header -->
  <div class="bb-hdr">
    <div class="bb-hdr-title"><span class="bb-icon">⚙</span> BOM Builder <span class="bb-sub">— SFG Chain</span></div>
    <div class="bb-hdr-meta" v-if="sourceName">
      <span class="bb-tag">{{ sourceType }}</span>
      <b>{{ sourceName }}</b>
      <span v-if="customer" style="color:#aac4e0"> — {{ customer }}</span>
    </div>
    <div style="margin-left:auto" v-if="sourceType">
      <a :href="'/app/' + (sourceType==='Sales Order'?'sales-order':(sourceType==='Cost Sheet'?'cost-sheet':(sourceType==='Product Library'?'product-library':'savinda-quotation'))) + '/' + sourceName" class="bb-back-btn">← Back</a>
    </div>
  </div>

  <div v-if="error" class="bb-error">{{ error }}</div>
  <div v-if="loading" class="bb-loading">Loading…</div>

  <div v-else-if="fgItems.length || quotationGang" class="bb-main">

    <!-- FG + CB -->
    <div class="bb-card">
      <div class="bb-card-title">Select Finish Good
        <button v-if="calcBreakdown" class="bb-btn bb-btn-sm" style="margin-left:10px" @click="openCosting" title="Open the costing calculator (cost breakdown) in a new tab">🧮 View Costing</button>
      </div>

      <!-- Global CB — when all FGs share one Calculation Breakdown -->
      <div v-if="!gang" class="bb-global-cb-row">
        <span class="bb-global-cb-lbl">🔗 Global CB <span class="bb-hint">(set once when all FGs share the same Calculation Breakdown)</span></span>
        <div style="display:flex;gap:6px;flex:1;max-width:480px">
          <input type="text" v-model="globalCB" class="bb-inp" style="flex:1" placeholder="Shared Calculation Breakdown name…" />
          <button class="bb-btn bb-btn-blue" @click="applyGlobalCB" :disabled="!globalCB" style="white-space:nowrap">▶ Apply to All</button>
          <button class="bb-btn bb-btn-sm" @click="pickCB" title="Search CBs">🔍</button>
        </div>
      </div>

      <div v-if="quotationGang" class="bb-field">
        <label>Gang Printing · Quotation quantity</label>
        <select class="bb-inp" v-model="gangKey" @change="selectQuotedRun">
          <option value="">Select a print run</option>
          <option v-for="s in gangSources" :key="s.key" :value="s.key">{{ s.id }} · {{ s.label }} · {{ fmtN(s.qty) }} · {{ s.cb }}</option>
        </select>
      </div>
      <!-- Multi-FG picker -->
      <div v-else class="bb-row" style="padding-bottom:0;align-items:center">
        <button class="bb-btn bb-btn-blue" @click="openFGPicker">🎯 Select FGs</button>
        <span class="bb-hint" v-if="fgItems.length > 1 && selectedFGs.length < 2">Select two or more FGs for Gang Printing.</span>
        <div v-if="selectedFGs.length" style="display:flex;flex-wrap:wrap;gap:5px;align-items:center">
          <span class="bb-hint">Building:</span>
          <span v-for="fg in selectedFGs" :key="fg" class="bb-leg-out" style="font-size:11px">{{ fg }}</span>
          <label v-if="selectedFGs.length > 1" style="margin:0 10px"><input type="checkbox" v-model="gang" @change="toggleGang" /> Gang Printing</label>
          <span v-if="selectedFGs.length > 1" class="bb-count">{{ selectedFGs.length }} FGs → consolidated (shared common SFGs)</span>
        </div>
      </div>

      <div v-if="gang && (!quotationGang || calcBreakdown)" style="padding:12px;background:#f6f9fc;margin-top:10px">
        <div class="bb-row">
          <div class="bb-field"><label>Gang ID</label><input class="bb-inp" v-model.trim="gangId" :readonly="quotationGang" maxlength="100" /></div>
          <div class="bb-field" style="flex:3"><label>Combined costing · choose the Together row</label>
            <span v-if="quotationGang">{{ calcBreakdown }}</span>
            <select v-else-if="gangSources.length" class="bb-inp" v-model="calcBreakdown" @change="loadGang">
              <option value="">Select combined calculation…</option>
              <option v-for="(s,i) in gangSources" :key="i" :value="s.cb">{{ s.label }} · {{ fmtN(s.qty) }} · {{ s.cb }}</option>
            </select>
            <input v-else class="bb-inp" v-model.trim="calcBreakdown" placeholder="Combined Calculation Breakdown ID" @change="loadGang" />
          </div>
          <label><input type="checkbox" v-model="gangVariant" /> Create as Variant (keep existing BOMs)</label>
        </div>
        <table class="table table-condensed" style="margin:6px 0">
          <thead><tr><th>Finished Good</th><th>Manufacturing Qty</th><th>Share %</th><th>Material ({{ baseMatUom }})</th><th>Wastage ({{ pricingType === 'Flexo' ? 'm²' : 'cut sheets' }})</th></tr></thead>
          <tbody><tr v-for="fg in selectedFGs" :key="fg">
            <td>{{ fg }} · {{ fgItems.find(f => f.item_code === fg).item_name }}</td>
            <td><input class="bb-inp" type="number" min="1" step="1" :readonly="quotationGang" :value="gangQty[fg]" @input="gangQty[fg] = Number($event.target.value); mfgQty = gangTotal" /></td>
            <td>{{ gangAmount(fg, 100) }}</td><td>{{ gangAmount(fg, baseMatQty) }}</td>
            <td>{{ gangAmount(fg, pricingType === 'Flexo' ? sheetData.wastage_area : sheetData.wastage) }}</td>
          </tr></tbody>
        </table>
        <div class="bb-hint">One combined run. Material includes wastage. Check the physical layout before submitting.</div>
        <div v-if="gangError" class="bb-error">{{ gangError }}</div>
      </div>
      <div class="bb-row">
        <div v-if="!gang" class="bb-field" style="flex:2">
          <label>Finish Good (FG) <span class="bb-hint">— chain is loaded from this one</span></label>
          <select v-model="selectedFG" class="bb-inp bb-sel" @change="onFGDropdown">
            <option value="">— Select FG —</option>
            <option v-for="fg in fgItems" :key="fg.item_code" :value="fg.item_code">
              {{ fg.item_code }} — {{ fg.item_name }}
            </option>
          </select>
        </div>
        <div class="bb-field" style="flex:0.8">
          <label>Manufacturing Qty</label>
          <input type="number" v-model.number="mfgQty" :readonly="gang" min="1" class="bb-inp" />
        </div>
        <div class="bb-field" style="flex:1">
          <label>SFG Item Group</label>
          <div style="display:flex;gap:4px"><input type="text" v-model="sfgItemGroup" class="bb-inp" readonly /><button class="bb-btn bb-btn-sm" @click="selectSfgItemGroup" title="Select Item Group">🔍</button></div>
        </div>
        <div v-if="!gang" class="bb-field" style="flex:1.5">
          <label>
            Calculation Breakdown
            <span v-if="!calcBreakdown && selectedFG" class="bb-warn-tag">⚠ not linked</span>
          </label>
          <div style="display:flex;gap:4px">
            <input type="text" v-model="calcBreakdown" class="bb-inp" style="flex:1" placeholder="Auto-filled or type CB name" />
            <button class="bb-btn bb-btn-sm" @click="pickCB">🔍</button>
          </div>
        </div>
        <div class="bb-field" style="flex:0;align-self:flex-end">
          <button :class="['bb-btn', qtyChanged ? 'bb-btn-recalc-alert' : 'bb-btn-blue']"
            @click="loadBomData(true)" :disabled="!calcBreakdown||!mfgQty"
            :title="qtyChanged ? 'Manufacturing qty changed — recalculate to update all quantities' : 'Recalculate all quantities'">
            {{ qtyChanged ? '⚠ Recalculate Qty' : '↻ Recalculate' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Sheet Requirements -->
    <div class="bb-card" v-if="selectedFG && sheetData && (sheetData.full_sheet_qty || sheetData.reel_area)">
      <div class="bb-card-title-row">
        <div class="bb-card-title">
          {{ pricingType === 'Flexo' ? 'Reel Requirements' : 'Sheet Requirements' }}
          <span class="bb-hint" style="margin-left:6px">{{ fromCosting ? 'Saved costing' : 'Recalculated' }} · Qty {{ fmtN(itemQty) }}</span>
        </div>
        <button class="bb-btn bb-btn-sm" @click="sheetExpanded = !sheetExpanded">{{ sheetExpanded ? '▴' : '▾' }}</button>
      </div>
      <div v-show="sheetExpanded" style="padding:12px 14px">
        <div class="bb-hint" v-if="breakdownQtys.length" style="margin-bottom:8px">
          Costing qty {{ fmtN(costingQty) }} · Run quantities {{ breakdownQtys.map(q => fmtN(q)).join(' + ') }}
        </div>
        <div class="bb-sheet-grid" v-if="pricingType !== 'Flexo'">
          <div class="bb-sheet-kv">
            <div class="bb-sheet-lbl">Cut Sheet Ups</div>
            <div class="bb-sheet-val">{{ sheetData.cut_sheet_ups || 0 }}</div>
          </div>
          <div class="bb-sheet-kv">
            <div class="bb-sheet-lbl">Cut Sheet Qty</div>
            <div class="bb-sheet-val">{{ fmtN(sheetData.cut_sheet_qty) }}</div>
          </div>
          <div class="bb-sheet-kv">
            <div class="bb-sheet-lbl">Wastage</div>
            <div class="bb-sheet-val">{{ fmtN(sheetData.wastage) }}</div>
          </div>
          <div class="bb-sheet-kv bb-sheet-kv-highlight">
            <div class="bb-sheet-lbl">Full Sheet Qty <span class="bb-sheet-tag">📄 Board input</span></div>
            <div class="bb-sheet-val bb-sheet-blue">{{ fmtN(sheetData.full_sheet_qty) }}</div>
          </div>
          <div class="bb-sheet-kv bb-sheet-kv-highlight">
            <div class="bb-sheet-lbl">Req. Cut Sheets <span class="bb-sheet-tag">✂ SFG flow qty</span></div>
            <div class="bb-sheet-val bb-sheet-blue">{{ fmtN(sheetData.req_cut_sheets) }}</div>
          </div>
        </div>
        <div class="bb-sheet-grid" v-if="pricingType === 'Flexo'">
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Ups (across)</div><div class="bb-sheet-val">{{ sheetData.ups || 0 }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Repeat Count (Qty ÷ Ups)</div><div class="bb-sheet-val">{{ fmt(sheetData.bom_repeat_count) }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Reel Length (m)</div><div class="bb-sheet-val">{{ fmtN(sheetData.reel_length) }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Required Length incl. Wastage (m)</div><div class="bb-sheet-val">{{ fmt(sheetData.required_reel_length_m) }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Length per Repeat (m)</div><div class="bb-sheet-val">{{ fmt(sheetData.length_per_repeat_m) }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Reel Area Net (m²)</div><div class="bb-sheet-val">{{ fmtN(sheetData.reel_area_net) }}</div></div>
          <div class="bb-sheet-kv"><div class="bb-sheet-lbl">Wastage Area (m²)</div><div class="bb-sheet-val">{{ fmtN(sheetData.wastage_area) }}</div></div>
          <div class="bb-sheet-kv bb-sheet-kv-highlight"><div class="bb-sheet-lbl">Reel Area (m²) <span class="bb-sheet-tag">🎞 Film input</span></div><div class="bb-sheet-val bb-sheet-blue">{{ fmtN(sheetData.reel_area) }}</div></div>
        </div>
        <div class="bb-sheet-note" v-if="pricingType === 'Flexo'">
          🎞 <b>{{ baseMatName || baseMat }}</b> film → <b>{{ fmt(baseMatQty) }} {{ baseMatUom }}</b> into press
          &nbsp;→&nbsp;
          SFGs flow as <b>{{ fmt(sheetData.required_reel_length_m) }} metres</b> through finishing operations
          &nbsp;→&nbsp;
          🔀 split to <b>{{ fmtN(itemQty) }} pcs</b> at the split point
        </div>
        <div class="bb-sheet-note" v-if="pricingType !== 'Flexo'">
          📄 <b>{{ baseMatName || baseMat }}</b> board → <b>{{ fmtN(sheetData.full_sheet_qty) }} {{ baseMatUom }}</b> into press
          &nbsp;→&nbsp;
          ✂ <b>{{ fmtN(sheetData.req_cut_sheets) }} cut sheets</b> flow through all SFG operations
          &nbsp;→&nbsp;
          🔀 split to <b>{{ fmtN(itemQty) }} items</b> at split point
        </div>

        <!-- Editable drivers + variant inputs (recompute consumption via calculator) -->
        <div class="bb-drivers" style="margin-top:12px;padding:10px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px">
          <div style="font-size:11px;font-weight:700;color:#1a3a5c;margin-bottom:8px">
            Adjust Drivers / Variant Inputs
            <span class="bb-hint" style="font-weight:400">— edit &amp; Recompute to change material consumption</span>
          </div>
          <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end">
            <!-- Common -->
            <div><div class="bb-sheet-lbl">Product / Carton Size</div>
              <input type="text" class="bb-inp" style="width:160px" v-model="drivers.carton_size" @input="onDriverChange" /></div>
            <div><div class="bb-sheet-lbl">Base Material</div>
              <button class="bb-btn bb-btn-sm" @click="changeBaseMaterial" :title="drivers.base_material" style="max-width:170px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ drivers.base_material || 'Pick' }} ✎</button></div>
            <div><div class="bb-sheet-lbl">Material Rate</div>
              <input type="number" min="0" step="0.01" class="bb-inp" style="width:100px" v-model.number="drivers.material_rate" @input="onDriverChange" /></div>
            <div><div class="bb-sheet-lbl">No. of Colors</div>
              <input type="number" min="0" class="bb-inp" style="width:80px" v-model.number="drivers.no_of_colors" @input="onDriverChange" /></div>
            <!-- Offset -->
            <template v-if="pricingType !== 'Flexo'">
              <div><div class="bb-sheet-lbl">No. of Cuts</div>
                <input type="number" min="1" class="bb-inp" style="width:80px" v-model.number="drivers.no_of_cuts" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">No. of Ups</div>
                <input type="number" min="1" class="bb-inp" style="width:80px" v-model.number="drivers.no_of_ups" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Cut-Sheet Ups</div>
                <input type="number" min="0" class="bb-inp" style="width:90px" v-model.number="drivers.cut_sheet_ups" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Full Sheet L</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.full_sheet_l" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Full Sheet W</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.full_sheet_w" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Cut Sheet L</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.cut_sheet_l" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Cut Sheet W</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.cut_sheet_w" @input="onDriverChange" /></div>
              <div class="bb-field"><label>Cut Sheet 2 L (in)</label><input type="number" min="0" class="bb-inp" style="width:90px" v-model.number="drivers.cut_sheet_l_2" @input="onDriverChange" /></div>
              <div class="bb-field"><label>Cut Sheet 2 W (in)</label><input type="number" min="0" class="bb-inp" style="width:90px" v-model.number="drivers.cut_sheet_w_2" @input="onDriverChange" /></div>
              <small v-if="drivers.cut_sheet_l_2 && drivers.cut_sheet_w_2">Full Sheet First — ups are the total per full sheet.</small>
            </template>
            <!-- Flexo -->
            <template v-if="pricingType === 'Flexo'">
              <div><div class="bb-sheet-lbl">Reel Width (mm)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:100px" v-model.number="drivers.reel_width_mm" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Reel Length (m)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:100px" v-model.number="drivers.reel_length_m" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Product W (mm)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:100px" v-model.number="drivers.product_width_mm" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Product L (mm)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:100px" v-model.number="drivers.product_length_mm" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Margin (mm)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.product_margin_mm" @input="onDriverChange" /></div>
              <div><div class="bb-sheet-lbl">Gap (mm)</div>
                <input type="number" min="0" step="0.01" class="bb-inp" style="width:90px" v-model.number="drivers.product_gap_mm" @input="onDriverChange" /></div>
            </template>
            <button :class="['bb-btn', driversDirty ? 'bb-btn-recalc-alert' : 'bb-btn-blue']" @click="recomputeDrivers" :disabled="loading">↻ Recompute</button>
          </div>
        </div>
      </div>
    </div>

    <!-- SFG Operation Chain -->
    <div class="bb-card" v-if="selectedFG">
      <div class="bb-card-title-row">
        <div class="bb-card-title">
          {{ pricingType === 'Flexo' ? 'Flexo SFG Operation Chain' : 'Offset SFG Operation Chain' }}
          <span class="bb-count">{{ operations.length }} ops</span>
          <span class="bb-hint" style="margin-left:8px">Drag ≡ or use ▲▼ to reorder — chain updates automatically</span>
          <button v-if="operations.length" class="bb-btn-compact" @click="compact = !compact" :title="compact ? 'Show full details' : 'Collapse to short rows — see the whole chain and reorder easily'">{{ compact ? '⊞ Expand rows' : '▤ Compact view' }}</button>
        </div>
      </div>

      <div v-if="!operations.length" class="bb-empty" style="padding:12px 14px">
        No operations. Click ↻ Load after selecting FG + CB.
      </div>

      <div v-else :class="{'bb-chain-compact': compact}">
        <div v-if="outputFgOrderError" class="bb-error" style="margin:10px 14px 0">
          <b>Output = FG must be the final active operation.</b> Drag that operation to the end,
          or clear the marker. Creating the BOM is blocked until the chain is complete.
        </div>
        <!-- Chain legend -->
        <div class="bb-chain-legend">
          <span class="bb-leg-in">▶ Input Material</span>
          <span style="color:#888;margin:0 8px">→</span>
          <span style="color:#555;font-weight:600">Operation</span>
          <span style="color:#888;margin:0 8px">→</span>
          <span class="bb-leg-out">SFG Output ▶</span>
          <button class="bb-btn-add-op" @click="addOperation" title="Add an operation / SFG that isn't in the costing breakdown">+ Add Operation</button>
        </div>

        <div v-for="(op, i) in operations" :key="i" :class="['bb-op-block', op.split_to_item_unit ? 'bb-split-block' : '', op.exclude_from_bom ? 'bb-op-excluded' : '']">
        <div v-if="op.exclude_from_bom" class="bb-op-excluded-banner">
          🚫 Excluded from BOM — this operation is skipped during BOM chain creation
        </div>
        <div v-if="op.split_to_item_unit" class="bb-split-banner">
          🔀 Split to Item Unit — output qty becomes <b>{{ (itemQty || mfgQty) | 0 }}</b> (order qty)
        </div>
        <div class="bb-op-row"
             draggable="true"
             @dragstart="onDragStart(i)"
             @dragover="onDragOver"
             @drop="onDrop(i)">

          <!-- Drag handle + seq -->
          <div class="bb-op-drag">
            <button class="bb-move-btn" @click.stop="moveOp(i, -1)" :disabled="i === 0" title="Move up">▲</button>
            <span class="bb-drag-handle" title="Drag to reorder">≡</span>
            <span class="bb-op-seq">{{ i + 1 }}</span>
            <button class="bb-move-btn" @click.stop="moveOp(i, 1)" :disabled="i === operations.length - 1" title="Move down">▼</button>
          </div>

          <!-- Input Material -->
          <div class="bb-op-input">
            <div class="bb-op-label">Input Material</div>
            <div class="bb-op-item-badge bb-badge-in" :title="op.input_item_code">
              {{ op.input_item_name || op.input_item_code || '—' }}
            </div>
            <div class="bb-op-qty">
              <input type="number" v-model.number="op.input_qty" min="0" step="0.001" class="bb-inp bb-inp-xs" />
              <input type="text" v-model="op.input_uom" class="bb-inp bb-inp-uom" list="bb-uom-list" />
            </div>
          </div>

          <div class="bb-op-arrow">→</div>

          <!-- Operation -->
          <div class="bb-op-center">
            <div class="bb-op-spec">{{ op.spec_name }}</div>
            <div class="bb-op-machine">{{ op.machine }}</div>
            <div v-if="op.workstation" class="bb-ws-badge">{{ op.workstation }}</div>
            <div v-else class="bb-no-ws">⚠ no workstation</div>
            <!-- ERPNext Operation override -->
            <div class="bb-op-erp-row">
              <span style="font-size:9px;color:#888;flex-shrink:0">Op:</span>
              <input type="text" v-model="op.erp_operation" class="bb-inp"
                style="width:84px;padding:2px 5px;font-size:10px"
                :placeholder="op.spec_name.substring(0,12)" />
              <button class="bb-btn-link" @click="pickOperation(op)" title="Pick from ERPNext Operations">🔍</button>
            </div>
            <div class="bb-op-erp-row" style="margin-top:2px">
              <span style="font-size:9px;color:#888;flex-shrink:0">WS:</span>
              <input type="text" v-model="op.workstation" class="bb-inp"
                style="width:84px;padding:2px 5px;font-size:10px" placeholder="Workstation" />
              <button class="bb-btn-link" @click="pickWorkstation(op)" title="Pick from ERPNext Workstations">🔍</button>
            </div>
            <div class="bb-op-actions">
            <!-- Split to item unit button -->
            <button :class="['bb-split-btn', op.split_to_item_unit ? 'bb-split-on' : '']"
              @click="setSplitPoint(i)"
              :title="op.split_to_item_unit ? 'Click to remove split point' : 'Set as split-to-item-unit: qty changes to order qty after this op'">
              {{ op.split_to_item_unit ? '🔀 Split ✓' : '🔀 Split' }}
            </button>
            <!-- Exclude from BOM toggle -->
            <button :class="['bb-excl-btn', op.exclude_from_bom ? 'bb-excl-on' : '']"
              @click="op.exclude_from_bom = !op.exclude_from_bom"
              :title="op.exclude_from_bom ? 'Excluded — click to re-include in BOM chain' : 'Exclude this spec from BOM chain (e.g. Proof Board)'">
              {{ op.exclude_from_bom ? '🚫 Excluded' : '⊘ Exclude' }}
            </button>
            <!-- Final Common SFG point -->
            <button :class="['bb-split-btn', op.common_sfg_point ? 'bb-split-on' : '']"
              @click="setCommonSfg(i)"
              :title="op.common_sfg_point ? 'Click to clear' : 'Final Common SFG: SFGs up to here are shared across all FGs; after this they become per-FG'">
              {{ op.common_sfg_point ? '🧩 Common SFG ✓' : '🧩 Common SFG' }}
            </button>
            <!-- Output is FG -->
            <button :class="['bb-excl-btn', op.output_is_fg ? 'bb-split-on' : '']"
              @click="setOutputFg(i)"
              :title="op.output_is_fg ? 'This op produces the FG — click to clear' : 'Mark this op as producing the Finished Good (no separate final FG BOM)'">
              {{ op.output_is_fg ? '🏁 Output = FG ✓' : '🏁 Output = FG' }}
            </button>
            <!-- Quality Inspection -->
            <label class="bb-chk-lbl" style="font-size:10px;justify-content:center;margin-top:4px">
              <input type="checkbox" v-model="op.has_quality_inspection" style="margin-right:3px" />
              QI Required
            </label>
            </div><!-- /bb-op-actions -->
            <div v-if="op.has_quality_inspection" class="bb-op-erp-row" style="margin-top:2px">
              <input type="text" v-model="op.quality_inspection_template" class="bb-inp"
                style="width:84px;padding:2px 5px;font-size:10px" placeholder="QI Template" />
              <button class="bb-btn-link" @click="pickQITemplate(op)" title="Pick Quality Inspection Template">🔍</button>
            </div>
            <div class="bb-op-time">
              <input type="number" v-model.number="op.time_in_mins" min="0" step="1" class="bb-inp bb-inp-xs" />
              <span style="font-size:10px;color:#888">mins</span>
            </div>
          </div>

          <div class="bb-op-arrow">→</div>

          <!-- Output SFG -->
          <div class="bb-op-output">
            <div class="bb-op-label">Output SFG</div>
            <input type="text" v-model="op.sfg_code" class="bb-inp bb-inp-sm" placeholder="SFG item code"
              @blur="onSFGChange(op)" style="margin-bottom:4px" />
            <input type="text" v-model="op.sfg_name" class="bb-inp bb-inp-sm" placeholder="SFG item name"
              @blur="onSFGChange(op)" />
            <div class="bb-op-qty">
              <input type="number" v-model.number="op.output_qty" min="0" step="0.001" class="bb-inp bb-inp-xs" />
              <input type="text" v-model="op.output_uom" class="bb-inp bb-inp-uom" list="bb-uom-list" />
            </div>
          </div>

          <button class="bb-rm-btn" @click="removeOp(i)">×</button>
        </div><!-- /bb-op-row -->

        <!-- Per-operation raw materials — INSIDE the v-for block -->
        <div class="bb-op-mats" v-if="op.materials && op.materials.length > 0">
          <div class="bb-op-mats-title">
            <span>{{ op.is_print ? '🎨 Ink / Colors (' + op.no_of_colors + ')' : '📦 Materials for this operation' }}</span>
            <button class="bb-btn-link" @click="addOpMat(op)" style="font-size:10px">+ Add</button>
          </div>
          <div v-for="(mat, mi) in op.materials" :key="mi" class="bb-mat-row">
            <label class="bb-mat-chk" :title="mat.include ? 'Include in BOM' : 'Excluded from BOM'">
              <input type="checkbox" v-model="mat.include" style="margin-right:4px" />
            </label>
            <span v-if="mat.label" class="bb-color-label">{{ mat.label }}</span>
            <div class="bb-mat-item" @click="searchOpMatItem(mat)" :class="{'bb-mat-item-empty': !mat.item_code}">
              {{ mat.item_code ? (mat.item_name || mat.item_code) : '— Select item —' }}
            </div>
            <input type="number" v-model.number="mat.qty" min="0" step="0.000001" class="bb-inp bb-inp-xs" title="Quantity" />
            <select v-model="mat.uom" class="bb-inp bb-inp-uom" title="UOM">
              <option value="" disabled>Select UOM</option>
              <option v-for="uom in uoms" :key="uom" :value="uom">{{ uom }}</option>
            </select>
            <button class="bb-rm-btn" style="font-size:13px" @click="removeOpMat(op, mi)">×</button>
          </div>
        </div>
        <div class="bb-op-mats bb-op-mats-empty" v-else>
          <span class="bb-hint">No materials for this operation. </span>
          <button class="bb-btn-link" @click="addOpMat(op)">+ Add material</button>
        </div>
        </div><!-- /bb-op-block (closes v-for) -->

        <!-- Chain summary -->
        <div class="bb-chain-summary">
          <span class="bb-leg-in">Base: {{ baseMatName || baseMat || '?' }}</span>
          <span v-for="(op, i) in operations" :key="i">
            → <b>{{ op.spec_name }}</b> → {{ op.sfg_name || op.sfg_code }}
          </span>
          → <b class="bb-fg-badge">{{ selectedFG }}</b>
        </div>
      </div>
    </div>

    <!-- Materials are now embedded under each operation — no separate section needed -->

    <!-- Create BOM Chain -->
    <div class="bb-card bb-create-card" v-if="selectedFG">
      <div style="font-size:12px;color:#555;margin-bottom:10px">
        <template v-if="selectedFGs.length > 1">
          Consolidated build: <b>common SFGs</b> (shared) + per-FG tail + <b>{{ selectedFGs.length }} FG BOMs</b>.
        </template>
        <template v-else>
          Will create <b>{{ operations.length }} SFG BOM(s)</b> (skips existing active BOMs) + <b>1 FG BOM</b> for <b>{{ selectedFG }}</b>
        </template>
      </div>
      <label class="bb-chk-lbl" style="margin-bottom:10px">
        <input type="checkbox" v-model="isDefault" style="margin-right:6px" />
        Set FG BOM as Default
      </label>
      <div style="display:flex;gap:8px">
        <button class="bb-btn bb-btn-create" @click="createBOM" :disabled="!canCreate||saving||outputFgOrderError" style="flex:1">
          {{ saving ? 'Creating…' : (selectedFGs.length > 1 ? ('⚙ Create Consolidated BOM for ' + selectedFGs.length + ' FGs') : ('⚙ Create BOM Chain for ' + selectedFG)) }}
        </button>
        <button class="bb-btn" style="background:#1e40af;color:#fff;padding:10px 16px;border:none;border-radius:5px;cursor:pointer;font-size:13px"
          v-show="!gang" @click="saveConfig" :disabled="!operations.length" title="Save this chain so it reloads next time">
          💾 Save Config
        </button>
        <button class="bb-btn" style="background:#7c3aed;color:#fff;padding:10px 16px;border:none;border-radius:5px;cursor:pointer;font-size:13px"
          v-if="selectedFGs.length <= 1" @click="createVariant" :disabled="!canCreate||saving"
          title="Create an additional non-default (variant) BOM from the current chain — the default stays unchanged">
          ⎘ Create Variant
        </button>
      </div>
      <button class="bb-btn" style="margin-top:8px;width:100%;background:#059669;color:#fff;padding:10px 16px;border:none;border-radius:5px;cursor:pointer;font-size:13px"
        v-if="selectedFG && !gang" @click="submitChain" :disabled="saving"
        title="Submit and link the full draft BOM chain (FG + all SFG sub-BOMs) for this FG — use this if you built the chain earlier and it is still in Draft / not linked">
        ✔ Submit BOM Chain for {{ selectedFG }}
      </button>
    </div>

  </div>

  <div v-else-if="!loading && sourceName" class="bb-empty-page">
    <div>No FG items found in <b>{{ sourceName }}</b>.</div>
    <div v-if="gangSources.length > 1">For gang printing, create or link the individual FGs first. The combined costing row can stay unlinked.</div>
    <div style="margin-top:8px;font-size:12px;color:#888">Create FG items from the Savinda Quotation first.</div>
  </div>

</div>
`,
	});

	var vm = app.mount(el);
	window.__bb_app__ = vm;
}

// ─────────────────────────────────────────────────────────────
function bb_inject_styles() {
	if (document.getElementById('bb-styles')) return;
	var s = document.createElement('style');
	s.id = 'bb-styles';
	s.textContent = `
.bb-page-wrapper .page-content-wrapper{padding:0}
.bb-app{font-family:var(--font-stack,-apple-system,sans-serif);font-size:13px;color:#222;max-width:1200px;margin:0 auto;padding:14px 18px}
.bb-hdr{display:flex;align-items:center;gap:12px;padding:10px 14px;background:#1a3a5c;color:#fff;border-radius:6px;margin-bottom:14px}
.bb-hdr-title{font-size:15px;font-weight:700;display:flex;align-items:center;gap:6px}
.bb-icon{font-size:17px}.bb-sub{font-weight:400;font-size:12px;opacity:.8}
.bb-hdr-meta{font-size:12px;color:#cdd9e8;display:flex;align-items:center;gap:6px}
.bb-tag{background:#2c5f8a;padding:1px 7px;border-radius:3px;font-size:10px;font-weight:600;text-transform:uppercase}
.bb-back-btn{color:#8bb8d8;font-size:12px;text-decoration:none;margin-left:auto}
.bb-back-btn:hover{color:#fff}
.bb-error{background:#fef2f2;border:1px solid #fca5a5;border-radius:5px;padding:10px 14px;color:#b91c1c;margin-bottom:12px}
.bb-loading{text-align:center;padding:30px;color:#888}
.bb-empty{color:#aaa;font-style:italic;font-size:12px}
.bb-empty-page{text-align:center;padding:40px;color:#555}
.bb-card{background:#fff;border:1px solid #e5e7eb;border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.05);margin-bottom:14px;overflow:hidden}
.bb-card-title{font-size:11.5px;font-weight:700;color:#1a3a5c;text-transform:uppercase;letter-spacing:.05em;padding:9px 14px;border-bottom:1px solid #eef2f8;background:#f8faff}
.bb-card-title-row{display:flex;align-items:center;justify-content:space-between;padding:8px 14px;border-bottom:1px solid #eef2f8;background:#f8faff}
.bb-hint{font-size:10px;color:#888;font-style:italic;font-weight:400;text-transform:none;letter-spacing:0}
.bb-count{background:#1a3a5c;color:#fff;border-radius:10px;padding:1px 7px;font-size:10px;margin-left:5px;text-transform:none}
.bb-row{display:flex;gap:10px;padding:12px 14px;flex-wrap:wrap;align-items:flex-start}
.bb-field{display:flex;flex-direction:column;gap:4px}
.bb-field label{font-size:11px;font-weight:600;color:#555}
.bb-inp{padding:6px 8px;border:1px solid #d1d5db;border-radius:4px;font-size:12.5px;width:100%;box-sizing:border-box}
.bb-inp:focus{outline:none;border-color:#1a3a5c}
.bb-inp-sm{padding:4px 6px;font-size:12px}
.bb-inp-xs{width:70px!important;padding:3px 5px;font-size:11px}
.bb-inp-uom{width:50px!important;padding:3px 5px;font-size:11px}
select.bb-inp-uom{width:100px!important}
.bb-sel{cursor:pointer}
.bb-warn-tag{background:#fef9c3;color:#854d0e;border-radius:3px;padding:1px 5px;font-size:10px;margin-left:4px;font-weight:400;text-transform:none;letter-spacing:0}
.bb-btn{padding:6px 12px;border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:600}
.bb-btn-blue{background:#1a3a5c;color:#fff}
.bb-btn-recalc-alert{background:#b45309;color:#fff;animation:bb-pulse 1.5s infinite}
.bb-btn-blue:hover:not(:disabled){background:#2c5f8a}
.bb-btn-blue:disabled{opacity:.5;cursor:not-allowed}
.bb-btn-sm{background:#f3f4f6;color:#374151;border:1px solid #d1d5db;padding:4px 8px}
.bb-btn-sm:hover{background:#e5e7eb}
.bb-btn-create{background:#166534;color:#fff;padding:10px 24px;font-size:14px;width:100%;border-radius:5px;border:none;cursor:pointer;font-weight:700}
.bb-btn-create:hover:not(:disabled){background:#14532d}
.bb-btn-create:disabled{background:#9ca3af;cursor:not-allowed}
.bb-create-card{padding:16px 14px}
.bb-chk-lbl{display:flex;align-items:center;font-size:13px;cursor:pointer}
.bb-rm-btn{background:transparent;border:none;color:#dc2626;font-size:18px;cursor:pointer;padding:0 4px;line-height:1;flex-shrink:0}
.bb-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.bb-tbl th{background:#1a3a5c;color:#fff;padding:7px 10px;text-align:left;font-size:11px;font-weight:600}
.bb-tbl td{padding:5px 10px;border-bottom:1px solid #f0f0f0;vertical-align:middle}
.bb-dim{color:#666;font-size:12px}
/* Operation chain */
.bb-chain-legend{display:flex;align-items:center;padding:8px 14px;background:#f0f4ff;font-size:11px;color:#555}
.bb-btn-add-op{margin-left:auto;border:1px solid #2c7be5;background:#2c7be5;color:#fff;padding:4px 10px;border-radius:4px;cursor:pointer;font-size:11px;font-weight:600}
.bb-btn-add-op:hover{background:#1a5fc4}
.bb-leg-in{background:#dbeafe;color:#1e40af;padding:2px 8px;border-radius:3px;font-weight:600}
.bb-leg-out{background:#dcfce7;color:#166534;padding:2px 8px;border-radius:3px;font-weight:600}
/* Sheet requirements */
.bb-sheet-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;margin-bottom:12px}
.bb-sheet-kv{background:#f8faff;border:1px solid #e5e7eb;border-radius:5px;padding:8px 12px}
.bb-sheet-kv-highlight{background:#f0f4ff;border-color:#c7d7f0}
.bb-sheet-lbl{font-size:10.5px;color:#888;margin-bottom:4px;font-weight:600;text-transform:uppercase;letter-spacing:.03em}
.bb-sheet-val{font-size:15px;font-weight:700;color:#1a3a5c;font-family:monospace}
.bb-sheet-blue{color:#1d4ed8}
.bb-sheet-tag{background:#dbeafe;color:#1e40af;border-radius:3px;padding:1px 5px;font-size:9px;font-weight:600;text-transform:none;letter-spacing:0;margin-left:4px}
.bb-sheet-note{font-size:11.5px;color:#555;background:#fafafa;border-radius:4px;padding:7px 10px;line-height:1.6}
.bb-op-block{border-bottom:2px solid #e5e7eb}
@keyframes bb-pulse{0%,100%{opacity:1}50%{opacity:.7}}
.bb-split-block{border-color:#7c3aed;border-width:2px}
.bb-split-banner{background:#ede9fe;color:#5b21b6;font-size:11px;font-weight:600;padding:4px 14px;border-bottom:1px solid #c4b5fd}
.bb-split-btn{border:1px solid #9ca3af;background:#f9fafb;color:#374151;padding:3px 7px;border-radius:4px;cursor:pointer;font-size:10px;margin-top:4px}
.bb-split-on{background:#7c3aed!important;color:#fff!important;border-color:#7c3aed!important}
.bb-op-row{display:flex;align-items:flex-start;gap:8px;padding:10px 14px;cursor:grab;transition:background .1s}
.bb-op-row:hover{background:#fafbff}
.bb-op-drag{display:flex;flex-direction:column;align-items:center;gap:2px;padding-top:4px;min-width:24px}
.bb-drag-handle{font-size:16px;color:#9ca3af;line-height:1}
.bb-op-seq{font-size:10px;font-weight:700;color:#9ca3af}
.bb-op-input,.bb-op-output{display:flex;flex-direction:column;gap:4px;flex:1;min-width:160px}
.bb-op-center{display:flex;flex-direction:column;gap:4px;min-width:240px;max-width:380px;align-items:center;padding:0 4px}
.bb-op-label{font-size:9.5px;font-weight:700;color:#888;text-transform:uppercase;letter-spacing:.04em}
.bb-op-item-badge{font-size:11px;font-weight:600;padding:3px 8px;border-radius:3px;word-break:break-word}
.bb-badge-in{background:#dbeafe;color:#1e40af}
.bb-op-spec{font-size:13px;font-weight:700;color:#1a3a5c;text-align:center}
.bb-op-machine{font-size:11px;color:#666;text-align:center}
.bb-op-time{display:flex;align-items:center;gap:4px;margin-top:4px}
.bb-op-qty{display:flex;align-items:center;gap:4px;margin-top:4px}
.bb-op-arrow{font-size:20px;color:#9ca3af;padding-top:30px;flex-shrink:0}
.bb-ws-badge{background:#dcfce7;color:#166534;padding:2px 7px;border-radius:3px;font-size:10.5px;font-weight:600}
.bb-no-ws{color:#dc2626;font-size:10.5px}
.bb-chain-summary{padding:8px 14px 12px;font-size:11px;color:#555;background:#f8faff;display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.bb-fg-badge{color:#166534;font-size:12px}
/* Global CB row */
.bb-global-cb-row{display:flex;align-items:center;gap:10px;padding:8px 14px;background:#f0f4ff;border-bottom:1px solid #dde4f0;flex-wrap:wrap}
.bb-global-cb-lbl{font-size:12px;font-weight:600;color:#1a3a5c;white-space:nowrap}
/* Operation materials */
.bb-op-mats{background:#fefce8;border-top:1px solid #fef08a;padding:8px 14px 10px 56px}
.bb-op-mats-empty{background:#f9fafb;border-top:1px solid #f0f0f0;padding:6px 14px 6px 56px}
.bb-op-mats-title{font-size:10.5px;font-weight:700;color:#92400e;margin-bottom:6px;display:flex;align-items:center;justify-content:space-between}
.bb-mat-row{display:flex;align-items:center;gap:6px;margin-bottom:4px}
.bb-mat-chk{display:flex;align-items:center;flex-shrink:0}
.bb-color-label{background:#7c3aed;color:#fff;padding:1px 7px;border-radius:10px;font-size:10px;font-weight:700;white-space:nowrap;flex-shrink:0}
.bb-mat-item{flex:1;padding:4px 8px;background:#fff;border:1px solid #d1d5db;border-radius:4px;cursor:pointer;font-size:12px;min-width:120px}
.bb-mat-item:hover{border-color:#1a3a5c;background:#f0f4ff}
.bb-mat-item-empty{color:#9ca3af;font-style:italic}
/* Exclude from BOM */
.bb-excl-btn{border:1px solid #d1d5db;background:#f9fafb;color:#6b7280;padding:3px 8px;border-radius:4px;cursor:pointer;font-size:10px;margin-top:4px;font-weight:600}
.bb-excl-btn:hover{background:#fee2e2;border-color:#fca5a5;color:#dc2626}
.bb-excl-on{background:#fee2e2!important;color:#dc2626!important;border-color:#fca5a5!important}
.bb-op-excluded .bb-op-row{opacity:0.45;background:#f9fafb}
.bb-op-excluded .bb-op-mats,.bb-op-excluded .bb-op-mats-empty{opacity:0.4}
.bb-op-excluded-banner{background:#fee2e2;color:#991b1b;font-size:11px;font-weight:600;padding:4px 14px;border-bottom:1px solid #fca5a5}
/* ERPNext Operation / QI row */
.bb-op-erp-row{display:flex;align-items:center;gap:3px;margin-top:3px;width:100%}
.bb-btn-link{background:none;border:none;cursor:pointer;color:#1a3a5c;font-size:13px;padding:0 2px;line-height:1;flex-shrink:0}
.bb-btn-link:hover{color:#2c5f8a}
/* Compact view toggle + horizontal op actions + move up/down buttons */
.bb-op-actions{display:flex;flex-wrap:wrap;gap:4px;justify-content:center;margin-top:4px}
.bb-op-actions .bb-split-btn,.bb-op-actions .bb-excl-btn,.bb-op-actions .bb-chk-lbl{margin-top:0}
.bb-move-btn{border:1px solid #d1d5db;background:#f9fafb;color:#6b7280;border-radius:3px;cursor:pointer;font-size:9px;line-height:1;padding:2px 5px}
.bb-move-btn:hover:not(:disabled){background:#dbeafe;border-color:#2c7be5;color:#1e40af}
.bb-move-btn:disabled{opacity:.3;cursor:default}
.bb-btn-compact{margin-left:12px;border:1px solid #cbd5e1;background:#fff;color:#334155;border-radius:4px;cursor:pointer;font-size:11px;font-weight:600;padding:3px 10px}
.bb-btn-compact:hover{background:#f1f5f9;border-color:#2c7be5;color:#1e40af}
.bb-chain-compact .bb-op-mats,.bb-chain-compact .bb-op-mats-empty,.bb-chain-compact .bb-op-actions,.bb-chain-compact .bb-op-erp-row,.bb-chain-compact .bb-op-time,.bb-chain-compact .bb-op-qty,.bb-chain-compact .bb-op-label,.bb-chain-compact .bb-op-machine{display:none}
.bb-chain-compact .bb-op-row{padding:5px 14px}
.bb-chain-compact .bb-op-arrow{padding-top:6px}
.bb-chain-compact .bb-inp-sm{padding:2px 6px}
`;
	document.head.appendChild(s);
}

// Copyright (c) 2026, Techincglobal.com and contributors
// Offset Calculator — Frappe 15 Desk Page
// Route: /app/offset-calculator

frappe.pages['offset-calculator'].on_page_load = function (wrapper) {
	var page = frappe.ui.make_app_page({
		parent: wrapper,
		title: '',
		single_column: true,
	});
	// Hide the standard page-head to give the calculator full viewport height
	$(wrapper).addClass('oc-page-wrapper');
	$(wrapper).find('.page-head').hide();
	var mountEl = document.createElement('div');
	mountEl.id = 'oc-mount';
	page.main[0].appendChild(mountEl);
	oc_inject_styles();
	oc_mount_app(mountEl);

	// Usability: stop the mouse wheel from changing a focused number input. Scrolling over a
	// focused number field blurs it (value stays put) and lets the page scroll normally.
	wrapper.addEventListener('wheel', function (e) {
		var a = document.activeElement;
		if (a && a.tagName === 'INPUT' && a.type === 'number' && a === e.target) {
			a.blur();
		}
	}, { passive: true });
};

frappe.pages['offset-calculator'].on_page_show = function (wrapper) {
	if (window.__oc_app__) window.__oc_app__.checkUrlRef();
};

// ─────────────────────────────────────────────────────────────
//  APP
// ─────────────────────────────────────────────────────────────

function oc_mount_app(el) {

	var API = {
		getSpecs: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_specs',
		getMachines: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_machines',
		calculate: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.calculate',
		itemRate: 'nxtgen_savinda_pricing_calculator.nxtgen_savinda_pricing_calculator.doctype.calculation_breakdown.calculation_breakdown.get_item_rate',
		save: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.save_costing',
		load: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.load_costing',
		getInquiryBreakdowns: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_inquiry_breakdowns',
		getOffsetInks: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_offset_inks',
		getFlexoFoils: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_flexo_foils',
		getFinishings: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_finishings',
		getSwitcher: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_calc_switcher',
		createVariant: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.create_variant_for_switcher',
		deleteVariant: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.delete_calc_variant',
		getCalcCostItems: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_calculation_cost_items',
		isolateCalculation: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.isolate_calculation_for_cost_item',
	};

	function debounce(fn, ms) {
		var t;
		return function () { var a = arguments, ctx = this; clearTimeout(t); t = setTimeout(function () { fn.apply(ctx, a); }, ms); };
	}
	function fmtCur(v) {
		return parseFloat(v || 0).toLocaleString('en-LK', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
	}
	function fmtNum(v) { return Math.round(v || 0).toLocaleString('en-LK'); }
	function fmtRate(v) {
		var n = parseFloat(v || 0);
		if (n === 0) return '0.00';
		if (Math.abs(n) >= 1) return n.toLocaleString('en-LK', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
		// Small values like 0.0024: show up to 6 significant figures
		var s = n.toPrecision(6);
		return parseFloat(s).toString();
	}
	function fmtQty(v) {
		var n = parseFloat(v || 0);
		if (n === 0) return '0';
		if (Math.abs(n) >= 1) return n.toLocaleString('en-LK', { minimumFractionDigits: 0, maximumFractionDigits: 4 });
		return n.toPrecision(6);
	}

	var app = Vue.createApp({

		data() {
			return {
				loading: true,
				calcLoading: false,
				saveLoading: false,
				calcError: '',
				savedDocName: '',
				_draftReady: false,  // gates autosave until the initial load settles
				inquiryGuidance: {tiep: '', materials: [], inquiry: ''},
				costSheetRef: '',  // Cost Sheet to return to when clicking Back
				// Calculation switcher panel — sibling qty breaks + finishing variants of this item
				switcher: { qty_breaks: [], finishing_variants: [], item_name: '', cost_item: '' },
				switcherTab: 'qty',
				switcherLoading: false,
				switcherOpen: true,
				viewOnly: false,   // Set to true via ?view_only=1 — disables editing
				sheetExpanded: true,  // Offset: Sheet Requirements collapsible
				flexoExpanded: true,  // Flexo: Reel Requirements collapsible

				allSpecs: [],
				allMachines: [],

				// Selected machine object (not just name)
				selectedMachine: null,
				// machineSpecState[cost_fact] = { selected_item, attr_values, rate, req_qty }
				machineSpecState: {},

				// Flexo: top-level printing machine selection
				flexoPrintMachine: '',

				selectedSpecNames: [],
				specState: {},
				autoSelectOperations: [],
				needsAutoSelect: false,

				// Finishing multi-select — display-only labels printed on the quotation (no cost
				// impact). Options come from the Finishing master; initialised from the inquiry.
				allFinishings: [],
				selectedFinishings: [],
				finishingPick: '',
				needsFinishingAutoSelect: false,

				// Manual overrides for the calculated requirement values (only wastage is editable).
				// Key → number; when set, calculate() uses it and cascades to the dependent totals.
				sheetOverrides: {},

				// Material link-field
				matSearch: '', matResults: [], matOpen: false,
				matLoading: false, matHighlight: 0, matTimer: null,
				systemRate: null, rateSource: '', rateLoading: false, rateFailed: false,
				ratePendingCalc: false,

				form: {
					// Common
					pricing_type: 'Offset',
					customer_name: '', ref: '', price_list: '', carton_size: '',
					material_type: 'Existing', base_material: '', custom_material_name: '', material_rate: 0,
					no_of_colors: 4, item_qty: 1000,
					profit_margin: 15, extra_prod_cost_pct: 10, tax_sscl: false, tax_vat: false, remarks: '',
					// Offset-specific
					full_sheet_l: 0, full_sheet_w: 0,
					cut_sheet_l: 0, cut_sheet_w: 0, cut_sheet_l_2: 0, cut_sheet_w_2: 0,
					no_of_cuts: 2, no_of_ups: 4,
					// Flexo-specific
					reel_width_mm: 0,
					reel_length_m: 0,
					product_width_mm: 0, product_length_mm: 0,
					product_margin_mm: 4, product_gap_mm: 3,
					plate_price: 0,
					plate_count: 0, plate_count_manual: 0,
				},

				calc: { sheet: null, cost_rows: [], group_totals: {}, pricing: null },
				additionalBreakdowns: [],
				boardCountMode: 'Required',
				newBreakdownQty: '',
				manualCosts: [],   // ad-hoc user cost lines: {name, qty, rate, cost_group}
				collapsedGroups: {},
				collapsedSpecs: {},

				// Production Assignment dialog
				allInks: [],
				allFoils: [],
				inkDialog: null,
				inkDialogState: { machine: '', cycles: 1, csc: false, inks: [], foils: [], manual_process: false, manual_unit: 'Fixed Amount', manual_unit_cost: 0 },
				inkNewInk: '', inkNewPct: 100, inkNewGsm: '',
				foilNewName: '', foilNewGroup: 'COLD', foilNewPct: 100,
			};
		},

		computed: {
			selectedSpecs() {
				var n = this.selectedSpecNames;
				return this.allSpecs.filter(function (s) { return n.indexOf(s.spec_name) > -1; });
			},
			specsByGroup() {
				var g = {};
				// Printing spec first within each group (Offset "Print" and Flexo printing spec),
				// then alphabetically. Flexo has no separate top machine card — printing is a
				// spec shown at the top, just like Offset.
				function isPrint(s) {
					return s.spec_name === 'Print'
						|| (s.has_machine && (s.machines || []).some(function (m) { return m.is_printing_machine; }));
				}
				var sorted = this.allSpecs.slice().sort(function (a, b) {
					var pa = isPrint(a), pb = isPrint(b);
					if (pa && !pb) return -1;
					if (pb && !pa) return 1;
					return a.spec_name < b.spec_name ? -1 : a.spec_name > b.spec_name ? 1 : 0;
				});
				sorted.forEach(function (s) {
					var gr = s.group || 'Other';
					if (!g[gr]) g[gr] = [];
					g[gr].push(s);
				});
				return g;
			},
			isOffset() { return this.form.pricing_type === 'Offset'; },
			isFlexo() { return this.form.pricing_type === 'Flexo'; },
			totalOrderQty() {
				// form.item_qty is always the canonical total; additionalBreakdowns are the splits for sheet calc only
				return parseFloat(this.form.item_qty) || 0;
			},
			hasBreakdowns() { return this.additionalBreakdowns.length > 0; },
			// Colors added by selected specs (e.g. Gold Color = +1)
			addedColors() {
				return this.selectedSpecs.reduce(function (s, sp) { return s + (parseInt(sp.adds_colors) || 0); }, 0);
			},
			// Effective colors = base input + colors added by selected specs
			effectiveColors() {
				return (parseInt(this.form.no_of_colors) || 0) + this.addedColors;
			},
			// Plate count: manual value if the user set one, else auto = effective colors
			plateCount() {
				return this.form.plate_count_manual ? (parseInt(this.form.plate_count) || 0) : this.effectiveColors;
			},
			// Cost rows grouped into sections (Preparation / Material / Production) with subtotals
			groupedCostRows() {
				var rows = (this.calc && this.calc.cost_rows) || [];
				var order = ['Preparation', 'Material', 'Production', 'Outsource'];
				var groups = {};
				rows.forEach(function (r) {
					var g = r.cost_group || 'Other';
					if (!groups[g]) groups[g] = { group: g, rows: [], subtotal: 0 };
					groups[g].rows.push(r);
					groups[g].subtotal += parseFloat(r.amount) || 0;
				});
				var out = [];
				order.forEach(function (g) { if (groups[g]) { out.push(groups[g]); delete groups[g]; } });
				Object.keys(groups).forEach(function (g) { out.push(groups[g]); });
				return out;
			},
			isFlexoDialog() { return this.isFlexo; },
			// Foil-only assignment: a dedicated foil spec (Allow Foil Assignment, no machine).
			// The dialog then shows ONLY the foil picker — no machine, cycles, inks or manual process.
			isFoilOnlyDialog() {
				return !!(this.inkDialog && this.inkDialog.allow_foil_assignment && !this.inkDialog.has_machine);
			},
			isDialogMachinePrinting() {
				if (!this.inkDialog || !this.inkDialogState.machine) return false;
				var mList = this.inkDialog.machines || [];
				var mData = mList.find(function (m) { return m.machine === this.inkDialogState.machine; }, this);
				return mData ? !!mData.is_printing_machine : false;
			},
			isDialogMachineInkAllowed() {
				if (!this.inkDialog || !this.inkDialogState.machine) return false;
				var mList = this.inkDialog.machines || [];
				var mData = mList.find(function (m) { return m.machine === this.inkDialogState.machine; }, this);
				return mData ? !!mData.allow_ink_assignment : false;
			},
			// Filtered ink list for the current dialog spec
			dialogInkList() {
				var allowed = this.inkDialog && this.inkDialog.allowed_inks;
				if (allowed && allowed.length) {
					var self = this;
					return self.allInks.filter(function (ink) { return allowed.indexOf(ink.ink_name) !== -1; });
				}
				return this.allInks;
			},
			// Filtered foil list for the current dialog spec — restricted to the spec's Allowed Foils
			// (Offset Spec.allowed_foils) when set, else all foils. Calculation is unchanged.
			dialogFoilList() {
				var allowed = this.inkDialog && this.inkDialog.allowed_foils;
				if (allowed && allowed.length) {
					return this.allFoils.filter(function (f) { return allowed.indexOf(f.name) !== -1; });
				}
				return this.allFoils;
			},

			// Auto-include material row check
			materialReady() {
				var matOk = this.form.material_type === 'Custom'
					? !!(this.form.custom_material_name && this.form.custom_material_name.trim())
					: !!(this.form.base_material);
				return !!(matOk && this.form.material_rate && this.form.item_qty && !this.rateBlocked);
			},
			isCustomMaterial() { return this.form.material_type === 'Custom'; },
			rateTooLow() {
				return !this.viewOnly && !this.isCustomMaterial && !!this.form.base_material && this.systemRate !== null
					&& Number(this.form.material_rate) < this.systemRate;
			},
			rateBlocked() {
				return !this.isCustomMaterial && !!this.form.base_material
					&& (this.rateLoading || this.rateFailed || this.rateTooLow);
			},

			// Flexo reel requirements card — show when flexo calc done
			flexoReady() {
				return this.isFlexo && this.calc.sheet && this.calc.sheet.reel_area > 0;
			},

			// Flexo: the spec that has printing machines (is_printing_machine=1)
			flexoPrintingSpec() {
				return this.allSpecs.find(function (s) {
					return s.has_machine && (s.machines || []).some(function (m) { return m.is_printing_machine; });
				}) || null;
			},
			// Flexo: list of printing machines from that spec
			flexoPrintingMachines() {
				var spec = this.flexoPrintingSpec;
				if (!spec) return [];
				return (spec.machines || []).filter(function (m) { return m.is_printing_machine; });
			},
			// Flexo: info object of the currently selected printing machine
			selectedFlexoPrintMachineInfo() {
				var self = this;
				return this.flexoPrintingMachines.find(function (m) { return m.machine === self.flexoPrintMachine; }) || null;
			},

			calcPayload() {
				var self = this;
				var specs = this.selectedSpecs.map(function (spec) {
					var st = self.specState[spec.spec_name] || {};
					var facts = (spec.cost_facts || []).filter(function (cf) {
						// Manual-select cost facts are only included when the user ticks them.
						// Non-manual cost facts are always auto-included (existing behaviour).
						if (!cf.manual_select) return true;
						var s = st[cf.cost_fact] || {};
						return !!s._included;
					}).map(function (cf) {
						var cfst = st[cf.cost_fact] || {};
						var hasItems = cf.master && cf.master.items && cf.master.items.length > 0;
						var usesMachineRate = cf.rate_source === 'Selected Machine Rate';
						var rate = usesMachineRate ? 0 : parseFloat(cfst.rate || 0);
						if (!rate && !hasItems && !usesMachineRate) rate = parseFloat(self.form.material_rate || 0);
						var out = {
							cost_fact: cf.cost_fact, is_primary: cf.is_primary,
							rate_source: cf.rate_source || 'Standard Rate',
							machine_source: cf.machine_source || 'Current Spec',
							selected_item: cfst.selected_item || '',
							attribute_values: cfst.attr_values || {},
							rate: rate, req_qty: parseFloat(cfst.req_qty || 0),
						};
						// Multi-block cost facts send their repeatable block rows; the engine
						// emits one cost line per block.
						if (cf.master && cf.master.allow_multiple_blocks) {
							out.blocks = Array.isArray(cfst.blocks) ? cfst.blocks : [];
						}
						return out;
					});
					return {
						name: spec.name || '',
						parent_spec: spec.parent_spec || '',
						spec_name: spec.spec_name,
						group: spec.group || '',
						has_machine: spec.has_machine || 0,
						allow_foil_assignment: spec.allow_foil_assignment || 0,
						flexo_foil_area_basis: spec.flexo_foil_area_basis || "Net Reel Area",
						flexo_wastage_overwrite: spec.flexo_wastage_overwrite || 0,
						flexo_wastage_pct: spec.flexo_wastage_pct || 0,
						adds_colors: spec.adds_colors || 0,
						units: spec.units || 'Full sheet',
						skip_machine_if_spec: spec.skip_machine_if_spec || '',
						machines: spec.machines || [],
						machine_assignment: {
							machine: st._machine || '',
							cycles: parseInt(st._cycles || 1),
							customer_sample_colors: !!(st._csc),
							inks: st._inks || [],
							foils: st._foils || [],
							manual_process: !!(st._manual_process),
							manual_unit: st._manual_unit || 'Fixed Amount',
							manual_unit_cost: parseFloat(st._manual_unit_cost || 0),
							skip_machine: self.effectiveSkip(spec.spec_name),
						},
						cost_facts: facts,
					};
				});

				// Machine spec — same structure as a regular spec
				var machine_spec = null;
				if (this.selectedMachine) {
					var mfacts = (this.selectedMachine.cost_facts || []).map(function (cf) {
						var mst = self.machineSpecState[cf.cost_fact] || {};
						return {
							cost_fact: cf.cost_fact, is_primary: cf.is_primary,
							rate_source: cf.rate_source || 'Standard Rate',
							machine_source: cf.machine_source || 'Current Spec',
							selected_item: mst.selected_item || '',
							attribute_values: mst.attr_values || {},
							rate: parseFloat(mst.rate || 0),
							req_qty: parseFloat(mst.req_qty || 0),
						};
					});
					machine_spec = {
						spec_name: this.selectedMachine.spec_name,
						group: 'Machine',
						cost_facts: mfacts,
					};
				}
				var formData = Object.assign({}, this.form);
				// breakdown_qtys = individual split quantities (sheet calc only); item_qty = total (all formulas)
				formData.board_count_mode = this.boardCountMode;
				formData.breakdown_qtys = this.boardCountMode === 'Breakdown' && this.additionalBreakdowns.length > 0
					? this.additionalBreakdowns.map(function (q) { return parseFloat(q) || 0; })
					: [];
				// Manual ad-hoc cost lines (only valid rows: have a name and a non-zero amount)
				formData.manual_costs = (this.manualCosts || [])
					.map(function (m) {
						return {
							name: (m.name || '').trim(),
							qty: parseFloat(m.qty) || 0,
							rate: parseFloat(m.rate) || 0,
							cost_group: m.cost_group || 'Production',
						};
					})
					.filter(function (m) { return m.name && m.qty * m.rate; });
				return { form: formData, selected_specs: specs, machine_spec: machine_spec, finishing: this.selectedFinishings.slice(), sheet_overrides: Object.assign({}, this.sheetOverrides) };
			},
		},

		mounted() {
			// Read URL params before loadData so specs/machines load for the right type
			var urlParams = new URLSearchParams(window.location.search);
			var pt = urlParams.get('pricing_type');
			if (pt === 'Flexo' || pt === 'Offset') {
				this.form.pricing_type = pt;
			}
			if (this.form.pricing_type === 'Flexo') this.form.extra_prod_cost_pct = 0;
			var ops = urlParams.get('operations');
			if (ops) {
				this.autoSelectOperations = ops.split('|').filter(Boolean);
			}
			if (urlParams.get('view_only') === '1') this.viewOnly = true;
			// Read bqtys — breakdown split quantities passed from Cost Sheet (affect sheet calc only)
			var bqtys = urlParams.get('bqtys');
			if (bqtys) {
				var qtys = bqtys.split(',').map(function (q) { return parseFloat(q) || 0; }).filter(function (q) { return q > 0; });
				if (qtys.length > 0) {
					this.additionalBreakdowns = qtys;
					this.boardCountMode = 'Breakdown';
					// Total order qty = sum of all splits
					this.form.item_qty = qtys.reduce(function (s, q) { return s + q; }, 0);
				}
			}
			this.loadData();
			// Flush the draft synchronously if the tab is closed / navigated away
			this._flushBound = this._flushDraft.bind(this);
			window.addEventListener('beforeunload', this._flushBound);
		},

		beforeUnmount() {
			if (this._flushBound) window.removeEventListener('beforeunload', this._flushBound);
		},

		methods: {

			checkUrlRef() {
				// Read ?ref=CB-xxx from URL — survives page refresh
				var urlParams = new URLSearchParams(window.location.search);
				var name = urlParams.get('ref') || urlParams.get('name') || '';

				// Also check frappe.route_options (set by frappe.set_route)
				var opts = frappe.route_options || {};
				name = name || opts.name || opts.ref || '';
				frappe.route_options = {};

				// Also store cost_sheet ref for back button
				var cs = urlParams.get('cost_sheet') || opts.cost_sheet || '';
				if (cs) this.costSheetRef = cs;
				this.loadMaterialGuidance(name);

				var self = this;
				// An unsaved draft (from an accidental reload before Save) wins — restore
				// the user's work-in-progress instead of the (older) DB copy / a blank form.
				if (this.restoreDraft()) {
					if (name && !this.savedDocName) this.savedDocName = name;
					setTimeout(function () { self._draftReady = true; }, 400);
					return;
				}

				if (name && name !== this.savedDocName) {
					this.savedDocName = name;
					this.loadExisting(name);
				} else if (!name) {
					// New calculation → auto-select specs flagged "Auto Select" (cascades children)
					this._autoSelectDefaults();
					// …and pre-fill the finishing multi-select from the inquiry's operations.
					this._autoSelectFinishingsFromOperations();
				}
				// Enable autosave once the initial (async) load has settled
				setTimeout(function () { self._draftReady = true; }, 1500);
			},

			loadData() {
				var self = this;
				var pt = self.form.pricing_type || 'Offset';
				var done = 0;
				function check() { done++; if (done >= 3) { self.loading = false; self.checkUrlRef(); } }
				frappe.call({
					method: API.getSpecs, args: { pricing_type: pt }, callback: function (r) {
						self.allSpecs = r.message || [];
						if (self.needsAutoSelect) { self.needsAutoSelect = false; self._autoSelectFromOperations(); }
						check();
					}
				});
				frappe.call({ method: API.getMachines, args: { pricing_type: pt }, callback: function (r) { self.allMachines = r.message || []; check(); } });
				// Load inks + foils (needed for both Offset and Flexo Production Assignment)
				var inkDone = 0;
				function checkInkFoil() { inkDone++; if (inkDone >= 2) check(); }
				if (!self.allInks.length) {
					frappe.call({ method: API.getOffsetInks, callback: function (r) { self.allInks = r.message || []; checkInkFoil(); } });
				} else { checkInkFoil(); }
				if (!self.allFoils.length) {
					frappe.call({ method: API.getFlexoFoils, callback: function (r) { self.allFoils = r.message || []; checkInkFoil(); } });
				} else { checkInkFoil(); }
				// Finishing master (for the finishing multi-select) — non-blocking.
				frappe.call({
					method: API.getFinishings, callback: function (r) {
						self.allFinishings = r.message || [];
						if (self.needsFinishingAutoSelect) { self.needsFinishingAutoSelect = false; self._autoSelectFinishingsFromOperations(); }
					}
				});
			},

			// Reload specs when pricing type changes
			onPricingTypeChange() {
				var self = this;
				self.form.extra_prod_cost_pct = self.form.pricing_type === 'Flexo' ? 0 : 10;
				self.loading = true;
				self.selectedSpecNames = [];
				self.specState = {};
				self.selectedMachine = null;
				self.machineSpecState = {};
				self.flexoPrintMachine = '';
				self.calc = { sheet: null, cost_rows: [], group_totals: {}, pricing: null };
				var pt = self.form.pricing_type || 'Offset';
				var done = 0;
				function check() { done++; if (done >= 2) { self.loading = false; } }
				frappe.call({ method: API.getSpecs, args: { pricing_type: pt }, callback: function (r) { self.allSpecs = r.message || []; self._autoSelectDefaults(); check(); } });
				frappe.call({ method: API.getMachines, args: { pricing_type: pt }, callback: function (r) { self.allMachines = r.message || []; check(); } });
			},

			// ── Machine ──
			selectMachine(machineName) {
				var self = this;
				if (!machineName) {
					self.selectedMachine = null;
					self.machineSpecState = {};
					self.scheduleCalc();
					return;
				}
				var m = this.allMachines.find(function (x) { return x.spec_name === machineName; });
				self.selectedMachine = m || null;
				self.machineSpecState = {};
				if (m) {
					(m.cost_facts || []).forEach(function (cf) {
						var items = (cf.master && cf.master.items) || [];
						var sel = items.length === 1 ? items[0].item : '';
						var rate = (items.length === 1 && items[0].is_fix_rate) ? (items[0].rate || 0) : 0;
						self.machineSpecState[cf.cost_fact] = { selected_item: sel, attr_values: self._defaultAttrValues(cf), rate: rate, req_qty: 0, blocks: [] };
					});
				}
				this.scheduleCalc();
			},

			// ── Flexo printing machine (top-level card) ──
			onFlexoPrintMachineChange(machineName) {
				var self = this;
				this.flexoPrintMachine = machineName;
				var spec = this.flexoPrintingSpec;
				if (!spec) { this.scheduleCalc(); return; }
				var specName = spec.spec_name;
				// Auto-select the printing spec when a machine is chosen
				if (machineName && this.selectedSpecNames.indexOf(specName) === -1) {
					this.selectedSpecNames.push(specName);
					this.initSpecState(specName);
				}
				// Assign machine into spec state
				if (this.specState[specName]) {
					this.specState[specName]._machine = machineName || '';
				}
				this.scheduleCalc();
			},

			// ── Specs (checkboxes) ──
			toggleSpec(specName) {
				if (this.isSelected(specName)) {
					this._deselectSpec(specName);
				} else {
					this._selectSpec(specName);
				}
				this.scheduleCalc();
			},
			// Select a spec and cascade-select ALL its children (recursively)
			_selectSpec(specName) {
				var self = this;
				if (self.selectedSpecNames.indexOf(specName) === -1) {
					self.selectedSpecNames.push(specName);
					self.initSpecState(specName);
				}
				self.allSpecs.forEach(function (s) {
					if (s.parent_spec === specName && self.selectedSpecNames.indexOf(s.spec_name) === -1) {
						self._selectSpec(s.spec_name);
					}
				});
			},
			// Deselect a spec and cascade-deselect its children
			_deselectSpec(specName) {
				var self = this;
				var i = self.selectedSpecNames.indexOf(specName);
				if (i > -1) self.selectedSpecNames.splice(i, 1);
				delete self.specState[specName];
				if (self.isFlexo && self.flexoPrintingSpec && self.flexoPrintingSpec.spec_name === specName) {
					self.flexoPrintMachine = '';
				}
				self.allSpecs.forEach(function (s) {
					if (s.parent_spec === specName) self._deselectSpec(s.spec_name);
				});
			},
			isSelected(n) { return this.selectedSpecNames.indexOf(n) > -1; },

			// Depth of a spec in the parent chain (for indentation)
			specDepth(specName) {
				var self = this, d = 0, cur = specName, guard = 0;
				while (guard++ < 20) {
					var s = self.allSpecs.find(function (x) { return x.spec_name === cur; });
					if (!s || !s.parent_spec) break;
					d++; cur = s.parent_spec;
				}
				return d;
			},
			// Ordered, tree-aware list of specs in a group: top-level first; a spec's
			// children appear right under it ONLY when the spec is selected.
			groupSpecTreeSpecs(specs) {
				var self = this;
				var names = {};
				specs.forEach(function (s) { names[s.spec_name] = true; });
				var byParent = {};
				specs.forEach(function (s) {
					var p = (s.parent_spec && names[s.parent_spec]) ? s.parent_spec : '';
					(byParent[p] = byParent[p] || []).push(s);
				});
				var out = [];
				function walk(parent) {
					(byParent[parent] || []).forEach(function (s) {
						out.push(s);
						if (self.isSelected(s.spec_name) && byParent[s.spec_name]) walk(s.spec_name);
					});
				}
				walk('');
				return out;
			},
			// Auto-select specs flagged Auto Select (top-level → cascades children)
			_autoSelectDefaults() {
				var self = this;
				this.allSpecs.forEach(function (s) {
					if ((parseInt(s.auto_select) || 0) && !s.parent_spec && self.selectedSpecNames.indexOf(s.spec_name) === -1) {
						self._selectSpec(s.spec_name);
					}
				});
			},

			initSpecState(specName) {
				var self = this;
				var spec = this.allSpecs.find(function (s) { return s.spec_name === specName; });
				if (!spec) return;
				var state = {};
				(spec.cost_facts || []).forEach(function (cf) {
					var items = (cf.master && cf.master.items) || [];
					var sel = items.length === 1 ? items[0].item : '';
					var rate = (items.length === 1 && items[0].is_fix_rate) ? (items[0].rate || 0) : 0;
					state[cf.cost_fact] = { selected_item: sel, attr_values: self._defaultAttrValues(cf), rate: rate, req_qty: 0, blocks: [] };
					if (sel && !(items[0] && items[0].is_fix_rate)) self.fetchItemRate(specName, cf.cost_fact, sel);
				});
				// Machine state fields
				if (spec.has_machine) {
					state._machine = '';
					state._cycles = 1;
					state._csc = false;
					state._inks = [];
					state._foils = [];
				}
				this.specState[specName] = state;
			},

			// Helper: check if the currently selected machine for a spec is a printing machine
			isPrintingMachine(specName) {
				var st = this.specState[specName] || {};
				var machineName = st._machine;
				if (!machineName) return false;
				var spec = this.allSpecs.find(function (s) { return s.spec_name === specName; });
				if (!spec) return false;
				var mData = (spec.machines || []).find(function (m) { return m.machine === machineName; });
				return !!(mData && mData.is_printing_machine);
			},

			// Auto-select Finishing specs whose operation matches the inquiry's operations list.
			_autoSelectFromOperations() {
				var self = this;
				var ops = self.autoSelectOperations;
				if (!ops.length) return;
				if (!self.allSpecs.length) {
					self.needsAutoSelect = true;
					return;
				}
				self.allSpecs.forEach(function (spec) {
					if (spec.group !== 'Finishing') return;
					if (!spec.operation || ops.indexOf(spec.operation) === -1) return;
					if (self.selectedSpecNames.indexOf(spec.spec_name) === -1) {
						self.selectedSpecNames.push(spec.spec_name);
						self.initSpecState(spec.spec_name);
					}
				});
			},

			// Pre-fill the finishing multi-select from the inquiry's operations (the operation
			// names ARE Finishing master names). Display-only; no cost impact.
			_autoSelectFinishingsFromOperations() {
				var self = this;
				var ops = self.autoSelectOperations || [];
				if (!ops.length) return;
				if (!self.allFinishings.length) { self.needsFinishingAutoSelect = true; return; }
				ops.forEach(function (op) {
					if (self.allFinishings.indexOf(op) !== -1 && self.selectedFinishings.indexOf(op) === -1) {
						self.selectedFinishings.push(op);
					}
				});
			},

			// Finishing multi-select add / remove.
			addFinishing() {
				var f = this.finishingPick;
				if (f && this.selectedFinishings.indexOf(f) === -1) { this.selectedFinishings.push(f); }
				this.finishingPick = '';
			},
			removeFinishing(name) {
				var i = this.selectedFinishings.indexOf(name);
				if (i !== -1) this.selectedFinishings.splice(i, 1);
			},

			// ── Editable requirement values (wastage only) ──
			// Shows the manual override if set, else the auto-computed value.
			reqDisplay(key) {
				if (this.sheetOverrides[key] !== undefined && this.sheetOverrides[key] !== '') return this.sheetOverrides[key];
				return (this.calc.sheet && this.calc.sheet[key] != null) ? this.calc.sheet[key] : '';
			},
			isReqManual(key) { return this.sheetOverrides[key] !== undefined; },
			setReq(key, val) {
				if (val === '' || val === null || isNaN(parseFloat(val))) { delete this.sheetOverrides[key]; }
				else { this.sheetOverrides[key] = parseFloat(val); }
			},
			clearReq(key) { delete this.sheetOverrides[key]; this.scheduleCalc(); },

			getSpecState(sn, cf) { return (this.specState[sn] || {})[cf] || {}; },
			getMachineState(cf) { return this.machineSpecState[cf] || {}; },

			onItemSelect(specName, costFact, itemName, masterItems) {
				var st = (this.specState[specName] || {})[costFact];
				if (!st) return;
				st.selected_item = itemName;
				var m = (masterItems || []).find(function (i) { return i.item === itemName; });
				if (m && m.is_fix_rate && m.rate) { st.rate = m.rate; this.scheduleCalc(); }
				else if (itemName) this.fetchItemRate(specName, costFact, itemName);
			},

			onMachineItemSelect(costFact, itemName, masterItems) {
				var st = this.machineSpecState[costFact];
				if (!st) return;
				st.selected_item = itemName;
				var m = (masterItems || []).find(function (i) { return i.item === itemName; });
				if (m && m.is_fix_rate && m.rate) { st.rate = m.rate; this.scheduleCalc(); }
			},

			fetchItemRate(specName, costFact, itemCode) {
				if (!itemCode) return;
				var self = this;
				var filters = { item_code: itemCode, selling: 1 };
				if (self.form.price_list) filters.price_list = self.form.price_list;
				frappe.call({
					method: 'frappe.client.get_value',
					args: { doctype: 'Item Price', filters: filters, fieldname: 'price_list_rate' },
					callback: function (r) {
						var rate = r.message && r.message.price_list_rate;
						var st = (self.specState[specName] || {})[costFact];
						if (st) { st.rate = parseFloat(rate || 0); self.scheduleCalc(); }
					},
				});
			},

			onAttrChange(specName, costFact, attrName, value, attrType) {
				var st = (this.specState[specName] || {})[costFact];
				if (!st) return;
				if (!st.attr_values) st.attr_values = {};
				var isNumeric = attrType === 'Number' || attrType === 'Float' || attrType === 'Percentage';
				st.attr_values[attrName] = isNumeric ? (parseFloat(value) || 0) : value;
				this.scheduleCalc();
			},

			// ── Multi-block cost facts (repeatable Length/Width/Qty rows) ──
			_ensureCfState(sn, cf) {
				if (!this.specState[sn]) this.specState[sn] = {};
				if (!this.specState[sn][cf]) this.specState[sn][cf] = { selected_item: '', attr_values: {}, rate: 0, req_qty: 0, blocks: [] };
				if (!Array.isArray(this.specState[sn][cf].blocks)) this.specState[sn][cf].blocks = [];
				return this.specState[sn][cf];
			},
			getBlocks(sn, cf) {
				var st = (this.specState[sn] || {})[cf];
				return (st && Array.isArray(st.blocks)) ? st.blocks : [];
			},
			addBlock(sn, cf) {
				this._ensureCfState(sn, cf).blocks.push({});
				this.scheduleCalc();
			},
			removeBlock(sn, cf, idx) {
				this._ensureCfState(sn, cf).blocks.splice(idx, 1);
				this.scheduleCalc();
			},
			setBlockAttr(sn, cf, idx, attrName, value, attrType) {
				var st = this._ensureCfState(sn, cf);
				if (!st.blocks[idx]) st.blocks[idx] = {};
				var isNumeric = attrType === 'Number' || attrType === 'Float' || attrType === 'Percentage';
				st.blocks[idx][attrName] = isNumeric ? (parseFloat(value) || 0) : value;
				this.scheduleCalc();
			},
			_blockDimKeys(cf) {
				var attrs = (cf.master && cf.master.attributes) || [];
				var lKey = null, wKey = null;
				attrs.forEach(function (a) {
					var h = (a.attribute_name + ' ' + (a.lable || '')).toLowerCase();
					if (/length/.test(h) && !lKey) lKey = a.attribute_name;
					if (/width/.test(h) && !wKey) wKey = a.attribute_name;
				});
				return { lKey: lKey, wKey: wKey };
			},
			blockHasArea(cf) { var k = this._blockDimKeys(cf); return !!(k.lKey && k.wKey); },
			blockArea(cf, blk) {
				var k = this._blockDimKeys(cf);
				if (!(k.lKey && k.wKey)) return 0;
				return (parseFloat(blk[k.lKey]) || 0) * (parseFloat(blk[k.wKey]) || 0);
			},
			blockUnitRate(cf) {
				var items = (cf.master && cf.master.items) || [];
				if (items.length === 1 && items[0].is_fix_rate) return items[0].rate || 0;
				return 0;
			},

			onMachineAttrChange(costFact, attrName, value, attrType) {
				var st = this.machineSpecState[costFact];
				if (!st) return;
				if (!st.attr_values) st.attr_values = {};
				var isNumeric = attrType === 'Number' || attrType === 'Float' || attrType === 'Percentage';
				st.attr_values[attrName] = isNumeric ? (parseFloat(value) || 0) : value;
				this.scheduleCalc();
			},

			getAttrValue(sn, cf, a) { return ((this.specState[sn] || {})[cf] || {}).attr_values && ((this.specState[sn] || {})[cf] || {}).attr_values[a] || ''; },
			getMachineAttrValue(cf, a) { return (this.machineSpecState[cf] || {}).attr_values && (this.machineSpecState[cf] || {}).attr_values[a] || ''; },

			openInkDialog(spec) {
				var st = this.specState[spec.spec_name] || {};
				this.inkDialog = spec;
				this.inkDialogState = {
					machine: st._machine || '',
					cycles: parseInt(st._cycles || 1),
					csc: !!(st._csc),
					inks: JSON.parse(JSON.stringify(st._inks || [])),
					foils: JSON.parse(JSON.stringify(st._foils || [])),
					manual_process: !!(st._manual_process),
					manual_unit: st._manual_unit || 'Fixed Amount',
					manual_unit_cost: parseFloat(st._manual_unit_cost || 0),
				};
				this.inkNewInk = '';
				this.inkNewPct = 100;
				this.foilNewName = '';
				this.foilNewGroup = 'COLD';
				this.foilNewPct = 100;
			},
			saveInkDialog() {
				if (!this.inkDialog) return;
				var st = this.specState[this.inkDialog.spec_name];
				if (!st) return;
				st._machine = this.inkDialogState.machine;
				st._cycles = this.inkDialogState.cycles;
				st._csc = this.inkDialogState.csc;
				st._inks = JSON.parse(JSON.stringify(this.inkDialogState.inks));
				st._foils = JSON.parse(JSON.stringify(this.inkDialogState.foils));
				st._manual_process = this.inkDialogState.manual_process;
				st._manual_unit = this.inkDialogState.manual_unit;
				st._manual_unit_cost = this.inkDialogState.manual_unit_cost;
				// Sync Flexo top-level machine card if this is the printing spec
				if (this.isFlexo && this.flexoPrintingSpec && this.flexoPrintingSpec.spec_name === this.inkDialog.spec_name) {
					this.flexoPrintMachine = this.inkDialogState.machine || '';
				}
				this.inkDialog = null;
				this.scheduleCalc();
			},
			addDialogInk() {
				var name = this.inkNewInk;
				if (!name) return;
				if (this.isFlexo) {
					// Flexo: consumption entered as grams per m² (default from master).
					var gsm = parseFloat(this.inkNewGsm);
					if (!(gsm >= 0)) {
						var doc = (this.allInks || []).find(function (x) { return x.ink_name === name; });
						gsm = doc && doc.consumption_per_sqm ? doc.consumption_per_sqm * 1000 : 0;
					}
					this.inkDialogState.inks.push({ ink_name: name, grams_per_sqm: gsm });
					this.inkNewGsm = '';
				} else {
					// Offset: consumption as a percentage of the master rate.
					var pct = parseFloat(this.inkNewPct) || 100;
					this.inkDialogState.inks.push({ ink_name: name, percentage: pct });
					this.inkNewPct = 100;
				}
				this.inkNewInk = '';
			},
			// Prefill the Flexo g/m² box from the selected ink's master consumption.
			prefillInkGsm() {
				var name = this.inkNewInk;
				var doc = (this.allInks || []).find(function (x) { return x.ink_name === name; });
				this.inkNewGsm = (doc && doc.consumption_per_sqm)
					? Math.round(doc.consumption_per_sqm * 1000 * 10000) / 10000
					: 0;
			},
			removeDialogInk(idx) {
				this.inkDialogState.inks.splice(idx, 1);
			},
			addDialogFoil() {
				var name = this.foilNewName;
				var grp = this.foilNewGroup || 'COLD';
				var pct = parseFloat(this.foilNewPct) || 100;
				if (!name) return;
				// Get foil_name from the selected foil key (which is foil.name = "HOT-Gold" etc.)
				var foilDoc = this.allFoils.find(function (f) { return f.name === name; });
				this.inkDialogState.foils.push({
					foil_name: foilDoc ? foilDoc.foil_name : name,
					foil_key: name,
					foil_group: foilDoc ? foilDoc.foil_group : grp,
					percentage: pct,
				});
				this.foilNewName = '';
				this.foilNewPct = 100;
			},
			removeDialogFoil(idx) {
				this.inkDialogState.foils.splice(idx, 1);
			},
			toggleGroup(name) {
				this.collapsedGroups[name] = !this.collapsedGroups[name];
			},
			toggleSpecCollapse(name) {
				this.collapsedSpecs[name] = !this.collapsedSpecs[name];
			},
			ensureManualBreakdown(done) {
				var self = this;
				self.boardCountMode = 'Breakdown';
				if (!self.savedDocName) { done(); return; }
				frappe.call({
					method: API.getCalcCostItems, args: { calculation_breakdown: self.savedDocName }, callback: function (r) {
						var rows = r.message || [];
						if (rows.length <= 1) { done(); return; }
						var options = rows.map(function (x) { return x.cost_item; }).join('\n');
						frappe.prompt([{ fieldtype: 'Select', fieldname: 'cost_item', label: 'Cost Item for this manual breakdown', options: options, reqd: 1 }], function (v) {
							frappe.call({
								method: API.isolateCalculation, args: { calculation_breakdown: self.savedDocName, cost_item: v.cost_item }, freeze: true, callback: function (x) {
									self.savedDocName = x.message.calculation_breakdown; done();
								}
							});
						}, 'Manual Board Breakdown');
					}
				});
			},
			addBreakdown() {
				var self = this, q = parseFloat(this.newBreakdownQty);
				if (!Number.isFinite(q) || q <= 0) return;
				function canAdd() {
					var required = parseFloat(self.form.item_qty) || 0;
					var total = self.additionalBreakdowns.reduce(function (sum, qty) { return sum + (parseFloat(qty) || 0); }, 0);
					if (!Number.isFinite(required) || total + q > required + 0.0001) {
						frappe.msgprint({ title: 'Split quantity exceeds Order Quantity',
							message: 'The total split quantity cannot exceed the Order Quantity. Remaining quantity: ' + Math.max(0, required - total) + '.',
							indicator: 'red' });
						return false;
					}
					return true;
				}
				if (!canAdd()) return;
				this.ensureManualBreakdown(function () {
					// Recheck after asynchronous item selection in case another split was added.
					if (!canAdd()) return;
					self.additionalBreakdowns.push(q);
					self.scheduleCalc();
				});
			},
			removeBreakdown(idx) {
				this.additionalBreakdowns.splice(idx, 1);
				this.scheduleCalc();
			},
			// Build the initial attribute values for a cost fact from its attribute defaults
			_defaultAttrValues(cf) {
				var out = {};
				var attrs = (cf.master && cf.master.attributes) || [];
				attrs.forEach(function (a) {
					if (a.default_value === null || a.default_value === undefined || a.default_value === '') return;
					var t = a.type;
					out[a.attribute_name] = (t === 'Number' || t === 'Float' || t === 'Percentage')
						? (parseFloat(a.default_value) || 0)
						: a.default_value;
				});
				return out;
			},
			// ── Manual-select cost facts inside a spec ──
			isCostFactIncluded(specName, cf) {
				if (!cf.manual_select) return true;   // auto cost fact
				var st = this.specState[specName] || {};
				var cfst = st[cf.cost_fact] || {};
				return !!cfst._included;
			},
			toggleCostFact(specName, cfName) {
				if (!this.specState[specName]) this.specState[specName] = {};
				if (!this.specState[specName][cfName]) this.specState[specName][cfName] = {};
				var cfst = this.specState[specName][cfName];
				cfst._included = !cfst._included;
				// Vue 2/3 reactivity for freshly-added nested keys
				this.specState[specName][cfName] = Object.assign({}, cfst);
				this.scheduleCalc();
			},

			// ── Machine-skip rules on a spec ──
			anyPrintingActive() {
				var self = this;
				if (this.flexoPrintMachine) return true;
				return this.selectedSpecs.some(function (s) { return self.isPrintingMachine(s.spec_name); });
			},
			specHasSkipRule(spec) {
				return !!(spec.has_machine && (spec.skip_machine_if_spec || spec.skip_machine_if_printing || spec.skip_machine_if_machine));
			},
			// Auto-skip decision from the spec's configured rules + current selections
			specAutoSkip(specName) {
				var spec = this.allSpecs.find(function (s) { return s.spec_name === specName; });
				if (!spec || !spec.has_machine) return false;
				// (a) legacy: skip if a named spec is also selected
				if (spec.skip_machine_if_spec && this.selectedSpecNames.indexOf(spec.skip_machine_if_spec) > -1) return true;
				// (b) skip if any printing machine is active
				if (spec.skip_machine_if_printing && this.anyPrintingActive()) return true;
				// (c) a linked machine is configured → default to skipped (the machine
				// cost is assumed covered by the linked machine). Overridable — untick
				// to charge this spec's machine anyway.
				if (spec.skip_machine_if_machine) return true;
				return false;
			},
			// Effective skip = user override if set, else the auto decision
			effectiveSkip(specName) {
				var st = this.specState[specName] || {};
				if (st._skipOverride === true || st._skipOverride === false) return st._skipOverride;
				return this.specAutoSkip(specName);
			},
			toggleSkipMachine(specName) {
				if (!this.specState[specName]) this.specState[specName] = {};
				this.specState[specName]._skipOverride = !this.effectiveSkip(specName);
				this.specState[specName] = Object.assign({}, this.specState[specName]);
				this.scheduleCalc();
			},
			// Wording for the skip-machine checkbox. When the machine has ink assigned,
			// skipping removes only the machine (hourly) cost — the ink is still charged.
			skipMachineLabel(specName) {
				var st = this.specState[specName] || {};
				var hasInk = (st._inks || []).length > 0;
				if (this.effectiveSkip(specName)) {
					return hasInk
						? 'Machine cost skipped — ink still charged'
						: 'Machine cost skipped (inline / covered elsewhere)';
				}
				return hasInk
					? 'Charging machine + ink cost — tick to skip machine cost only'
					: 'Charging machine cost — tick to skip';
			},
			// Plate count manual override
			onPlateCountInput(val) {
				this.form.plate_count_manual = 1;
				this.form.plate_count = parseInt(val) || 0;
				this.scheduleCalc();
			},
			resetPlateCount() {
				this.form.plate_count_manual = 0;
				this.form.plate_count = 0;
				this.scheduleCalc();
			},
			addManualCost() {
				this.manualCosts.push({ name: '', qty: 1, rate: 0, cost_group: 'Production' });
			},
			removeManualCost(idx) {
				this.manualCosts.splice(idx, 1);
				this.scheduleCalc();
			},
			manualCostAmount(m) {
				return (parseFloat(m.qty) || 0) * (parseFloat(m.rate) || 0);
			},
			fetchInquiryBreakdowns(ref) {
				var self = this;
				if (!ref || !self.isOffset) return;
				frappe.call({
					method: API.getInquiryBreakdowns,
					args: { ref: ref },
					callback: function (r) {
						if (r.message && r.message.length > 0) {
							self.form.item_qty = parseFloat(r.message[0].qty) || self.form.item_qty;
							var allQtys = r.message.map(function (b) { return parseFloat(b.qty) || 0; }).filter(function (q) { return q > 0; });
							self.additionalBreakdowns = allQtys;
							if (allQtys.length > 0) self.form.item_qty = allQtys.reduce(function (s, q) { return s + q; }, 0);
							self.scheduleCalc();
						}
					},
				});
			},

			// ── Calculate ──
			scheduleCalc: debounce(function () { this.calculate(); }, 500),

			calculate() {
				var self = this;
				if (!self.form.item_qty || self.rateBlocked) return;
				var request = self._calcRequest = (self._calcRequest || 0) + 1;
				var material = self.form.base_material, rate = self.form.material_rate;
				self.calcLoading = true; self.calcError = '';
				frappe.call({
					method: API.calculate,
					args: { payload: JSON.stringify(self.calcPayload) },
					callback: function (r) {
						if (request !== self._calcRequest) return;
						self.calcLoading = false;
						if (material !== self.form.base_material || rate !== self.form.material_rate || self.rateBlocked) return;
						if (r.message) {
							self.ratePendingCalc = false;
							self.calc = {
								sheet: r.message.sheet || {},
								cost_rows: r.message.cost_rows || [],
								group_totals: r.message.group_totals || {},
								pricing: r.message.pricing || {},
							};
							// Back-fill rates into specState
							(r.message.cost_rows || []).forEach(function (row) {
								if (row.is_auto || row.is_block) return;  // block rows own their per-row values
								var st = (self.specState[row.spec_name] || {})[row.cost_fact];
								if (st) { if (row.rate) st.rate = row.rate; if (row.req_qty) st.req_qty = row.req_qty; }
							});
						}
					},
					error: function () {
						if (request !== self._calcRequest) return;
						self.calcLoading = false; self.calcError = 'Calculation failed.';
					},
				});
			},

			// ── Save ──
			saveCosting() {
				var self = this;
				if (self.rateBlocked || self.ratePendingCalc) return;
				if (self.boardCountMode === 'Breakdown') {
					var total = self.additionalBreakdowns.reduce(function (a, q) { return a + (parseFloat(q) || 0); }, 0);
					if (!self.additionalBreakdowns.length || Math.abs(total - (parseFloat(self.form.item_qty) || 0)) > 0.0001) { frappe.msgprint({ title: 'Breakdown total required', message: 'Breakdown quantities must total the Order Quantity.', indicator: 'orange' }); return; }
				}
				if (!self.form.customer_name && !self.form.ref) {
					frappe.msgprint({ title: 'Required', message: 'Enter Customer Name or Ref.', indicator: 'orange' });
					return;
				}
				self.saveLoading = true;
				self._switcherRequest = (self._switcherRequest || 0) + 1;
				frappe.call({
					method: API.save,
					args: {
						payload: JSON.stringify({
							// merge manual cost lines into the saved form so they persist + restore
							form: Object.assign({}, self.calcPayload.form),
							selected_specs: self.calcPayload.selected_specs,
							machine_spec: self.calcPayload.machine_spec,
							finishing: self.selectedFinishings.slice(),
							sheet_overrides: Object.assign({}, self.sheetOverrides),
							calc_result: self.calc,
							doc_name: self.savedDocName || '',
						})
					},
					callback: function (r) {
						if (r.message && r.message.doc_name) {
							self.savedDocName = r.message.doc_name;
							// Persisted to DB now — drop the local draft so it can't shadow the saved copy
							self.clearDraft();
							frappe.show_alert({ message: 'Saved: ' + self.savedDocName, indicator: 'green' });
							// Notify parent Cost Item to sync unit_cost from this CB
							self.notifyCostItemRefresh(self.savedDocName);
						} else { self.saveLoading = false; }
					},
					error: function () {
						self.saveLoading = false;
						// The master rate may have increased while the calculator was open.
						if (self.form.base_material && !self.isCustomMaterial) self.refreshMaterialRate();
					},
				});
			},

			openDoc() { if (this.savedDocName) frappe.set_route('Form', 'Calculation Breakdown', this.savedDocName); },

			printPage() {
				if (!this.savedDocName) {
					frappe.msgprint({ title: 'Save First', message: 'Save the calculation before printing.', indicator: 'orange' });
					return;
				}
				var url = '/api/method/frappe.utils.print_format.download_pdf?doctype=Calculation+Breakdown&name='
					+ encodeURIComponent(this.savedDocName)
					+ '&format=Product+Costing+Summary-new&no_letterhead=1';
				window.open(frappe.urllib.get_full_url(url));
			},

			downloadCsv() {
				if (!this.savedDocName) {
					frappe.msgprint({ title: 'Save First', message: 'Save the calculation before downloading.', indicator: 'orange' });
					return;
				}
				var url = '/api/method/nxtgen_savinda_pricing_calculator.api.offset_calculator.download_cost_breakdown_xlsx'
					+ '?calculation_breakdown=' + encodeURIComponent(this.savedDocName);
				window.open(frappe.urllib.get_full_url(url));
			},

			// Back to Cost Sheet
			goBack() {
				if (this.costSheetRef) {
					frappe.set_route('Form', 'Cost Sheet', this.costSheetRef);
				} else {
					window.history.back();
				}
			},

			// ── Calculation switcher: qty breaks + finishing variants of the current item ──
			loadSwitcher() {
				var self = this;
				if (!self.savedDocName || self.saveLoading) { return; }
				var request = self._switcherRequest = (self._switcherRequest || 0) + 1;
				self.switcherLoading = true;
				frappe.call({
					method: API.getSwitcher,
					args: { cost_sheet: self.costSheetRef || '', calculation_breakdown: self.savedDocName },
					callback: function (r) {
						if (request !== self._switcherRequest) return;
						self.switcherLoading = false;
						var m = r.message || {};
						self.switcher = {
							qty_breaks: m.qty_breaks || [],
							finishing_variants: m.finishing_variants || [],
							item_name: m.item_name || '',
							cost_item: m.cost_item || '',
						};
					},
					error: function () { if (request === self._switcherRequest) self.switcherLoading = false; },
				});
			},
			hasSwitcher() {
				var s = this.switcher || {};
				return (s.qty_breaks && s.qty_breaks.length) || (s.finishing_variants && s.finishing_variants.length);
			},
			switcherGo(cb) {
				if (!cb || cb === this.savedDocName) { return; }
				var url = '/app/offset-calculator?ref=' + encodeURIComponent(cb)
					+ (this.costSheetRef ? '&cost_sheet=' + encodeURIComponent(this.costSheetRef) : '')
					+ (this.viewOnly ? '&view_only=1' : '')
					+ '&pricing_type=' + encodeURIComponent(this.form.pricing_type || 'Offset');
				var nav = function () { window.location.href = url; };
				// Warn if there is unsaved work (draft dirty vs last save).
				if (this.isDirty && this.isDirty()) {
					frappe.confirm('You have unsaved changes. Leave and switch calculation?', nav);
				} else {
					nav();
				}
			},
			switcherDelete(row) {
				var self = this;
				if (!row || !row.cost_item) { return; }
				if (row.is_current) {
					frappe.msgprint('You cannot delete the calculation you are currently viewing. Open another one first.');
					return;
				}
				frappe.confirm(
					'Delete <b>' + frappe.utils.escape_html(row.name || row.cost_item) + '</b> and its cost breakdown? This cannot be undone.',
					function () {
						frappe.call({
							method: API.deleteVariant,
							args: { cost_item: row.cost_item, cost_sheet: self.costSheetRef || '' },
							freeze: true, freeze_message: 'Deleting…',
							callback: function (r) {
								var m = r.message || {};
								if (m.error) { frappe.msgprint({ message: m.error, indicator: 'red' }); return; }
								frappe.show_alert({ message: 'Deleted.', indicator: 'orange' });
								self.loadSwitcher();
							},
						});
					}
				);
			},
			switcherAdd() {
				var self = this;
				if (!self.switcher.cost_item) { frappe.msgprint('Save this calculation first.'); return; }
				var d = new frappe.ui.Dialog({
					title: 'Add / Duplicate Calculation',
					fields: [
						{
							fieldtype: 'Select', fieldname: 'kind', label: 'Create', reqd: 1,
							options: 'New Qty Break\nNew Finishing Variant\nNew Component Item', default: 'New Qty Break'
						},
						{
							fieldtype: 'Float', fieldname: 'new_qty', label: 'Order Qty', reqd: 1,
							default: (self.switcher.qty_breaks.find(function (r) { return r.is_current; }) || {}).order_qty || self.form.item_qty || 0,
							description: 'The new calculation is recomputed for this quantity.'
						},
						{
							fieldtype: 'Data', fieldname: 'new_name', label: 'New Item / Component Name',
							depends_on: "eval:doc.kind!='New Qty Break'",
							description: 'For example: Inner Carton, Lid or Bottom Tray. Creates a separate Cost Item with its own calculation and FG.'
						},
						{
							fieldtype: 'Currency', fieldname: 'new_selling_unit_price', label: 'Unit Selling Price (LKR)',
							default: (self.switcher.qty_breaks.find(function (r) { return r.is_current; }) || {}).final_price || '',
							description: 'Optional. Leave the copied calculation price, or enter the agreed selling price.'
						},
					],
					primary_action_label: 'Create & Open',
					primary_action: function (v) {
						var isQty = v.kind === 'New Qty Break';
						if (!(parseFloat(v.new_qty) > 0)) { frappe.msgprint('Enter a quantity.'); return; }
						if (!isQty && !(v.new_name || '').trim()) { frappe.msgprint('Enter a name for the new item or component.'); return; }
						d.disable_primary_action();
						frappe.call({
							method: API.createVariant,
							args: {
								source_cost_item: self.switcher.cost_item,
								cost_sheet: self.costSheetRef || '',
								kind: isQty ? 'qty' : (v.kind === 'New Component Item' ? 'component' : 'finishing'),
								new_qty: v.new_qty,
								new_name: isQty ? null : (v.new_name || null),
								new_selling_unit_price: v.new_selling_unit_price,
							},
							freeze: true, freeze_message: 'Creating…',
							callback: function (r) {
								var m = r.message || {};
								if (m.error || !m.new_cb) {
									frappe.msgprint({ message: m.error || 'Could not create — no breakdown returned.', indicator: 'red' });
									return;
								}
								d.hide();
								self.switcherGo(m.new_cb);
							},
							always: function () {d.enable_primary_action();},
						});
					},
				});
				d.show();
			},

			// After saving CB, call our whitelisted API to sync unit_cost on linked Cost Items
			notifyCostItemRefresh(cbName) {
				var self = this;
				if (!cbName) return;
				frappe.call({
					method: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.sync_cost_item_unit_cost',
					args: { calculation_breakdown: cbName },
					callback: function (r) {
						self.saveLoading = false;
						self.loadSwitcher();
						if (r.message && r.message.updated) {
							frappe.show_alert({
								message: 'Unit cost synced for ' + r.message.updated + ' item(s)',
								indicator: 'green',
							});
						}
					},
					error: function () {
						self.saveLoading = false;
						frappe.msgprint(__("Calculation saved, but Cost Sheet prices could not be synced. Please retry saving."));
					},
				});
			},

			loadMaterialGuidance(name) {
				const token = this._materialGuidanceToken = (this._materialGuidanceToken || 0) + 1;
				this.inquiryGuidance = {tiep: '', materials: [], inquiry: ''};
				if (!this.costSheetRef && !name) return;
				frappe.call({method: 'nxtgen_savinda_pricing_calculator.api.offset_calculator.get_inquiry_material_guidance',
					args: {cost_sheet: this.costSheetRef || '', calculation_breakdown: name || ''},
					callback: r => { if (token === this._materialGuidanceToken) this.inquiryGuidance = r.message || {tiep: '', materials: []}; }});
			},

			// ── Load existing ──
			loadExisting(name) {
				var self = this;
				self.loadMaterialGuidance(name);
				frappe.call({
					method: API.load,
					args: { name: name },
					callback: function (r) {
						if (!r.message) return;
						var d = r.message;
						self.savedDocName = d.doc_name || '';
						self.loadSwitcher();
						// Opt-in combined inquiry imports have component-specific operations,
						// including an explicit empty list. Never substitute another part's list.
						if (d.form && Array.isArray(d.form.inquiry_component_operations)) {
							self.autoSelectOperations = d.form.inquiry_component_operations.slice();
						}
						if (d.form) {
							Object.assign(self.form, d.form);
							// Older states without a percentage use the pricing-type default.
							// Explicitly saved values (including zero) remain unchanged.
							if (!Object.prototype.hasOwnProperty.call(d.form, 'extra_prod_cost_pct')) {
								self.form.extra_prod_cost_pct = self.form.pricing_type === 'Flexo' ? 0 : 10;
							}
							// Restore manual ad-hoc cost lines
							self.manualCosts = Array.isArray(d.form.manual_costs)
								? d.form.manual_costs.map(function (m) {
									return {
										name: m.name || '',
										qty: parseFloat(m.qty) || 0,
										rate: parseFloat(m.rate) || 0,
										cost_group: m.cost_group || 'Production',
									};
								})
								: [];
							// Recheck today's minimum without replacing the saved costing rate.
							self.form.price_list = d.form.price_list || '';
							self.matSearch = d.form.base_material || '';
							if (d.form.base_material && !self.isCustomMaterial) {
								frappe.call({
									method: 'frappe.client.get_value',
									args: { doctype: 'Item', filters: { name: d.form.base_material }, fieldname: 'item_name' },
									callback: function (r2) {
										if (self.form.base_material === d.form.base_material) {
											self.matSearch = (r2.message && r2.message.item_name) || d.form.base_material;
										}
									},
								});
							}
							self.ratePendingCalc = false;
							self.refreshMaterialRate();
							if (self.isCustomMaterial && d.form.custom_material_name && d.form.material_rate) self.scheduleCalc();
						}
						// Restore machine
						self.selectedMachine = null;
						self.machineSpecState = {};
						if (d.machine_spec && d.machine_spec.spec_name) {
							var mSpec = d.machine_spec.spec_name;
							var m = self.allMachines.find(function (x) { return x.spec_name === mSpec; });
							if (m) {
								self.selectedMachine = m;
								(d.machine_spec.cost_facts || []).forEach(function (cf) {
									self.machineSpecState[cf.cost_fact] = {
										selected_item: cf.selected_item || '',
										attr_values: cf.attribute_values || {},
										rate: parseFloat(cf.rate || 0),
										req_qty: parseFloat(cf.req_qty || 0),
									};
								});
							} else {
								// allMachines not yet populated — wait and retry once
								setTimeout(function () {
									var m2 = self.allMachines.find(function (x) { return x.spec_name === mSpec; });
									if (m2) {
										self.selectedMachine = m2;
										(d.machine_spec.cost_facts || []).forEach(function (cf) {
											self.machineSpecState[cf.cost_fact] = {
												selected_item: cf.selected_item || '',
												attr_values: cf.attribute_values || {},
												rate: parseFloat(cf.rate || 0),
												req_qty: parseFloat(cf.req_qty || 0),
											};
										});
									}
								}, 1000);
							}
						}
						// Restore specs (including machine assignment state)
						self.selectedSpecNames = [];
						self.specState = {};
						(d.selected_specs || []).forEach(function (spec) {
							self.selectedSpecNames.push(spec.spec_name);
							var state = {};
							(spec.cost_facts || []).forEach(function (cf) {
								state[cf.cost_fact] = {
									selected_item: cf.selected_item || '',
									attr_values: cf.attribute_values || {},
									rate: parseFloat(cf.rate || 0),
									req_qty: parseFloat(cf.req_qty || 0),
									blocks: Array.isArray(cf.blocks) ? cf.blocks : [],
									// Only included cost facts are saved, so restore them as ticked
									// (matters for manual-select cost facts).
									_included: true,
								};
							});
							// Restore machine assignment if this spec has_machine
							if (spec.has_machine && spec.machine_assignment) {
								state._machine = spec.machine_assignment.machine || '';
								state._cycles = parseInt(spec.machine_assignment.cycles || 1);
								state._csc = !!(spec.machine_assignment.customer_sample_colors);
								state._inks = spec.machine_assignment.inks || [];
								state._foils = spec.machine_assignment.foils || [];
								state._manual_process = !!spec.machine_assignment.manual_process;
								state._manual_unit = spec.machine_assignment.manual_unit || 'Fixed Amount';
								state._manual_unit_cost = parseFloat(spec.machine_assignment.manual_unit_cost || 0);
								// Restore the skip-machine choice if it was saved
								if (typeof spec.machine_assignment.skip_machine === 'boolean') {
									state._skipOverride = spec.machine_assignment.skip_machine;
								}
							} else if (spec.has_machine) {
								state._machine = '';
								state._cycles = 1;
								state._inks = [];
								state._foils = [];
								state._csc = false;
							}
							self.specState[spec.spec_name] = state;
						});
						// For Flexo: sync top-level print machine from the printing spec's saved assignment
						if (self.isFlexo || (d.form && d.form.pricing_type === 'Flexo')) {
							var printSpec = self.allSpecs.find(function (s) {
								return s.has_machine && (s.machines || []).some(function (m) { return m.is_printing_machine; });
							});
							if (printSpec && self.specState[printSpec.spec_name]) {
								self.flexoPrintMachine = self.specState[printSpec.spec_name]._machine || '';
							}
						}
						// Restore ALL breakdown splits (not just the "additional" ones)
						self.additionalBreakdowns = (d.form && d.form.breakdown_qtys && d.form.breakdown_qtys.length > 0)
							? d.form.breakdown_qtys.map(function (q) { return parseFloat(q) || 0; }).filter(function (q) { return q > 0; })
							: [];
						self.boardCountMode = (d.form && d.form.board_count_mode) || (self.additionalBreakdowns.length ? 'Breakdown' : 'Required');
						// Restore the finishing multi-select (display-only labels for the quotation).
						self.selectedFinishings = (d.finishing || []).slice();
						// Restore manual requirement overrides (wastage).
						self.sheetOverrides = d.sheet_overrides ? Object.assign({}, d.sheet_overrides) : {};
						// Auto-select finishing specs from inquiry (only for new CBs with no saved specs)
						if (!(d.selected_specs && d.selected_specs.length) && self.autoSelectOperations.length) {
							self._autoSelectFromOperations();
						}
						// Pre-fill the finishing multi-select from the inquiry only when nothing is saved yet.
						if (!self.selectedFinishings.length && self.autoSelectOperations.length) {
							self._autoSelectFinishingsFromOperations();
						}

						// Restore stored calculation — show as-is, no recalculation
						if (d.calc_result && d.calc_result.cost_rows && d.calc_result.cost_rows.length) {
							self.calc = {
								sheet: d.calc_result.sheet || {},
								cost_rows: d.calc_result.cost_rows || [],
								group_totals: d.calc_result.group_totals || {},
								pricing: d.calc_result.pricing || {},
							};
						}
					},
				});
			},

			// ── Material link-field ──
			onMatInput() {
				var self = this; self.matHighlight = 0;
				if (self.form.base_material && self.matSearch !== self.form.base_material) {
					self.form.base_material = ''; self.form.material_rate = 0;
					self.refreshMaterialRate(true);
				}
				clearTimeout(self.matTimer);
				if (!self.matSearch.trim()) { self.matResults = []; self.matOpen = false; return; }
				self.matTimer = setTimeout(function () { self.fetchMaterials(self.matSearch); }, 300);
			},
			onMatFocus() { if (this.matResults.length) { this.matOpen = true; return; } this.fetchMaterials(this.matSearch || ''); },
			onMatBlur() { var self = this; setTimeout(function () { self.matOpen = false; }, 200); },
			onMatDown() { if (!this.matOpen) { this.matOpen = true; return; } this.matHighlight = Math.min(this.matHighlight + 1, this.matResults.length - 1); },
			onMatUp() { this.matHighlight = Math.max(this.matHighlight - 1, 0); },
			onMatEnter() { if (this.matOpen && this.matResults[this.matHighlight]) this.pickMaterial(this.matResults[this.matHighlight]); },
			closeMatDrop() { this.matOpen = false; },

			fetchMaterials(q) {
				var self = this; self.matLoading = true;
				frappe.call({
					method: 'frappe.client.get_list',
					args: { doctype: 'Item', filters: [['disabled', '=', 0], ['is_stock_item', '=', 1], ['item_name', 'like', '%' + q + '%']], fields: ['name', 'item_name', 'valuation_rate'], limit: 20 },
					callback: function (r) { self.matLoading = false; self.matResults = r.message || []; self.matOpen = true; self.matHighlight = 0; },
				});
			},

			pickMaterial(item) {
				var self = this;
				self.matOpen = false;
				self.form.base_material = item.name;
				self.matSearch = item.item_name || item.name;
				self.form.material_rate = 0;
				self.refreshMaterialRate(true);
			},
			refreshMaterialRate(recalculate) {
				var self = this, item = self.form.base_material;
				var request = self._rateRequest = (self._rateRequest || 0) + 1;
				self.systemRate = null;
				self.rateFailed = self.rateLoading = false;
				if (!item || self.isCustomMaterial) {
					if (recalculate) self.scheduleCalc();
					return;
				}
				self.rateLoading = true;
				function failed() {
					if (request !== self._rateRequest) return;
					self.rateLoading = false;
					self.rateFailed = true;
				}
				frappe.call({
					method: API.itemRate,
					args: { item_code: item, price_list: self.form.price_list || '' },
					callback: function (r) {
						if (request !== self._rateRequest || item !== self.form.base_material) return;
						if (!r.message || !Number.isFinite(r.message.rate)) return failed();
						self.rateLoading = false;
						self.systemRate = Math.max(0, r.message.rate);
						self.rateSource = r.message.source;
						if (self.viewOnly) return;
						if (!self.form.material_rate) {
							self.form.material_rate = self.systemRate;
							recalculate = true;
						}
						if (recalculate) self.materialRateChanged();
					},
					error: failed,
				});
			},
			priceListChanged() {
				// Follow the new list automatically only if the old rate wasn't overridden.
				if (this.systemRate !== null && this.form.material_rate === this.systemRate) this.form.material_rate = 0;
				this.refreshMaterialRate(true);
			},
			materialRateChanged() {
				this.ratePendingCalc = true;
				this.scheduleCalc();
			},
			clearMaterial() {
				this.form.base_material = ''; this.form.custom_material_name = ''; this.form.material_rate = 0;
				this.matSearch = ''; this.matResults = []; this.matOpen = false;
				this.refreshMaterialRate(true);
			},

			// ─────────────────────────────────────────────────────────────
			// Draft autosave — keeps work-in-progress in the browser so an
			// accidental reload (before the user clicks Save) doesn't lose data.
			// Cleared automatically once the calculation is saved to the DB.
			// ─────────────────────────────────────────────────────────────
			_draftKey() {
				// Keyed on the URL query (ref / cost_sheet / operations / bqtys) so a
				// reload of the SAME calculation restores its own draft, and different
				// calculations don't overwrite each other.
				var q = (window.location.search || '').replace(/^\?/, '') || 'new';
				return 'oc_draft::' + q;
			},
			saveDraft() {
				try {
					var snap = {
						_v: 1,
						_ts: new Date().getTime(),
						savedDocName: this.savedDocName || '',
						form: JSON.parse(JSON.stringify(this.form)),
						selectedSpecNames: JSON.parse(JSON.stringify(this.selectedSpecNames)),
						selectedFinishings: JSON.parse(JSON.stringify(this.selectedFinishings)),
						sheetOverrides: JSON.parse(JSON.stringify(this.sheetOverrides)),
						specState: JSON.parse(JSON.stringify(this.specState)),
						machineSpecState: JSON.parse(JSON.stringify(this.machineSpecState)),
						selectedMachine: this.selectedMachine ? this.selectedMachine.spec_name : '',
						flexoPrintMachine: this.flexoPrintMachine || '',
						manualCosts: JSON.parse(JSON.stringify(this.manualCosts)),
						additionalBreakdowns: JSON.parse(JSON.stringify(this.additionalBreakdowns)),
						boardCountMode: this.boardCountMode,
						matSearch: this.matSearch || '',
						calc: JSON.parse(JSON.stringify(this.calc || {})),
					};
					window.localStorage.setItem(this._draftKey(), JSON.stringify(snap));
				} catch (e) { /* storage full / unavailable — ignore */ }
			},
			// Debounced writer bound to state changes (see watch:)
			autoSaveDraft: debounce(function () { if (this._draftReady) this.saveDraft(); }, 800),
			_flushDraft() { if (this._draftReady) this.saveDraft(); },
			clearDraft() {
				try { window.localStorage.removeItem(this._draftKey()); } catch (e) { }
			},
			restoreDraft() {
				var raw;
				try { raw = window.localStorage.getItem(this._draftKey()); } catch (e) { return false; }
				if (!raw) return false;
				var d;
				try { d = JSON.parse(raw); } catch (e) { return false; }
				if (!d || !d.form) return false;
				var self = this;

				self.savedDocName = d.savedDocName || self.savedDocName || '';
				Object.assign(self.form, d.form);
				self.selectedSpecNames = Array.isArray(d.selectedSpecNames) ? d.selectedSpecNames.slice() : [];
				self.selectedFinishings = Array.isArray(d.selectedFinishings) ? d.selectedFinishings.slice() : [];
				self.sheetOverrides = (d.sheetOverrides && typeof d.sheetOverrides === 'object') ? Object.assign({}, d.sheetOverrides) : {};
				self.specState = d.specState || {};
				self.machineSpecState = d.machineSpecState || {};
				self.flexoPrintMachine = d.flexoPrintMachine || '';
				self.manualCosts = Array.isArray(d.manualCosts) ? d.manualCosts : [];
				self.additionalBreakdowns = Array.isArray(d.additionalBreakdowns) ? d.additionalBreakdowns : [];
				self.boardCountMode = d.boardCountMode || d.form.board_count_mode || (self.additionalBreakdowns.length ? 'Breakdown' : 'Required');
				self.matSearch = d.matSearch || '';
				if (d.calc && d.calc.cost_rows) self.calc = d.calc;

				// Resolve the selected machine object from its saved name
				if (d.selectedMachine) {
					var m = self.allMachines.find(function (x) { return x.spec_name === d.selectedMachine; });
					self.selectedMachine = m || null;
				}

				frappe.show_alert({
					message: '↩ Restored unsaved changes from your last session — remember to Save.',
					indicator: 'blue',
				}, 7);
				// Recheck the master rate even when restoring from browser storage.
				if (self.form.base_material) self.refreshMaterialRate(true);
				else self.scheduleCalc();
				return true;
			},

			fmtCur, fmtNum, fmtRate, fmtQty,
			translate(label, args) { return __(label, args); },
		},

		watch: {
			// Load the calculation switcher whenever the doc name settles — covers the first
			// DB load, a draft restore, and a fresh save (the panel used to appear only after save).
			savedDocName: function (v) { if (v) this.loadSwitcher(); },
			'form.ref': function (newRef) {
				// Auto-fetch inquiry breakdowns ONLY in standalone calculator mode.
				// When launched from a Cost Sheet, splits are controlled entirely by the
				// bqtys URL param (group membership): no group → no split, group → split by
				// group members. So don't auto-split by the inquiry's breakdown list here.
				if (newRef && !this.costSheetRef && !this.additionalBreakdowns.length) {
					this.fetchInquiryBreakdowns(newRef);
				}
			},
			// Autosave a draft whenever any working state changes (debounced + gated)
			form: { deep: true, handler: function () { this.autoSaveDraft(); } },
			specState: { deep: true, handler: function () { this.autoSaveDraft(); } },
			machineSpecState: { deep: true, handler: function () { this.autoSaveDraft(); } },
			selectedSpecNames: { deep: true, handler: function () { this.autoSaveDraft(); } },
			selectedFinishings: { deep: true, handler: function () { this.autoSaveDraft(); } },
			sheetOverrides: { deep: true, handler: function () { this.autoSaveDraft(); } },
			manualCosts: { deep: true, handler: function () { this.autoSaveDraft(); } },
			boardCountMode: function () { this.autoSaveDraft(); },
			additionalBreakdowns: { deep: true, handler: function () { this.autoSaveDraft(); } },
			calc: { deep: true, handler: function () { this.autoSaveDraft(); } },
			selectedMachine: function () { this.autoSaveDraft(); },
			flexoPrintMachine: function () { this.autoSaveDraft(); },
			matSearch: function () { this.autoSaveDraft(); },
		},

		// ── TEMPLATE ────────────────────────────────────────────────
		template: `
<div class="oc-wrap">

  <!-- ═══════ PRODUCTION ASSIGNMENT DIALOG ═══════ -->
  <div v-if="inkDialog" class="oc-pa-overlay" @click.self="inkDialog = null">
    <div class="oc-pa-dialog">
      <div class="oc-pa-hdr">Production Assignment: <b>{{ inkDialog.spec_name }}</b></div>
      <div class="oc-pa-body">
        <!-- Manual Process toggle -->
        <div class="oc-field" v-if="!isFoilOnlyDialog">
          <label class="oc-chk-lbl" style="font-weight:600">
            <input type="checkbox" v-model="inkDialogState.manual_process" class="oc-chk" />
            <span>Manual Process</span>
          </label>
          <div class="oc-hint">Uses your selected unit and rate instead of the machine cost formula.</div>
        </div>

        <!-- Machine + Cycles (hidden when Manual Process or foil-only spec) -->
        <template v-if="!isFoilOnlyDialog && !inkDialogState.manual_process">
        <div class="oc-field">
          <label class="oc-sublbl">Select Machine</label>
          <select v-model="inkDialogState.machine" class="oc-inp oc-sel">
            <option value="">— Select Machine —</option>
            <option v-for="m in inkDialog.machines" :key="m.machine" :value="m.machine">{{ m.machine }}</option>
          </select>
        </div>
        <div class="oc-field">
          <label class="oc-sublbl">Machine Cycles</label>
          <input type="number" v-model.number="inkDialogState.cycles" min="1" class="oc-inp" placeholder="Number of cycles" />
          <div class="oc-hint">Multiplies make-ready and production time. Does not multiply ink quantity.</div>
        </div>
        </template>

        <!-- Manual cost fields (shown when Manual Process) -->
        <template v-if="!isFoilOnlyDialog && inkDialogState.manual_process">
        <div class="oc-field">
          <label class="oc-sublbl">Manual Calculation Unit</label>
          <select v-model="inkDialogState.manual_unit" class="oc-inp oc-sel">
            <option value="Per Item">Per Item</option>
            <option value="Per Cut Sheet">Per Cut Sheet</option>
            <option value="Per Full Sheet">Per Full Sheet</option>
            <option value="Fixed Amount">Fixed Amount</option>
          </select>
          <div class="oc-hint" v-if="inkDialogState.manual_unit === 'Per Cut Sheet' || inkDialogState.manual_unit === 'Per Full Sheet'">
            Sheet quantities include wastage.
          </div>
        </div>
        <div class="oc-field">
          <label class="oc-sublbl">Unit Cost (Rs.)</label>
          <input type="number" v-model.number="inkDialogState.manual_unit_cost" min="0" class="oc-inp" placeholder="0.00" />
        </div>
        </template>

        <!-- Offset: CSC (printing machines only) + Inks (printing OR allow_ink_assignment) -->
        <template v-if="!isFlexoDialog && (isDialogMachinePrinting || isDialogMachineInkAllowed)">
          <div v-if="isDialogMachinePrinting" class="oc-field">
            <label class="oc-chk-lbl">
              <input type="checkbox" v-model="inkDialogState.csc" class="oc-chk" />
              <span>Customer Sample Colors</span>
            </label>
          </div>
          <div class="oc-field">
            <label class="oc-sublbl">Assigned Inks</label>
            <div v-if="!inkDialogState.inks.length" class="oc-no-inks">No inks assigned yet.</div>
            <div v-for="(ink, i) in inkDialogState.inks" :key="i" class="oc-ink-chip">
              <span class="oc-ink-chip-label">{{ ink.ink_name }} <span class="oc-ink-pct">({{ ink.percentage }}%)</span></span>
              <button @click="removeDialogInk(i)" class="oc-ink-rm" title="Remove">🗑</button>
            </div>
          </div>
          <div class="oc-field">
            <label class="oc-sublbl">Add Ink</label>
            <div class="oc-add-ink">
              <select v-model="inkNewInk" class="oc-inp oc-sel oc-ink-sel">
                <option value="">Select Ink</option>
                <option v-for="ink in dialogInkList" :key="ink.ink_name" :value="ink.ink_name">{{ ink.ink_name }}</option>
              </select>
              <input type="number" v-model.number="inkNewPct" min="1" max="100" class="oc-inp oc-pct-inp" />
              <span class="oc-pct-sym">%</span>
              <button @click="addDialogInk" class="oc-btn oc-btn-blue oc-btn-sm">Add</button>
            </div>
          </div>
        </template>

        <!-- Flexo: Foils (foil-only spec) + Inks (machine/printing spec) -->
        <template v-if="isFlexoDialog">
          <!-- Foils — only on a dedicated foil spec; the printing/machine dialog has no foils -->
          <template v-if="isFoilOnlyDialog">
          <div class="oc-pa-section-hdr">Foils</div>
          <div v-if="!inkDialogState.foils.length" class="oc-no-inks">No foils assigned.</div>
          <div v-for="(foil, i) in inkDialogState.foils" :key="i" class="oc-ink-chip"
               :style="foil.foil_group==='COLD' ? 'background:#e3f2fd' : 'background:#fff3e0'">
            <span class="oc-ink-chip-label">
              <span class="oc-badge-csc">{{ foil.foil_group }}</span>
              {{ foil.foil_name }} <span class="oc-ink-pct">({{ foil.percentage }}%)</span>
            </span>
            <button @click="removeDialogFoil(i)" class="oc-ink-rm">🗑</button>
          </div>
          <div class="oc-add-ink" style="margin-top:6px">
            <select v-model="foilNewName" class="oc-inp oc-sel oc-ink-sel">
              <option value="">Select Foil</option>
              <optgroup label="COLD Foil">
                <option v-for="f in dialogFoilList.filter(function(x){return x.foil_group==='COLD'})" :key="f.name" :value="f.name">{{ f.foil_name }}</option>
              </optgroup>
              <optgroup label="HOT Foil">
                <option v-for="f in dialogFoilList.filter(function(x){return x.foil_group==='HOT'})" :key="f.name" :value="f.name">{{ f.foil_name }}</option>
              </optgroup>
            </select>
            <input type="number" v-model.number="foilNewPct" min="1" max="100" class="oc-inp oc-pct-inp" />
            <span class="oc-pct-sym">%</span>
            <button @click="addDialogFoil" class="oc-btn oc-btn-blue oc-btn-sm">Add</button>
          </div>
          </template>
          <!-- Inks (only on machine/printing spec, not foil-only) -->
          <template v-if="!isFoilOnlyDialog">
          <div class="oc-pa-section-hdr" style="margin-top:12px">Inks</div>
          <div v-if="!inkDialogState.inks.length" class="oc-no-inks">No inks assigned.</div>
          <div v-for="(ink, i) in inkDialogState.inks" :key="i" class="oc-ink-chip">
            <span class="oc-ink-chip-label">{{ ink.ink_name }} <span class="oc-ink-pct">({{ ink.grams_per_sqm }} g/m²)</span></span>
            <button @click="removeDialogInk(i)" class="oc-ink-rm">🗑</button>
          </div>
          <div class="oc-add-ink" style="margin-top:6px">
            <select v-model="inkNewInk" @change="prefillInkGsm" class="oc-inp oc-sel oc-ink-sel">
              <option value="">Select Ink</option>
              <option v-for="ink in dialogInkList" :key="ink.ink_name" :value="ink.ink_name">{{ ink.ink_name }}</option>
            </select>
            <input type="number" v-model.number="inkNewGsm" min="0" step="0.001" class="oc-inp oc-pct-inp" title="Grams per m²" />
            <span class="oc-pct-sym">g/m²</span>
            <button @click="addDialogInk" class="oc-btn oc-btn-blue oc-btn-sm">Add</button>
          </div>
          </template>
        </template>
      </div>
      <div class="oc-pa-ftr">
        <button @click="inkDialog = null" class="oc-btn oc-btn-cancel">Cancel</button>
        <button @click="saveInkDialog" class="oc-btn oc-btn-blue">Assign</button>
      </div>
    </div>
  </div>

  <!-- ═══════ LEFT PANEL ═══════ -->
  <div class="oc-panel" :class="{'oc-view-overlay': viewOnly}">
    <div class="oc-ph oc-ph-split">
      <span class="oc-pt">Order Details</span>
      <div class="oc-type-toggle">
        <button class="oc-type-btn" :class="{active: isOffset}" @click="form.pricing_type='Offset'; onPricingTypeChange()">OFFSET</button>
        <button class="oc-type-btn" :class="{active: isFlexo}"  @click="form.pricing_type='Flexo';  onPricingTypeChange()">FLEXO</button>
      </div>
    </div>
    <div class="oc-pb">

      <div class="oc-2col">
        <div class="oc-field">
          <label class="oc-lbl">Customer Name</label>
          <input v-model="form.customer_name" type="text" class="oc-inp" />
        </div>
        <div class="oc-field">
          <label class="oc-lbl">Ref / Inquiry No</label>
          <input v-model="form.ref" type="text" class="oc-inp" />
        </div>
      </div>
      <div class="oc-2col">
        <div class="oc-field">
          <label class="oc-lbl">Price List</label>
          <input v-model.lazy="form.price_list" type="text" class="oc-inp" placeholder="e.g. Standard Selling" @change="priceListChanged" />
        </div>
        <div class="oc-field">
          <label class="oc-lbl">Carton Size</label>
          <input v-model="form.carton_size" type="text" class="oc-inp" />
        </div>
      </div>

      <!-- ══ MATERIAL (auto-adds paper/reel cost) ══ -->
      <div class="oc-auto-card">
        <div class="oc-auto-card-title">
          <span class="oc-auto-dot" :class="materialReady ? 'on' : ''"></span>
          {{ isFlexo ? 'Reel Material' : 'Base Material' }}
          <span v-if="materialReady" class="oc-auto-ok">✓ auto-included</span>
        </div>
      <div class="oc-hint" style="margin:8px 0;padding:8px;background:#f0f4ff">
        <div v-if="inquiryGuidance.custom_quantity_type === 'Range'"><strong>Requested quantity range:</strong> {{ fmtNum(inquiryGuidance.custom_min_qty) }}–{{ fmtNum(inquiryGuidance.custom_max_qty) }}. Enter an exact Order Quantity within this range.</div>
        <strong>Tax Type (BOI/TIEP):</strong> {{ inquiryGuidance.tiep || 'Not specified' }}
        <div v-if="inquiryGuidance.component"><strong>Component:</strong> {{ inquiryGuidance.component }} — <strong>Inquiry Colors:</strong> {{ inquiryGuidance.colour }}</div>
        <div><strong>VAT Status:</strong> {{ inquiryGuidance.vat_status || 'Not specified' }}</div>
        <div v-if="inquiryGuidance.materials.length"><strong>Inquiry board / paper:</strong> {{ inquiryGuidance.materials.join(' / ') }}</div>
      </div>
        <!-- Material type toggle -->
        <div class="oc-field">
          <label class="oc-lbl">Material Type</label>
          <div class="oc-type-toggle" style="margin-top:2px">
            <button class="oc-type-btn" :class="{active: !isCustomMaterial}"
              @click="form.material_type='Existing'; refreshMaterialRate(true)">Existing Item</button>
            <button class="oc-type-btn" :class="{active: isCustomMaterial}"
              @click="form.material_type='Custom'; refreshMaterialRate(true)">Custom / Non-stock</button>
          </div>
        </div>
        <!-- Existing: Item link-field -->
        <div v-if="!isCustomMaterial" class="oc-field">
          <label class="oc-lbl oc-lbl-blue">{{ isFlexo ? 'Reel Material (Item)' : 'Item' }}</label>
          <div class="mlf">
            <div class="mlf-row">
              <input v-model="matSearch" type="text" class="oc-inp mlf-inp"
                placeholder="Type item name…" autocomplete="off"
                @input="onMatInput" @focus="onMatFocus" @blur="onMatBlur"
                @keydown.down.prevent="onMatDown" @keydown.up.prevent="onMatUp"
                @keydown.enter.prevent="onMatEnter" @keydown.esc="closeMatDrop" />
              <button v-if="form.base_material" class="mlf-x" @click="clearMaterial" title="Clear">✕</button>
              <span v-if="matLoading" class="mlf-spin"></span>
            </div>
            <div v-if="form.base_material && !matOpen" class="mlf-badge">
              <span class="mlf-badge-check">✓</span>
              <span class="mlf-badge-name">{{ matSearch }}</span>
              <span class="mlf-badge-code">{{ form.base_material }}</span>
            </div>
            <div v-if="matOpen" class="mlf-drop">
              <div v-if="matResults.length===0&&!matLoading" class="mlf-empty">No items found</div>
              <div v-for="(item,idx) in matResults" :key="item.name"
                class="mlf-row-item" :class="{active:matHighlight===idx}"
                @mousedown.prevent="pickMaterial(item)">
                <span class="mlf-ri-name">{{ item.item_name || item.name }}</span>
                <div class="mlf-ri-meta">
                  <span class="mlf-ri-code">{{ item.name }}</span>
                  <span v-if="item.valuation_rate" class="mlf-ri-rate">LKR {{ item.valuation_rate.toLocaleString() }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
        <!-- Custom: free-text name -->
        <div v-if="isCustomMaterial" class="oc-field">
          <label class="oc-lbl oc-lbl-blue">{{ isFlexo ? 'Reel Material Name' : 'Board / Paper Name' }}</label>
          <input v-model="form.custom_material_name" type="text" class="oc-inp"
            placeholder="e.g. 300gsm Art Board (unregistered)"
            @input="scheduleCalc" />
          <div class="oc-hint" style="margin-top:3px">This name will appear in the cost breakdown and print format.</div>
        </div>
        <div class="oc-field">
          <label class="oc-lbl">Rate (LKR / {{ isFlexo ? 'm²' : 'full sheet' }})</label>
          <input v-model.number="form.material_rate" type="number" :min="systemRate || 0" step="any"
            class="oc-inp" :disabled="viewOnly || rateLoading || rateFailed" :aria-invalid="rateTooLow"
            aria-describedby="oc-system-rate" @input="materialRateChanged" />
          <div v-if="!isCustomMaterial && form.base_material" id="oc-system-rate" class="oc-hint" aria-live="polite">
            <span v-if="rateLoading">{{ translate('Checking system rate…') }}</span>
            <span v-else-if="rateFailed">
              {{ translate('Could not verify the system rate.') }}
              <button type="button" class="oc-btn" @click="refreshMaterialRate(true)">{{ translate('Retry') }}</button>
            </span>
            <template v-else-if="systemRate !== null">
              <strong>{{ translate('System rate') }} {{ systemRate.toLocaleString('en-LK', {minimumFractionDigits: 2, maximumFractionDigits: 12}) }} LKR</strong>
              ({{ rateSource === 'price_list' ? form.price_list : rateSource === 'valuation_rate' ? translate('Item valuation') : translate('No rate set') }})
              <button v-if="!viewOnly && form.material_rate !== systemRate" type="button" class="oc-btn"
                @click="form.material_rate = systemRate; materialRateChanged()">{{ translate('Use system rate') }}</button>
              <div v-if="rateTooLow" class="oc-error">{{ translate('Enter a rate equal to or above the system rate.') }}</div>
            </template>
          </div>
        </div>
      </div>

      <!-- Flexo printing is selected like Offset: the "Flexo Printing" spec appears at the
           top of the spec list; its machine + inks are set via that spec's ⚙ Assign dialog. -->

      <!-- ══ OFFSET: Sheet Specs ══ -->
      <div v-if="isOffset">
        <div class="oc-divider-label">Sheet Specifications (Inches)</div>
        <div class="oc-2col">
          <div class="oc-field">
            <label class="oc-lbl">Full Sheet L × W</label>
            <div class="oc-2col-inner">
              <input v-model.number="form.full_sheet_l" type="number" min="0" class="oc-inp" placeholder="L" @change="scheduleCalc" />
              <input v-model.number="form.full_sheet_w" type="number" min="0" class="oc-inp" placeholder="W" @change="scheduleCalc" />
            </div>
          </div>
          <div class="oc-field">
            <label class="oc-lbl">Cut Sheet L × W</label>
            <div class="oc-2col-inner">
              <input v-model.number="form.cut_sheet_l" type="number" min="0" class="oc-inp" placeholder="L" @change="scheduleCalc" />
              <input v-model.number="form.cut_sheet_w" type="number" min="0" class="oc-inp" placeholder="W" @change="scheduleCalc" />
            </div>
          </div>
        </div>
        <div class="oc-field">
          <label class="oc-lbl">Cut Sheet Size 2 — L × W (optional)</label>
          <div class="oc-2col-inner">
            <input v-model.number="form.cut_sheet_l_2" type="number" min="0" class="oc-inp" placeholder="L" @change="scheduleCalc" />
            <input v-model.number="form.cut_sheet_w_2" type="number" min="0" class="oc-inp" placeholder="W" @change="scheduleCalc" />
          </div>
          <small v-if="form.cut_sheet_l_2 && form.cut_sheet_w_2">Full Sheet First: enter total ups per full sheet. Counts include both cut sizes.</small>
        </div>
        <div class="oc-3col">
          <div class="oc-field"><label class="oc-lbl">No of Cuts</label><input v-model.number="form.no_of_cuts" type="number" min="1" class="oc-inp" @change="scheduleCalc" /></div>
          <div class="oc-field"><label class="oc-lbl">No of Ups</label><input v-model.number="form.no_of_ups" type="number" min="1" class="oc-inp" @change="scheduleCalc" /></div>
          <div class="oc-field"><label class="oc-lbl">No of Colors</label><input v-model.number="form.no_of_colors" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
        </div>
        <div class="oc-2col">
          <div>
            <div class="oc-field">
              <label class="oc-lbl">Order Quantity <span v-if="hasBreakdowns" class="oc-total-badge">Splits: {{ fmtNum(additionalBreakdowns.reduce(function(s,q){return s+(parseFloat(q)||0);},0)) }}</span></label>
              <input v-model.number="form.item_qty" type="number" min="1" class="oc-inp" @change="scheduleCalc" />
            </div>
            <div v-if="isOffset" class="oc-field" style="margin-top:8px">
              <label class="oc-lbl">Board Count Mode</label>
              <select v-model="boardCountMode" class="oc-inp" @change="scheduleCalc">
                <option value="Required">Calculate Required Board Count</option>
                <option value="Breakdown">Calculate Board Count by Breakdown</option>
              </select>
            </div>
            <!-- Manual and automatic board splits. They affect sheets/wastage only. -->
            <div v-if="isOffset && boardCountMode === 'Breakdown'" class="oc-breakdown-wrap">
              <div class="oc-chips-label">Sheet splits (must total Order Quantity):</div>
              <div class="oc-chips-row">
                <span v-for="(q, i) in additionalBreakdowns" :key="i" class="oc-chip-extra">
                  {{ fmtNum(q) }}<button class="oc-chip-x" @click="removeBreakdown(i)" title="Remove">×</button>
                </span>
                <span class="oc-chip-adder">
                  <input type="number" v-model="newBreakdownQty" class="oc-chip-inp" placeholder="+ split" min="1" @keyup.enter="addBreakdown" />
                  <button class="oc-btn-mini" @click="addBreakdown">Add</button>
                </span>
              </div>
            </div>
          </div>
         <!-- <div class="oc-field"><label class="oc-lbl">Profit Margin (%)</label><input v-model.number="form.profit_margin" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
          <div class="oc-field"><label class="oc-lbl">Extra Production Cost (%)</label><input v-model.number="form.extra_prod_cost_pct" type="number" min="0" step="0.5" class="oc-inp" @change="scheduleCalc" /><div class="oc-hint">Added on top of total production cost before profit margin.</div></div>
        -->
		  </div>
      </div>

      <!-- ══ FLEXO: Label & Reel Specs ══ -->
      <div v-if="isFlexo">
        <div class="oc-divider-label">Material Dimensions</div>
        <div class="oc-2col">
          <div class="oc-field">
            <label class="oc-lbl">Reel Width (mm)</label>
            <input v-model.number="form.reel_width_mm" type="number" min="0" class="oc-inp" @change="scheduleCalc" />
          </div>
          <div class="oc-field">
            <label class="oc-lbl">Reel Length (m) <span class="oc-calc-tag">{{ form.reel_length_m > 0 ? 'manual' : 'auto' }}</span></label>
            <input type="number" v-model.number="form.reel_length_m" min="0" step="0.01" class="oc-inp"
              :placeholder="calc.sheet && calc.sheet.reel_length ? fmtQty(calc.sheet.reel_length) : 'auto'"
              @change="scheduleCalc" />
          </div>
        </div>

        <div class="oc-divider-label">Product / Label Dimensions (mm)</div>
        <div class="oc-2col">
          <div class="oc-field"><label class="oc-lbl">Width</label><input v-model.number="form.product_width_mm" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
          <div class="oc-field"><label class="oc-lbl">Length</label><input v-model.number="form.product_length_mm" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
        </div>
        <div class="oc-2col">
          <div class="oc-field"><label class="oc-lbl">Margin (mm)</label><input v-model.number="form.product_margin_mm" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
          <div class="oc-field"><label class="oc-lbl">Gap (mm)</label><input v-model.number="form.product_gap_mm" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
        </div>
        <div class="oc-2col">
          <div class="oc-field">
            <label class="oc-lbl">No of Colors <span v-if="addedColors" class="oc-total-badge">Total {{ effectiveColors }}</span></label>
            <input v-model.number="form.no_of_colors" type="number" min="0" class="oc-inp" @change="scheduleCalc" />
            <div v-if="addedColors" class="oc-hint">Base {{ form.no_of_colors || 0 }} + {{ addedColors }} from specs = <b>{{ effectiveColors }}</b> colors</div>
          </div>
          <div class="oc-field"><label class="oc-lbl">Order Quantity (stickers)</label><input v-model.number="form.item_qty" type="number" min="1" class="oc-inp" @change="scheduleCalc" /></div>
        </div>
        <div class="oc-2col">
          <div class="oc-field">
            <label class="oc-lbl">Plate Count <span class="oc-calc-tag">{{ form.plate_count_manual ? 'manual' : 'auto = colors' }}</span></label>
            <input :value="plateCount" @input="onPlateCountInput($event.target.value)" type="number" min="0" class="oc-inp" />
            <div v-if="form.plate_count_manual" class="oc-hint"><a href="#" @click.prevent="resetPlateCount">↺ reset to auto ({{ effectiveColors }})</a></div>
          </div>
          <div class="oc-field"><label class="oc-lbl">Plate Price (per plate)</label><input v-model.number="form.plate_price" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
        </div>
        <!-- <div class="oc-2col">
           <div class="oc-field"><label class="oc-lbl">Profit Margin (%)</label><input v-model.number="form.profit_margin" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
           <div class="oc-field"><label class="oc-lbl">Extra Production Cost (%)</label><input v-model.number="form.extra_prod_cost_pct" type="number" min="0" step="0.5" class="oc-inp" @change="scheduleCalc" /></div>
    	</div>  -->
      </div>
      <div class="oc-field">
        <label class="oc-lbl">Taxes</label>
        <div class="oc-chk-row">
          <label class="oc-chk-lbl"><input type="checkbox" v-model="form.tax_sscl" class="oc-chk" @change="scheduleCalc" /><span>SSCL (2.5%)</span></label>
          <label class="oc-chk-lbl"><input type="checkbox" v-model="form.tax_vat"  class="oc-chk" @change="scheduleCalc" /><span>VAT (18%)</span></label>
        </div>
      </div>

      <!-- ══ ADDITIONAL COST ITEMS (checkboxes) ══ -->
      <div class="oc-divider"></div>
      <div class="oc-divider-label">Additional Cost Items</div>
      <div v-if="loading" class="oc-loading">Loading…</div>
      <div v-else>
        <div v-for="(specs, groupName) in specsByGroup" :key="groupName" class="oc-group">
          <div class="oc-group-label oc-group-toggle" @click="toggleGroup(groupName)">
            <span>{{ groupName }}</span>
            <span class="oc-group-arrow">{{ collapsedGroups[groupName] ? '▶' : '▼' }}</span>
          </div>
          <div v-show="!collapsedGroups[groupName]">
          <div v-for="spec in groupSpecTreeSpecs(specs)" :key="spec.spec_name" class="oc-spec"
               :style="{ marginLeft: (specDepth(spec.spec_name) * 18) + 'px' }">
            <label class="oc-spec-label" :class="{active: isSelected(spec.spec_name)}">
              <input type="checkbox" class="oc-chk" :checked="isSelected(spec.spec_name)" @change="toggleSpec(spec.spec_name)" />
              <span class="oc-spec-name"><span v-if="specDepth(spec.spec_name)" style="color:#9ca3af">↳ </span>{{ spec.spec_name }}<span v-if="spec.adds_colors" class="oc-total-badge" style="margin-left:6px">+{{ spec.adds_colors }} color</span></span>
              <span v-if="isSelected(spec.spec_name)" class="oc-spec-chevron" @click.prevent.stop="toggleSpecCollapse(spec.spec_name)">
                {{ collapsedSpecs[spec.spec_name] ? '▶' : '▼' }}
              </span>
            </label>
            <div v-if="isSelected(spec.spec_name)" v-show="!collapsedSpecs[spec.spec_name]" class="oc-spec-detail">

              <!-- Machine assignment — opens Production Assignment dialog -->
              <div v-if="spec.has_machine" class="oc-machine-sec">
                <div class="oc-assign-row">
                  <div class="oc-assign-summary">
                    <span v-if="specState[spec.spec_name]._machine">
                      <b class="oc-assign-mname">{{ specState[spec.spec_name]._machine }}</b>
                      <span class="oc-assign-dim"> × {{ specState[spec.spec_name]._cycles || 1 }}</span>
                      <span v-if="specState[spec.spec_name]._csc" class="oc-badge-csc">CSC</span>
                      <span v-for="(foil, fi) in (specState[spec.spec_name]._foils || [])" :key="'f'+fi" class="oc-badge-ink" :style="foil.foil_group==='COLD'?'background:#bbdefb':'background:#ffe0b2'">
                        {{ foil.foil_group }} {{ foil.foil_name }}
                      </span>
                      <span v-for="(ink, ii) in (specState[spec.spec_name]._inks || [])" :key="'i'+ii" class="oc-badge-ink">
                        {{ ink.ink_name }}
                      </span>
                    </span>
                    <span v-else class="oc-no-assign">No machine assigned</span>
                  </div>
                  <button class="oc-btn-assign" @click.stop="openInkDialog(spec)">⚙ Assign</button>
                </div>
                <!-- Skip machine cost — auto-ticks per the spec's skip rules; untick to charge -->
                <label v-if="specHasSkipRule(spec)" class="oc-skip-row" :class="{active: effectiveSkip(spec.spec_name)}">
                  <input type="checkbox" class="oc-chk" :checked="effectiveSkip(spec.spec_name)" @change="toggleSkipMachine(spec.spec_name)" />
                  <span>{{ skipMachineLabel(spec.spec_name) }}</span>
                </label>
              </div>

              <!-- Foil allocation — dedicated foil spec (opens the foil picker) -->
              <div v-if="spec.allow_foil_assignment && !spec.has_machine" class="oc-machine-sec">
                <div class="oc-assign-row">
                  <div class="oc-assign-summary">
                    <span v-if="(specState[spec.spec_name]._foils || []).length">
                      <span v-for="(foil, fi) in (specState[spec.spec_name]._foils || [])" :key="'ff'+fi" class="oc-badge-ink" :style="foil.foil_group==='COLD'?'background:#bbdefb':'background:#ffe0b2'">
                        {{ foil.foil_group }} {{ foil.foil_name }} ({{ foil.percentage }}%)
                      </span>
                    </span>
                    <span v-else class="oc-no-assign">No foils assigned</span>
                  </div>
                  <button class="oc-btn-assign" @click.stop="openInkDialog(spec)">⚙ Assign Foils</button>
                </div>
              </div>

              <div v-for="cf in spec.cost_facts" :key="cf.cost_fact" class="oc-cf">
                <!-- Manual-select cost fact: added to the calculation ONLY when ticked -->
                <label v-if="cf.manual_select" class="oc-cf-toggle" :class="{active: isCostFactIncluded(spec.spec_name, cf)}">
                  <input type="checkbox" class="oc-chk" :checked="isCostFactIncluded(spec.spec_name, cf)" @change="toggleCostFact(spec.spec_name, cf.cost_fact)" />
                  <span>{{ cf.cost_fact }}</span>
                </label>
                <template v-if="isCostFactIncluded(spec.spec_name, cf)">
                <div v-if="spec.cost_facts.length > 1 && !cf.manual_select" class="oc-cf-title">{{ cf.cost_fact }}</div>
                <!-- Item selector -->
                <div v-if="cf.master && cf.master.items && cf.master.items.length > 1" class="oc-field">
                  <label class="oc-sublbl">Select Option</label>
                  <select class="oc-inp oc-sel"
                    :value="getSpecState(spec.spec_name, cf.cost_fact).selected_item"
                    @change="onItemSelect(spec.spec_name, cf.cost_fact, $event.target.value, cf.master.items)">
                    <option value="">— Select —</option>
                    <option v-for="item in cf.master.items" :key="item.item" :value="item.item">
                      {{ item.item_name || item.item }}{{ item.is_fix_rate && item.rate ? ' — LKR '+item.rate.toLocaleString() : '' }}
                    </option>
                  </select>
                </div>
                <!-- Single item auto-selected -->
                <div v-else-if="cf.master && cf.master.items && cf.master.items.length === 1" class="oc-cf-auto">
                  <span class="oc-sublbl">{{ cf.cost_fact }}:</span>
                  <span class="oc-cf-item">{{ cf.master.items[0].item_name || cf.master.items[0].item }}</span>
                  <span v-if="cf.master.items[0].is_fix_rate" class="oc-cf-rate">Fixed LKR {{ cf.master.items[0].rate.toLocaleString() }}</span>
                </div>
                <!-- Attribute inputs (single row) -->
                <div v-if="cf.is_primary && cf.master && !cf.master.allow_multiple_blocks && cf.master.attributes && cf.master.attributes.length" class="oc-attrs">
                  <div v-for="attr in cf.master.attributes" :key="attr.attribute_name" class="oc-attr-field">
                    <label class="oc-attr-lbl">{{ attr.lable || attr.attribute_name }}{{ attr.type==='Percentage' ? ' (%)' : '' }}</label>
                    <input :type="(attr.type==='Number'||attr.type==='Float'||attr.type==='Percentage')?'number':'text'" min="0" class="oc-inp"
                      :value="getAttrValue(spec.spec_name, cf.cost_fact, attr.attribute_name)"
                      @input="onAttrChange(spec.spec_name, cf.cost_fact, attr.attribute_name, $event.target.value, attr.type)" />
                  </div>
                </div>
                <!-- Multi-block attribute table — repeatable rows, one cost line each -->
                <div v-if="cf.is_primary && cf.master && cf.master.allow_multiple_blocks && cf.master.attributes && cf.master.attributes.length" class="oc-blocks">
                  <table class="oc-blk-tbl">
                    <thead>
                      <tr>
                        <th v-for="attr in cf.master.attributes" :key="attr.attribute_name">{{ attr.lable || attr.attribute_name }}</th>
                        <th v-if="blockHasArea(cf)">Area</th>
                        <th>Unit Price</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(blk, bi) in getBlocks(spec.spec_name, cf.cost_fact)" :key="bi">
                        <td v-for="attr in cf.master.attributes" :key="attr.attribute_name">
                          <input :type="(attr.type==='Number'||attr.type==='Float'||attr.type==='Percentage')?'number':'text'" min="0" class="oc-inp oc-blk-inp"
                            :value="blk[attr.attribute_name]"
                            @input="setBlockAttr(spec.spec_name, cf.cost_fact, bi, attr.attribute_name, $event.target.value, attr.type)" :disabled="viewOnly" />
                        </td>
                        <td v-if="blockHasArea(cf)" class="oc-blk-c">{{ fmtNum(blockArea(cf, blk)) }}</td>
                        <td class="oc-blk-c">{{ blockUnitRate(cf) ? fmtNum(blockUnitRate(cf)) : '—' }}</td>
                        <td class="oc-blk-c"><a v-if="!viewOnly" href="#" class="oc-blk-x" @click.prevent="removeBlock(spec.spec_name, cf.cost_fact, bi)" title="Remove">×</a></td>
                      </tr>
                      <tr v-if="!getBlocks(spec.spec_name, cf.cost_fact).length">
                        <td :colspan="cf.master.attributes.length + (blockHasArea(cf) ? 3 : 2)" class="oc-blk-empty">No blocks yet — click “Add Block”.</td>
                      </tr>
                    </tbody>
                  </table>
                  <button v-if="!viewOnly" type="button" class="oc-blk-add" @click="addBlock(spec.spec_name, cf.cost_fact)">+ Add Block</button>
                </div>
                <div v-if="cf.master && !cf.master.items.length && !cf.master.attributes.length && cf.master.calculation" class="oc-cf-info">ℹ️ {{ cf.master.calculation }}</div>
                </template>
              </div>
            </div>
          </div>
          </div><!-- /v-show collapsible group -->
        </div>
      </div>

      <!-- ══ MANUAL COST ITEMS (ad-hoc) ══ -->
      <div class="oc-divider"></div>
      <div class="oc-divider-label">Manual Cost Items</div>
      <div v-for="(mc, mi) in manualCosts" :key="'mc'+mi" style="display:flex;gap:5px;align-items:center;margin-bottom:5px">
        <input v-model="mc.name" type="text" placeholder="Name (e.g. Delivery)" class="oc-inp" style="flex:2;min-width:0" @input="scheduleCalc" />
        <select v-model="mc.cost_group" class="oc-inp oc-sel" style="flex:1.2;min-width:0" @change="scheduleCalc">
          <option value="Production">Production</option>
          <option value="Material">Material</option>
          <option value="Preparation">Preparation</option>
          <option value="Outsource">Outsource</option>
        </select>
        <input v-model.number="mc.qty" type="number" min="0" placeholder="Qty" class="oc-inp" style="width:60px" @input="scheduleCalc" />
        <input v-model.number="mc.rate" type="number" min="0" placeholder="Rate" class="oc-inp" style="width:78px" @input="scheduleCalc" />
        <span style="min-width:72px;text-align:right;font-family:monospace;font-size:11px;font-weight:600">{{ fmtCur(manualCostAmount(mc)) }}</span>
        <button @click="removeManualCost(mi)" title="Remove" style="border:none;background:#fee2e2;color:#b91c1c;border-radius:4px;width:22px;height:22px;cursor:pointer;flex:none">×</button>
      </div>
      <button class="oc-btn-mini" @click="addManualCost">+ Add Manual Cost</button>
      <div v-if="!manualCosts.length" class="oc-hint" style="margin-top:3px">Add ad-hoc costs (delivery, handling, etc.). Pick a type: Production / Material / Preparation.</div>

    </div>
    <div class="oc-finishing-fixed">
      <!-- ══ FINISHING (display-only labels for the Quotation; no cost impact) ══ -->
      <div class="oc-divider-label">Finishing (shown on Quotation)</div>
      <div style="display:flex;gap:6px;align-items:center;margin-bottom:8px">
        <select v-model="finishingPick"
                style="flex:1;padding:5px 8px;border:1px solid #d1d5db;border-radius:5px;font-size:13px;background:#fff">
          <option value="">— Select a finishing —</option>
          <option v-for="f in allFinishings" :key="f" :value="f" :disabled="selectedFinishings.indexOf(f) !== -1">{{ f }}</option>
        </select>
        <button type="button" class="btn btn-xs btn-default" style="white-space:nowrap" @click="addFinishing" :disabled="!finishingPick">+ Add</button>
      </div>
      <div v-if="selectedFinishings.length" class="oc-finishing-chips" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px">
        <span v-for="f in selectedFinishings" :key="f"
              style="display:inline-flex;align-items:center;gap:6px;padding:3px 10px;background:#eef2ff;border:1px solid #c7d2fe;border-radius:14px;font-size:12px;color:#3730a3">
          {{ f }}
          <a href="#" @click.prevent="removeFinishing(f)" title="Remove" style="color:#6366f1;font-weight:700;text-decoration:none;line-height:1">×</a>
        </span>
      </div>
      <div v-else style="font-size:11.5px;color:#9ca3af;margin-bottom:6px">No finishing selected — the quotation will show only the colour statement.</div>

    </div>
	<div class="oc-compact-footer">
	
	<div class="oc-field">
    <label class="oc-lbl">Remark</label>
    <textarea v-model="form.remarks" rows="1" class="oc-inp" style="height:34px;min-height:34px;max-height:72px;padding:5px 8px;resize:vertical" :disabled="viewOnly" placeholder="Enter remarks for this calculation"></textarea>
	</div>
	<div class="oc-divider-label">Profit & Extra Costs</div>
	<div class="oc-2col">
    <div class="oc-field"><label class="oc-lbl">Profit Margin (%)</label><input v-model.number="form.profit_margin" type="number" min="0" class="oc-inp" @change="scheduleCalc" /></div>
    <div class="oc-field"><label class="oc-lbl">Extra Production Cost (%)</label><input v-model.number="form.extra_prod_cost_pct" type="number" min="0" step="0.5" class="oc-inp" @change="scheduleCalc" /></div>
	</div>
	</div>
  </div>

  <!-- ═══════ RIGHT PANEL ═══════ -->
  <div class="oc-panel">
    <div class="oc-ph oc-ph-split">
      <div style="display:flex;align-items:center;gap:8px">
        <button v-if="costSheetRef" class="oc-btn oc-btn-back" @click="goBack">← Back to Cost Sheet</button>
        <span class="oc-pt">Price Calculation</span>
      </div>
      <div style="display:flex;gap:8px;align-items:center">
        <template v-if="!viewOnly">
          <span v-if="calcLoading" class="oc-spin"></span>
          <button class="oc-btn oc-btn-green" @click="calculate" :disabled="calcLoading || rateBlocked">⚡ {{ calcLoading ? 'Calculating…' : 'Calculate' }}</button>
          <button class="oc-btn oc-btn-blue"  @click="saveCosting" :disabled="saveLoading || rateBlocked || ratePendingCalc">💾 {{ saveLoading ? 'Saving…' : 'Save' }}</button>
        </template>
        <button v-else class="oc-btn oc-btn-print" @click="printPage">🖨 Print / PDF</button>
        <button v-if="savedDocName" class="oc-btn oc-btn-print" @click="downloadCsv" title="Download cost breakdown as Excel">⬇ Excel</button>
      </div>
    </div>
    <div class="oc-pb">

      <div v-if="savedDocName && !viewOnly" class="oc-saved-banner">
        ✓ Saved as <strong>{{ savedDocName }}</strong>
        <button class="oc-link-btn" @click="openDoc">Open Document →</button>
      </div>
      <div v-if="viewOnly && savedDocName" class="oc-view-banner">
        👁 VIEW ONLY — {{ savedDocName }}
      </div>

      <!-- Calculation switcher — qty breaks + finishing variants of the current item -->
      <div v-if="savedDocName && hasSwitcher()" class="oc-switcher">
        <div class="oc-sw-head">
          <span class="oc-sw-title" @click="switcherOpen = !switcherOpen">
            {{ switcherOpen ? '▾' : '▸' }} Calculations<span v-if="switcher.item_name"> — {{ switcher.item_name }}</span>
          </span>
          <button v-if="!viewOnly" class="oc-sw-add" @click="switcherAdd">＋ Add / Duplicate</button>
        </div>
        <div v-show="switcherOpen">
          <div class="oc-sw-tabs">
            <button class="oc-sw-tab" :class="{active: switcherTab==='qty'}" @click="switcherTab='qty'">Qty Breaks ({{ switcher.qty_breaks.length }})</button>
            <button class="oc-sw-tab" :class="{active: switcherTab==='fin'}" @click="switcherTab='fin'">Finishing Variants ({{ switcher.finishing_variants.length }})</button>
          </div>
          <div v-if="switcherTab==='qty'" class="oc-sw-scroll">
            <table class="oc-sw-tbl">
              <thead><tr><th>Order Qty</th><th class="r">Unit Cost</th><th class="r">Margin%</th><th class="r">Selling Unit Price</th><th class="r">Quotation Unit Price</th><th></th></tr></thead>
              <tbody>
                <tr v-if="!switcher.qty_breaks.length"><td colspan="6" class="oc-sw-empty">No qty breaks.</td></tr>
                <tr v-for="row in switcher.qty_breaks" :key="row.cb" :class="{cur: row.is_current}">
                  <td>{{ fmtNum(row.order_qty) }}</td>
                  <td class="r">{{ fmtRate(row.unit_cost) }}</td>
                  <td class="r">{{ row.profit_margin }}</td>
                  <td class="r">{{ fmtRate(row.quoted_price) }}</td>
                  <td class="r" :title="row.quotation || ''">
                    <template v-if="row.quotation_price != null">{{ row.quotation_currency }} {{ fmtRate(row.quotation_price) }}<br><small>{{ row.quotation }}</small></template>
                    <template v-else>—</template>
                  </td>
                  <td class="r nowrap">
                    <button v-if="!row.is_current" class="oc-sw-view" @click="switcherGo(row.cb)">View</button>
                    <span v-else class="oc-sw-badge">current</span>
                    <a v-if="!viewOnly && !row.is_current" href="#" class="oc-sw-x" @click.prevent="switcherDelete(row)" title="Delete">×</a>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="oc-sw-scroll">
            <table class="oc-sw-tbl">
              <thead><tr><th>Variant</th><th class="r">Unit Cost</th><th></th></tr></thead>
              <tbody>
                <tr v-if="!switcher.finishing_variants.length"><td colspan="3" class="oc-sw-empty">No finishing variants.</td></tr>
                <tr v-for="row in switcher.finishing_variants" :key="row.cb" :class="{cur: row.is_current}">
                  <td>{{ row.name }}</td>
                  <td class="r">{{ fmtCur(row.unit_cost) }}</td>
                  <td class="r nowrap">
                    <button v-if="!row.is_current" class="oc-sw-view" @click="switcherGo(row.cb)">View</button>
                    <span v-else class="oc-sw-badge">current</span>
                    <a v-if="!viewOnly && !row.is_current" href="#" class="oc-sw-x" @click.prevent="switcherDelete(row)" title="Delete">×</a>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- Offset: Sheet requirements -->
      <div v-if="calc.sheet && calc.sheet.full_sheet_qty" class="oc-result-card">
        <div class="oc-rc-title oc-rc-toggle" @click="sheetExpanded = !sheetExpanded">
          Sheet Requirements
          <span class="oc-collapse-chevron">{{ sheetExpanded ? '▴' : '▾' }}</span>
        </div>
        <div v-show="sheetExpanded" class="oc-kv-grid" style="margin-top:8px">
          <div class="oc-kv"><span class="k">{{ calc.sheet.sheet_calculation_method === "Full Sheet First" ? "Average Ups per Cut" : "Cut Sheet Ups" }}</span><span class="v">{{ calc.sheet.cut_sheet_ups }}</span></div>
          <div class="oc-kv"><span class="k">Cut Sheet Qty</span><span class="v">{{ fmtNum(calc.sheet.cut_sheet_qty) }}</span></div>
          <div class="oc-kv"><span class="k">Wastage <span class="oc-calc-tag">{{ isReqManual('wastage') ? 'manual' : 'auto' }}</span></span><span class="v">
            <input type="number" min="0" step="1" style="width:90px;text-align:right;padding:2px 6px;border:1px solid #d1d5db;border-radius:4px"
                   :value="reqDisplay('wastage')" @input="setReq('wastage', $event.target.value)" @change="scheduleCalc" :disabled="viewOnly" />
            <a v-if="isReqManual('wastage') && !viewOnly" href="#" @click.prevent="clearReq('wastage')" title="Reset to auto" style="margin-left:5px;color:#ef4444;font-weight:700;text-decoration:none">×</a>
          </span></div>
          <div class="oc-kv"><span class="k">{{ calc.sheet.sheet_calculation_method === "Full Sheet First" ? "Total Cut Sheets (incl. wastage)" : "Req. Cut Sheets" }}</span><span class="v">{{ fmtNum(calc.sheet.req_cut_sheets) }}</span></div>
          <div class="oc-kv"><span class="k">Full Sheet Qty</span><span class="v oc-v-blue">{{ fmtNum(calc.sheet.full_sheet_qty) }}</span></div>
        </div>
      </div>

      <!-- Flexo: Reel requirements -->
      <div v-if="calc.sheet && calc.sheet.reel_area" class="oc-result-card">
        <div class="oc-rc-title oc-rc-toggle" @click="flexoExpanded = !flexoExpanded">
          Reel Requirements
          <span class="oc-collapse-chevron">{{ flexoExpanded ? '▴' : '▾' }}</span>
        </div>
        <div v-show="flexoExpanded" class="oc-kv-grid" style="margin-top:8px">
          <div class="oc-kv"><span class="k">Ups</span><span class="v">{{ calc.sheet.ups }}</span></div>
          <div class="oc-kv"><span class="k">Stickers / Reel</span><span class="v">{{ fmtNum(calc.sheet.stickers_per_reel) }}</span></div>
          <div v-if="calc.sheet.material_wastage_width != null" class="oc-kv" title="Reel width − [Ups × (Product Width + Product Margin) + Printable Margin]"><span class="k">Material Wastage Width (mm)</span><span class="v">{{ fmtQty(calc.sheet.material_wastage_width) }}</span></div>
          <div class="oc-kv"><span class="k">Reel Length (m)</span><span class="v">{{ fmtNum(calc.sheet.reel_length) }}</span></div>
          <div class="oc-kv"><span class="k">Net Reel Area (m²)</span><span class="v">{{ fmtNum(calc.sheet.reel_area_net) }}</span></div>
          <div class="oc-kv"><span class="k">Setup Metrage (m)</span><span class="v">{{ calc.sheet.setup_metrage }}</span></div>
          <div v-if="calc.sheet.minimum_wastage_length != null" class="oc-kv"><span class="k">Minimum Wastage (m)</span><span class="v">{{ fmtQty(calc.sheet.minimum_wastage_length) }}</span></div>
          <div v-if="calc.sheet.wastage_length != null && !isReqManual('wastage_area')" class="oc-kv"><span class="k">Final Wastage Length (m)</span><span class="v">{{ fmtQty(calc.sheet.wastage_length) }}</span></div>
          <div class="oc-kv"><span class="k">Wastage %</span><span class="v">{{ (calc.sheet.wastage_pct * 100).toFixed(0) }}%</span></div>
          <div class="oc-kv"><span class="k">Wastage Area (m²) <span class="oc-calc-tag">{{ isReqManual('wastage_area') ? 'manual' : 'auto' }}</span></span><span class="v">
            <input type="number" min="0" step="0.0001" style="width:90px;text-align:right;padding:2px 6px;border:1px solid #d1d5db;border-radius:4px"
                   :value="reqDisplay('wastage_area')" @input="setReq('wastage_area', $event.target.value)" @change="scheduleCalc" :disabled="viewOnly" />
            <a v-if="isReqManual('wastage_area') && !viewOnly" href="#" @click.prevent="clearReq('wastage_area')" title="Reset to auto" style="margin-left:5px;color:#ef4444;font-weight:700;text-decoration:none">×</a>
          </span></div>
          <div class="oc-kv"><span class="k">Total Reel Area (m²)</span><span class="v oc-v-blue">{{ fmtNum(calc.sheet.reel_area) }}</span></div>
        </div>
      </div>

      <!-- Cost breakdown -->
      <div v-if="calc.cost_rows && calc.cost_rows.length" class="oc-result-card">
        <div class="oc-rc-title">Cost Breakdown</div>
        <div class="oc-tbl-scroll">
          <table class="oc-tbl">
            <thead>
              <tr>
                <th>Category</th>
                <th>Cost Item</th>
                <th>Group</th>
                <th>Item / Option</th>
                <th class="r">Qty</th>
                <th>UOM</th>
                <th class="r">Rate</th>
                <th class="r">Amount (LKR)</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="grp in groupedCostRows" :key="grp.group">
                <tr class="oc-grp-header">
                  <td colspan="7">{{ grp.group }} Costs</td>
                  <td class="r mono">{{ fmtCur(grp.subtotal) }}</td>
                </tr>
                <tr v-for="(row, ri) in grp.rows" :key="grp.group + '-' + ri + '-' + row.spec_name + '-' + row.cost_fact" :class="row.is_auto ? 'oc-auto-row' : ''">
                  <td>{{ row.spec_name }}<span v-if="row.is_auto" class="oc-auto-tag">auto</span></td>
                  <td>
                    {{ row.display_name || row.cost_fact }}
                    <div v-if="row.attribute_values && row.attribute_values.ink && row.attribute_values.percentage != null && row.attribute_values.percentage !== ''" style="font-size:12px;color:#526579;margin-top:2px">
                      Usage: {{ row.attribute_values.percentage }}%
                    </div>
                  </td>
                  <td class="oc-grp">{{ row.cost_group }}</td>
                  <td>
                    <span v-if="row.selected_item_name && row.selected_item_name !== row.selected_item">
                      {{ row.selected_item_name }}
                      <span class="oc-code-badge">{{ row.selected_item }}</span>
                    </span>
                    <span v-else>{{ row.selected_item }}</span>
                  </td>
                  <td class="r mono">{{ fmtQty(row.req_qty) }}</td>
                  <td class="oc-uom">{{ row.uom || '' }}</td>
                  <td class="r mono">{{ fmtRate(row.rate) }}</td>
                  <td class="r mono">{{ fmtCur(row.amount) }}</td>
                </tr>
              </template>
              <tr class="oc-subtot"><td colspan="7">Net Cost</td><td class="r mono">{{ fmtCur(calc.group_totals.net != null ? calc.group_totals.net : calc.group_totals.grand) }}</td></tr>
              <tr v-if="calc.pricing && calc.pricing.extra_prod_amt" class="oc-subtot"><td colspan="7">Extra Production Cost ({{ calc.pricing.extra_prod_pct }}% of Production)</td><td class="r mono">{{ fmtCur(calc.pricing.extra_prod_amt) }}</td></tr>
              <tr class="oc-tot"><td colspan="7"><strong>TOTAL COST</strong></td><td class="r mono">{{ fmtCur(calc.group_totals.grand) }}</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Pricing -->
      <div v-if="calc.pricing && calc.pricing.sell_total" class="oc-result-card">
        <div class="oc-rc-title">Final Pricing — Qty {{ fmtNum(calc.pricing.item_qty) }}</div>
        <table class="oc-ptbl">
          <thead><tr><th>Item</th><th class="r">Per Unit</th><th class="r">Total</th></tr></thead>
          <tbody>
            <tr><td>Unit Cost</td><td class="r mono">{{ fmtCur(calc.pricing.unit_cost) }}</td><td class="r mono">{{ fmtCur(calc.group_totals.grand) }}</td></tr>
            <tr v-if="form.tax_sscl"><td>SSCL (2.5%)</td><td class="r mono">{{ fmtCur(calc.pricing.sscl/(calc.pricing.item_qty||1)) }}</td><td class="r mono">{{ fmtCur(calc.pricing.sscl) }}</td></tr>
            <tr><td>Quoted ({{ form.profit_margin }}% margin)</td><td class="r mono">{{ fmtCur(calc.pricing.quoted_cost/(calc.pricing.item_qty||1)) }}</td><td class="r mono">{{ fmtCur(calc.pricing.quoted_cost) }}</td></tr>
            <tr v-if="form.tax_vat"><td>VAT (18%)</td><td class="r mono">{{ fmtCur(calc.pricing.vat/(calc.pricing.item_qty||1)) }}</td><td class="r mono">{{ fmtCur(calc.pricing.vat) }}</td></tr>
            <tr class="oc-tot"><td><strong>Selling Price</strong></td><td class="r mono">{{ fmtCur(calc.pricing.sell_unit) }}</td><td class="r mono">{{ fmtCur(calc.pricing.sell_total) }}</td></tr>
          </tbody>
        </table>
        <div class="oc-contrib">Material Contribution: <strong>{{ calc.pricing.mat_contrib ? calc.pricing.mat_contrib.toFixed(1) : '0.0' }}%</strong></div>
        <div class="oc-sell-badge">Unit Sell Price: LKR {{ fmtCur(calc.pricing.sell_unit) }}</div>
      </div>

      <div v-if="calcError" class="oc-error">⚠️ {{ calcError }}</div>

      <div v-if="!calcLoading && !(calc.cost_rows && calc.cost_rows.length) && !calcError" class="oc-empty">
        <div style="font-size:40px;margin-bottom:12px">📊</div>
        <p>Select material and machine,<br>tick any additional cost items,<br>then click <strong>Calculate</strong>.</p>
      </div>

    </div>
  </div>

</div>
		`,
	});

	window.__oc_app__ = app.mount(el);
}

// ─────────────────────────────────────────────────────────────
//  STYLES
// ─────────────────────────────────────────────────────────────
function oc_inject_styles() {
	if (document.getElementById('oc-page-styles')) return;
	var s = document.createElement('style'); s.id = 'oc-page-styles';
	s.textContent = `
/* Page-head removal — scoped to calculator wrapper only */
.oc-page-wrapper .page-head{display:none!important}
.oc-page-wrapper .layout-main-section-wrapper,.oc-page-wrapper .layout-main-section{padding:0!important;margin:0!important}
/* Layout: both panels fill viewport height and scroll independently */
.oc-wrap{display:grid;grid-template-columns:430px 1fr;gap:10px;padding:8px 10px;height:calc(100vh - 52px);overflow:hidden;font-size:13px;box-sizing:border-box}
@media(max-width:960px){.oc-wrap{grid-template-columns:1fr;height:auto;overflow:visible}}
.oc-panel{background:#fff;border:1px solid var(--border-color,#d1d5db);border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.06);display:flex;flex-direction:column;overflow:hidden;min-height:0}
@media(min-width:961px){.oc-wrap>.oc-panel:first-of-type{position:sticky;top:0;align-self:start;height:calc(100vh - 52px)}}
.oc-ph{display:flex;align-items:center;gap:8px;padding:9px 14px;background:var(--subtle-fg,#f8fafc);border-bottom:1px solid var(--border-color,#d1d5db);flex-shrink:0}
.oc-ph-split{justify-content:space-between}
.oc-pt{font-weight:700;font-size:13px;color:var(--text-color,#1f272e)}
.oc-badge{font-size:10px;font-weight:700;background:#2c7be5;color:#fff;border-radius:4px;padding:2px 7px;letter-spacing:.05em}
.oc-pb{padding:12px 14px;overflow-y:auto;overflow-x:hidden;flex:1;min-height:0}
/* Keep quotation finishings visible outside the independently scrolling inputs. */
.oc-finishing-fixed{flex-shrink:0;padding:6px 14px;border-top:1px solid #e5e7eb;background:#fff}
.oc-finishing-fixed .oc-divider-label{margin:0 0 5px;padding-bottom:3px}
.oc-finishing-fixed select{min-width:0}
.oc-finishing-chips{max-height:14vh;overflow-y:auto}
.oc-compact-footer{flex-shrink:0;padding:6px 14px;border-top:1px solid #e5e7eb;background:#f9fafb}
.oc-compact-footer .oc-field{margin-bottom:4px}
.oc-compact-footer .oc-divider-label{margin:3px 0 4px;padding-bottom:2px}
.oc-compact-footer .oc-inp{height:28px}
.oc-field{margin-bottom:10px}
.oc-lbl{display:block;font-size:10.5px;font-weight:700;color:var(--text-muted,#6b7280);margin-bottom:3px;text-transform:uppercase;letter-spacing:.04em}
.oc-lbl-blue{color:#2c7be5}
.oc-sublbl{font-size:11px;font-weight:600;color:#6b7280;margin-bottom:3px;display:block}
.oc-inp{width:100%;height:30px;padding:0 9px;border:1px solid var(--border-color,#d1d5db);border-radius:4px;font-size:13px;color:var(--text-color,#1f272e);background:var(--control-bg,#fff);box-sizing:border-box;outline:none;transition:border-color .15s,box-shadow .15s}
.oc-inp:focus{border-color:#2c7be5;box-shadow:0 0 0 2px rgba(44,123,229,.15)}
.oc-sel{-webkit-appearance:none;appearance:none;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='10' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2'%3E%3Cpolyline points='6 9 12 15 18 9'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 9px center;padding-right:26px;cursor:pointer}
.oc-2col{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.oc-2col-inner{display:flex;gap:6px}.oc-2col-inner .oc-inp{flex:1}
.oc-3col{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:10px}
.oc-chk-row{display:flex;gap:16px;margin-top:4px}
.oc-chk-lbl{display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12.5px}
.oc-chk{width:14px;height:14px;accent-color:#2c7be5;cursor:pointer;flex-shrink:0}
.oc-divider{border:none;border-top:1px solid #e5e7eb;margin:12px 0}
.oc-divider-label{font-size:10.5px;font-weight:700;color:#1a3a5c;text-transform:uppercase;letter-spacing:.06em;margin:12px 0 8px;padding-bottom:5px;border-bottom:2px solid #eef2f8}
/* Auto cards (Material + Machine) */
.oc-auto-card{background:#f5f8ff;border:1px solid #d0e2ff;border-radius:6px;padding:10px 12px;margin-bottom:12px}
.oc-auto-card-title{font-size:11px;font-weight:700;color:#1a3a5c;text-transform:uppercase;letter-spacing:.05em;margin-bottom:8px;display:flex;align-items:center;gap:6px}
.oc-auto-dot{width:8px;height:8px;border-radius:50%;background:#d1d5db;flex-shrink:0}
.oc-auto-dot.on{background:#28a745}
.oc-auto-ok{color:#28a745;font-weight:600;font-size:10px;margin-left:4px}
/* Material link field */
.mlf{position:relative}.mlf-row{display:flex;gap:4px;align-items:center}
.mlf-inp{flex:1}
.mlf-x{background:none;border:none;color:#6b7280;cursor:pointer;font-size:13px;padding:0 4px;border-radius:3px;flex-shrink:0}.mlf-x:hover{color:#dc3545}
.mlf-spin{width:14px;height:14px;border:2px solid #d1d5db;border-top-color:#2c7be5;border-radius:50%;animation:oc-spin .6s linear infinite;display:inline-block;flex-shrink:0}
@keyframes oc-spin{to{transform:rotate(360deg)}}
.mlf-badge{display:flex;align-items:center;gap:6px;margin-top:4px;font-size:11.5px}
.mlf-badge-check{color:#28a745;font-weight:700}
.mlf-badge-name{font-weight:600;color:#1f272e}
.mlf-badge-code{color:#6b7280;background:#f0f0f0;border-radius:3px;padding:1px 5px;font-size:10.5px}
.mlf-drop{position:absolute;top:calc(100% + 2px);left:0;right:0;z-index:9999;background:#fff;border:1px solid #d1d5db;border-radius:5px;box-shadow:0 4px 18px rgba(0,0,0,.12);max-height:220px;overflow-y:auto}
.mlf-row-item{display:flex;flex-direction:column;gap:2px;padding:8px 12px;cursor:pointer;border-bottom:1px solid #f5f5f5;transition:background .1s}
.mlf-row-item:last-child{border-bottom:none}
.mlf-row-item:hover,.mlf-row-item.active{background:#e8f0fd}
.mlf-ri-name{font-weight:600;font-size:13px;color:#1f272e}
.mlf-ri-meta{display:flex;align-items:center;gap:8px}
.mlf-ri-code{color:#6b7280;font-size:11px;background:#f0f0f0;border-radius:3px;padding:1px 5px}
.mlf-ri-rate{color:#28a745;font-size:11px;font-weight:600}
.mlf-empty{padding:12px;color:#9ca3af;font-size:12px;font-style:italic;text-align:center}
/* Spec list */
.oc-loading{color:#6b7280;font-style:italic;font-size:12px;padding:8px 0}
.oc-group{margin-bottom:14px}
.oc-group-label{font-size:10px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:.06em;margin-bottom:5px}
.oc-group-toggle{cursor:pointer;display:flex;justify-content:space-between;align-items:center;padding:4px 6px;border-radius:4px;user-select:none}
.oc-group-toggle:hover{background:#f0f4ff;color:#1a3a5c}
.oc-group-arrow{font-size:9px;color:#9ca3af;transition:transform .15s}
.oc-chips-label{font-size:10px;color:#888;font-weight:600;text-transform:uppercase;letter-spacing:.04em;margin-bottom:4px}
.oc-calc-val{background:#f0f4ff;border:1px solid #dde4f0;border-radius:4px;padding:6px 10px;font-family:monospace;font-size:13px;font-weight:600;color:#1a3a5c;min-height:34px;display:flex;align-items:center}
.oc-calc-tag{font-size:9px;font-weight:400;background:#e0eaff;color:#3b5bdb;border-radius:3px;padding:1px 5px;margin-left:4px;text-transform:uppercase;letter-spacing:.04em;vertical-align:middle}
.oc-spec{border-radius:5px;margin-bottom:3px;overflow:hidden;border:1px solid transparent}
.oc-spec:has(.oc-spec-label.active){border-color:#2c7be5}
.oc-spec-label{display:flex;align-items:center;gap:8px;padding:7px 10px;cursor:pointer;border-radius:5px;background:#f8fafc;transition:background .12s;user-select:none}
.oc-spec-label.active{background:#e8f0fd}
.oc-spec-label:hover{background:#f0f4ff}
.oc-spec-name{flex:1;font-weight:600;font-size:13px;color:#1f272e}
.oc-spec-chevron{font-size:9px;color:#9ca3af;padding:2px 4px;border-radius:3px;cursor:pointer;line-height:1}
.oc-spec-chevron:hover{background:#e0eaff;color:#1a3a5c}
/* Machine assign row */
.oc-assign-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:4px 0}
.oc-assign-summary{flex:1;font-size:12px;min-width:0}
.oc-assign-mname{color:#1a3a5c}
.oc-assign-dim{color:#888;font-size:11px}
.oc-no-assign{color:#aaa;font-style:italic;font-size:12px}
.oc-badge-csc{background:#fff3cd;color:#856404;border-radius:3px;padding:1px 5px;font-size:10px;margin-left:4px}
.oc-badge-ink{background:#e3f2fd;color:#1565c0;border-radius:3px;padding:1px 5px;font-size:10px;margin-left:4px}
.oc-btn-assign{padding:4px 10px;background:#1a3a5c;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:12px;white-space:nowrap}
.oc-btn-assign:hover{background:#2c5f8a}
/* Production Assignment dialog */
.oc-pa-overlay{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:9999;display:flex;align-items:center;justify-content:center}
.oc-pa-dialog{background:#fff;border-radius:8px;box-shadow:0 8px 32px rgba(0,0,0,.18);width:460px;max-width:95vw;max-height:90vh;display:flex;flex-direction:column}
.oc-pa-hdr{padding:14px 18px;background:#1a3a5c;color:#fff;border-radius:8px 8px 0 0;font-size:14px;font-weight:600}
.oc-pa-body{padding:16px 18px;overflow-y:auto;flex:1}
.oc-pa-ftr{padding:10px 18px;border-top:1px solid #e5e7eb;display:flex;justify-content:flex-end;gap:8px}
.oc-hint{font-size:11px;color:#888;margin-top:3px;font-style:italic}
.oc-pa-section-hdr{font-size:11px;font-weight:700;color:#1a3a5c;text-transform:uppercase;letter-spacing:.06em;margin-bottom:4px;padding-bottom:3px;border-bottom:1px solid #e5e7eb}
.oc-no-inks{color:#aaa;font-style:italic;font-size:12px;padding:4px 0}
.oc-ink-chip{display:flex;align-items:center;justify-content:space-between;background:#e3f2fd;border-radius:5px;padding:5px 10px;margin-bottom:4px}
.oc-ink-chip-label{font-size:13px;color:#1565c0;font-weight:500}
.oc-ink-pct{font-size:11px;color:#1976d2;font-weight:400}
.oc-ink-rm{background:transparent;border:none;cursor:pointer;font-size:14px;padding:0 2px;opacity:.7}
.oc-ink-rm:hover{opacity:1}
.oc-add-ink{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.oc-ink-sel{flex:1;min-width:140px}
.oc-pct-inp{width:60px!important}
.oc-pct-sym{font-size:13px;color:#555;margin-left:-4px}
.oc-btn-cancel{padding:6px 14px;background:#f3f4f6;color:#374151;border:1px solid #d1d5db;border-radius:4px;cursor:pointer;font-size:13px}
.oc-btn-cancel:hover{background:#e5e7eb}
.oc-spec-detail{padding:10px 12px;background:#f9fbff;border-top:1px solid #e0eaff}
.oc-cf{margin-bottom:8px}.oc-cf:last-child{margin-bottom:0}
.oc-cf-title{font-size:11px;font-weight:700;color:#1a3a5c;margin-bottom:5px;text-transform:uppercase;letter-spacing:.03em}
.oc-cf-auto{display:flex;align-items:center;gap:8px;font-size:12.5px;padding:2px 0}
.oc-cf-item{font-weight:600;color:#1f272e}
.oc-cf-rate{color:#28a745;font-size:11px;font-weight:600}
.oc-cf-info{font-size:11.5px;color:#6b7280;font-style:italic;padding:3px 0}
.oc-attrs{display:flex;flex-wrap:wrap;gap:10px;margin-top:8px;padding:8px 10px;background:#f0f4ff;border-radius:4px;border-left:3px solid #2c7be5}
.oc-attr-field{display:flex;flex-direction:column;min-width:80px;flex:1}
.oc-attr-lbl{font-size:11px;font-weight:600;color:#6b7280;margin-bottom:3px}
/* Multi-block attribute table */
/* min-width:0 + overflow-x:auto keep the block table INSIDE its own box so it scrolls
   locally instead of pushing the whole left panel sideways (the flex min-width:auto trap). */
.oc-blocks{margin-top:8px;padding:8px 10px;background:#f0f4ff;border-radius:4px;border-left:3px solid #2c7be5;overflow-x:auto;max-width:100%;min-width:0}
.oc-blk-tbl{width:100%;border-collapse:collapse;font-size:11.5px}
.oc-blk-tbl th{text-align:left;font-size:10px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:.03em;padding:2px 6px 5px;border-bottom:1px solid #d7e0f5;white-space:nowrap}
.oc-blk-tbl td{padding:3px 6px;vertical-align:middle}
.oc-blk-inp{padding:4px 5px!important;font-size:12px!important;min-width:42px;width:100%;box-sizing:border-box}
.oc-blk-c{color:#334155;font-weight:600;text-align:right;white-space:nowrap}
.oc-blk-x{color:#ef4444;font-weight:700;text-decoration:none;font-size:15px;padding:0 4px}
.oc-blk-x:hover{color:#b91c1c}
.oc-blk-empty{color:#94a3b8;font-style:italic;padding:8px 6px}
.oc-blk-add{margin-top:8px;background:#2c7be5;color:#fff;border:none;border-radius:4px;padding:5px 14px;font-size:12px;font-weight:600;cursor:pointer}
.oc-blk-add:hover{background:#1a68d1}
/* Calculation switcher panel */
.oc-switcher{margin-bottom:12px;border:1px solid #d9e2f3;border-radius:6px;background:#f8fbff;overflow:hidden}
.oc-sw-head{display:flex;align-items:center;justify-content:space-between;padding:7px 10px;background:#eef4ff;border-bottom:1px solid #d9e2f3}
.oc-sw-title{font-size:12px;font-weight:700;color:#1a3a5c;cursor:pointer;user-select:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:70%}
.oc-sw-add{background:#2c7be5;color:#fff;border:none;border-radius:4px;padding:4px 10px;font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap}
.oc-sw-add:hover{background:#1a68d1}
.oc-sw-tabs{display:flex;gap:4px;padding:6px 8px 0}
.oc-sw-tab{background:transparent;border:none;border-bottom:2px solid transparent;padding:4px 10px;font-size:11.5px;font-weight:600;color:#6b7280;cursor:pointer}
.oc-sw-tab.active{color:#1a3a5c;border-bottom-color:#2c7be5}
.oc-sw-scroll{overflow-x:auto;padding:4px 8px 8px}
.oc-sw-tbl{width:100%;border-collapse:collapse;font-size:11.5px}
.oc-sw-tbl th{text-align:left;font-size:10px;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:.03em;padding:3px 6px;border-bottom:1px solid #e0eaff;white-space:nowrap}
.oc-sw-tbl td{padding:4px 6px;border-bottom:1px solid #f0f4fb;white-space:nowrap}
.oc-sw-tbl td.r,.oc-sw-tbl th.r{text-align:right}
.oc-sw-tbl td.nowrap{white-space:nowrap}
.oc-sw-tbl tr.cur{background:#e8f2ff}
.oc-sw-view{background:#2c7be5;color:#fff;border:none;border-radius:3px;padding:2px 9px;font-size:10.5px;font-weight:600;cursor:pointer}
.oc-sw-view:hover{background:#1a68d1}
.oc-sw-badge{display:inline-block;font-size:9px;font-weight:700;background:#28a745;color:#fff;border-radius:3px;padding:1px 6px;text-transform:uppercase}
.oc-sw-x{color:#ef4444;font-weight:700;text-decoration:none;font-size:15px;padding:0 5px;margin-left:4px}
.oc-sw-x:hover{color:#b91c1c}
.oc-sw-empty{color:#94a3b8;font-style:italic;padding:8px 6px;text-align:center}
/* Machine section inside spec detail */
.oc-machine-sec{background:#fff8e1;border:1px solid #ffe082;border-radius:5px;padding:8px 10px;margin-bottom:10px}
.oc-skip-row{display:flex;align-items:center;gap:7px;margin-top:7px;padding-top:7px;border-top:1px dashed #e6d08a;font-size:11.5px;color:#6b5900;cursor:pointer}
.oc-skip-row.active{color:#8a5a00;font-weight:600}
/* Buttons */
.oc-btn{display:inline-flex;align-items:center;gap:5px;height:28px;padding:0 14px;border:none;border-radius:4px;font-size:12.5px;font-weight:500;cursor:pointer;transition:filter .15s}
.oc-btn:disabled{opacity:.4;cursor:not-allowed}
.oc-btn-blue{background:#2c7be5;color:#fff}.oc-btn-blue:hover:not(:disabled){filter:brightness(1.1)}
.oc-btn-green{background:#28a745;color:#fff}.oc-btn-green:hover:not(:disabled){filter:brightness(1.1)}
.oc-btn-back{background:#6c757d;color:#fff}.oc-btn-back:hover{filter:brightness(1.1)}
.oc-type-toggle{display:flex;gap:2px;background:#e9ecef;border-radius:5px;padding:2px}
.oc-type-btn{background:none;border:none;padding:3px 12px;border-radius:4px;font-size:11px;font-weight:700;cursor:pointer;color:#6b7280;transition:all .15s;letter-spacing:.05em}
.oc-type-btn.active{background:#2c7be5;color:#fff;box-shadow:0 1px 3px rgba(44,123,229,.3)}
.oc-spin{width:14px;height:14px;border:2px solid rgba(0,0,0,.12);border-top-color:#2c7be5;border-radius:50%;animation:oc-spin .6s linear infinite;display:inline-block}
/* Right panel */
.oc-saved-banner{background:#f0fff4;border:1px solid #9ae6b4;border-radius:5px;padding:9px 14px;color:#276749;font-size:13px;display:flex;align-items:center;gap:8px;margin-bottom:14px}
.oc-link-btn{background:none;border:none;color:#2c7be5;cursor:pointer;font-size:13px;text-decoration:underline;margin-left:4px}
.oc-result-card{background:var(--subtle-fg,#f8fafc);border:1px solid var(--border-color,#e5e7eb);border-radius:5px;padding:12px 14px;margin-bottom:14px}
.oc-rc-title{font-weight:700;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#1a3a5c;margin-bottom:10px;padding-bottom:6px;border-bottom:1px solid #e5e7eb}
.oc-kv-grid{display:grid;grid-template-columns:1fr 1fr;gap:5px}
.oc-kv{display:flex;justify-content:space-between;font-size:12px;padding:4px 8px;border-radius:3px;background:#fff;border:1px solid #eee}
.oc-kv .k{color:#6b7280}.oc-kv .v{font-weight:600;color:#1f272e}.oc-v-blue{color:#2c7be5!important}
.oc-tbl-scroll{overflow:auto;max-height:70vh;border-radius:4px;border:1px solid #d1d5db}
.oc-tbl{width:100%;border-collapse:collapse;font-size:12px}
.oc-tbl thead tr{background:#1a3a5c}
.oc-grp-header td{background:#1a3a5c!important;color:#fff;font-weight:700;font-size:11px;text-transform:uppercase;letter-spacing:.04em;padding:6px 8px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.oc-cf-toggle{display:flex;align-items:center;gap:7px;padding:5px 9px;border:1px solid #e5e7eb;border-radius:5px;cursor:pointer;font-size:12px;font-weight:600;color:#374151;margin-bottom:6px}
.oc-cf-toggle.active{background:#eef4ff;border-color:#93c5fd;color:#1a3a5c}
.oc-tbl th{padding:7px 10px;color:#fff;font-weight:600;font-size:11px;letter-spacing:.04em;text-align:left;white-space:nowrap}
.oc-tbl th.r{text-align:right}
.oc-tbl td{padding:6px 10px;border-bottom:1px solid #f0f0f0}
.oc-tbl tbody tr:hover td{background:#f5f8ff}
.oc-auto-row td{background:#fafff7!important}
.oc-auto-tag{display:inline-block;font-size:9px;font-weight:700;background:#28a745;color:#fff;border-radius:3px;padding:1px 4px;margin-left:6px;text-transform:uppercase}
.oc-grp{color:#6b7280;font-size:11px}
.oc-tbl .r,.oc-ptbl .r{text-align:right}
.mono{font-family:monospace;font-weight:600}
.oc-code-badge{display:inline-block;font-size:10px;color:#6b7280;background:#f0f0f0;border-radius:3px;padding:0px 4px;margin-left:5px;font-family:monospace}
.oc-sub td{background:#eef2f8!important;font-weight:600;border-top:1px solid #c8d5e8}
.oc-tot td{background:#1a3a5c!important;color:#fff!important;font-weight:700}
.oc-ptbl{width:100%;border-collapse:collapse;font-size:12px}
.oc-ptbl thead tr{background:#28a745}
.oc-ptbl th{padding:7px 10px;color:#fff;font-weight:600;font-size:11px;letter-spacing:.04em;white-space:nowrap;text-align:left}
.oc-ptbl td{padding:6px 10px;border-bottom:1px solid #f0f0f0}
.oc-ptbl tbody tr:nth-child(even) td{background:#f8fafc}
.oc-contrib{font-size:12px;color:#6b7280;margin-top:10px}
.oc-sell-badge{display:inline-block;background:#28a745;color:#fff;border-radius:4px;padding:5px 16px;font-size:14px;font-weight:700;margin-top:10px}
.oc-error{background:#fff5f5;border:1px solid #fed7d7;border-radius:5px;padding:12px 14px;color:#c53030;font-size:13px;margin-bottom:14px}
.oc-empty{text-align:center;padding:50px 20px;color:#9ca3af}
.oc-empty p{font-size:13px;line-height:1.7;margin-top:8px}
/* Collapsible result cards */
.oc-rc-toggle{cursor:pointer;display:flex;justify-content:space-between;align-items:center;user-select:none}
.oc-rc-toggle:hover{color:#2c7be5}
.oc-collapse-chevron{font-size:11px;opacity:.6;margin-left:6px;transition:transform .15s}
.oc-hint{font-size:11px;color:#6b7280;margin-top:3px;display:block}
/* View-only mode */
/* View-only mode: keep the panel scrollable/viewable, but lock every editable control
   (do NOT put pointer-events:none on the panel itself — that also blocks scrolling). */
.oc-view-overlay{opacity:.92;user-select:none}
.oc-view-overlay input,.oc-view-overlay select,.oc-view-overlay textarea,.oc-view-overlay button,.oc-view-overlay a{pointer-events:none!important}
.oc-view-banner{background:#1a3a5c;color:#fff;padding:8px 14px;font-size:12px;font-weight:600;border-radius:4px;display:flex;align-items:center;gap:6px;margin-bottom:12px;letter-spacing:.02em}
.oc-btn-print{background:#1a3a5c;color:#fff}.oc-btn-print:hover{filter:brightness(1.2)}
.oc-breakdown-wrap{margin-top:4px;margin-bottom:8px}
.oc-chips-row{display:flex;flex-wrap:wrap;gap:5px;align-items:center;min-height:28px}
.oc-chip-base{background:#1a73e8;color:#fff;padding:3px 10px;border-radius:12px;font-size:12px;font-weight:600}
.oc-chip-extra{background:#455a64;color:#fff;padding:3px 6px 3px 10px;border-radius:12px;font-size:12px;display:flex;align-items:center;gap:4px}
.oc-chip-x{background:transparent;border:none;color:#fff;cursor:pointer;font-size:14px;padding:0 2px;line-height:1;opacity:.8}
.oc-chip-x:hover{opacity:1}
.oc-chip-adder{display:flex;align-items:center;gap:4px}
.oc-chip-inp{width:80px;padding:3px 6px;border:1px solid #ccc;border-radius:4px;font-size:12px;height:26px}
.oc-btn-mini{padding:3px 8px;background:#43a047;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:12px;height:26px}
.oc-btn-mini:hover{background:#388e3c}
.oc-total-badge{font-size:11px;background:#e8f5e9;color:#2e7d32;padding:1px 6px;border-radius:8px;font-weight:600;margin-left:6px}
.oc-uom{color:#888;font-size:11px;text-align:center;white-space:nowrap}
/* Print */
@media print{
  body>.navbar,body>.container>.page-container>.page-head,
  .oc-view-banner,.oc-ph .oc-btn-back,
  .oc-wrap .oc-panel:first-child{display:none!important}
  .oc-wrap{height:auto!important;overflow:visible!important;display:block!important;padding:0!important;grid-template-columns:none!important}
  .oc-panel{height:auto!important;overflow:visible!important;border:none!important;box-shadow:none!important}
  .oc-pb{overflow:visible!important;height:auto!important}
  .oc-tbl-scroll{max-height:none!important;overflow:visible!important}
  .oc-ph{border-bottom:1px solid #ccc!important;margin-bottom:8px}
  .oc-result-card{page-break-inside:avoid;border:1px solid #ccc!important}
  .oc-sell-badge{-webkit-print-color-adjust:exact;print-color-adjust:exact}
  .oc-tbl thead tr,.oc-ptbl thead tr,.oc-tot td,.oc-sub td{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
	`;
	document.head.appendChild(s);
}

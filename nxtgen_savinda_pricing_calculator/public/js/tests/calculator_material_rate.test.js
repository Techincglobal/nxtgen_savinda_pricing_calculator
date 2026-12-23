const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function calculator() {
	let options;
	const calls = [];
	const context = {
		Vue: {createApp(o) { options = o; return {mount() { return {}; }}; }},
		frappe: {pages: {'offset-calculator': {}}, call(opts) { calls.push(opts); }},
		window: {},
	};
	const script = '../../../nxtgen_savinda_pricing_calculator/page/offset_calculator/offset_calculator.js';
	vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, script), 'utf8'), context);
	context.oc_mount_app({});
	const state = Object.assign(options.data(), options.methods, {scheduleCalc() {}});
	for (const key of ['isCustomMaterial', 'rateTooLow', 'rateBlocked', 'materialReady']) {
		Object.defineProperty(state, key, {get: options.computed[key]});
	}
	state.calcPayload = {form: state.form};
	return {state, calls};
}

test('a lower rate blocks Calculate and Save until corrected and recalculated', () => {
	for (const kind of ['Flexo', 'Offset']) {
		const {state, calls} = calculator();
		state.form.pricing_type = kind;
		state.form.ref = 'TEST';
		state.pickMaterial({name: 'MAT'});
		assert.equal(state.rateBlocked, true);
		calls.shift().callback({message: {rate: 10.12345, source: 'valuation_rate'}});
		assert.equal(state.form.material_rate, 10.12345);
		state.form.material_rate = 10.12344;
		state.materialRateChanged();
		assert.equal(state.rateTooLow, true);
		state.calculate();
		state.saveCosting();
		assert.equal(calls.length, 0);
		state.form.material_rate = 11;
		state.materialRateChanged();
		state.saveCosting();
		assert.equal(calls.length, 0);
		state.calculate();
		calls.shift().callback({message: {pricing: {unit_cost: 123}}});
		state.saveCosting();
		const saved = JSON.parse(calls.shift().args.payload);
		assert.equal(saved.form.material_rate, 11);
		assert.equal(saved.calc_result.pricing.unit_cost, 123);
		assert.equal(state.systemRate, 10.12345);
	}
});

test('reopening preserves an override and price list changes check it again', () => {
	const {state, calls} = calculator();
	state.form.base_material = 'BOARD';
	state.form.material_rate = 15;
	state.refreshMaterialRate();
	calls.shift().callback({message: {rate: 12, source: 'valuation_rate'}});
	assert.equal(state.form.material_rate, 15);
	state.form.price_list = 'Retail';
	state.priceListChanged();
	const lookup = calls.shift();
	assert.equal(lookup.args.price_list, 'Retail');
	lookup.callback({message: {rate: 16, source: 'price_list'}});
	assert.equal(state.rateTooLow, true);
	state.form.material_rate = state.systemRate;
	assert.equal(state.rateTooLow, false);
	state.form.price_list = '';
	state.priceListChanged();
	calls.shift().callback({message: {rate: 12, source: 'valuation_rate'}});
	assert.equal(state.form.material_rate, 12);
});

test('late responses, lookup failures, custom materials and read-only history', () => {
	const {state, calls} = calculator();
	state.pickMaterial({name: 'A'});
	state.pickMaterial({name: 'B'});
	calls.pop().error();
	calls.pop().callback({message: {rate: 20, source: 'valuation_rate'}});
	assert.equal(state.rateBlocked, true);
	assert.equal(state.systemRate, null);
	state.form.material_type = 'Custom';
	state.refreshMaterialRate(true);
	assert.equal(state.rateBlocked, false);
	assert.equal(calls.length, 0);
	state.form.material_type = 'Existing';
	state.viewOnly = true;
	state.refreshMaterialRate();
	calls.shift().callback({message: {rate: 21, source: 'valuation_rate'}});
	assert.equal(state.systemRate, 21);
	assert.equal(state.form.material_rate, 0);
	assert.equal(state.rateTooLow, false);
});

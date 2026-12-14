import assert from 'node:assert/strict';
import test from 'node:test';
import { resolve } from 'node:path';
import { loadConfigFromFile } from 'vite';

import { C2ApiError, buildRecommendationRequest, requestHotelRecommendations, validateC2RecommendationResponse, validateTripWindow } from '../src/api/c2.js';
import { buildC3PlanningPayload, createLatestRequestGate, hotelSelectionIssue, verifyC3Hotel } from '../src/lib/c2C3Integration.js';
import { createScenarioRequest, DEMO_SCENARIOS } from '../src/data/demoScenarios.js';

const validHandoff = {
  trip: { stay_in: ['Kandy'], check_in: '2027-01-01', check_out: '2027-01-04', nights: 3 },
  interests: ['culture'],
  health: { consent_given: false },
  recommended_hotels: [
    { hotel_id: 'kandy-hotel-1', rank: 1, name: 'Hill Hotel', town: 'Kandy', latitude: 7.29, longitude: 80.63 },
    { hotel_id: 'kandy-hotel-2', rank: 2, name: 'Lake Hotel', town: 'Kandy', latitude: 7.30, longitude: 80.64 },
  ],
};
const validResponse = { ranked_hotels: [], for_c3: validHandoff };
const jsonResponse = (body, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => body });

test('builds a request using C2 schema fields and splits places by line', () => {
  const request = buildRecommendationRequest({
    destination: ' Kandy ', check_in: '2027-01-01', check_out: '2027-01-15', adults: '2', children: '1',
    budget_min: '5000', budget_max: '25000', budget_total_lkr: '90000', travel_purpose: 'family', top_k: '5',
    interests: ['culture', 'nature'], accessibility_needs: ['low_steps'],
    want_to_visit: 'Temple of the Tooth\nPeradeniya Gardens', dates_fixed: true,
  });

  assert.deepEqual(request, {
    destination: 'Kandy', check_in: '2027-01-01', check_out: '2027-01-15', adults: 2, children: 1,
    interests: ['culture', 'nature'], accessibility_needs: ['low_steps'], top_k: 5,
    travel_purpose: 'family', dates_fixed: true,
    want_to_visit: ['Temple of the Tooth', 'Peradeniya Gardens'],
    budget_lkr: { min: 5000, max: 25000 }, budget_total_lkr: 90000,
  });
});

test('validates C3 trip window at 14 days and rejects invalid or longer dates', () => {
  assert.equal(validateTripWindow('2027-01-01', '2027-01-15'), 14);
  assert.throws(() => validateTripWindow('2027-01-01', '2027-01-16'), /1 to 14 days/);
  assert.throws(() => validateTripWindow('2027-02-30', '2027-03-02'), /valid calendar dates/);
  assert.throws(() => validateTripWindow('2027-01-03', '2027-01-01'), /Check-out must be after check-in/);
});

test('rejects inverted budgets and out-of-range recommendation counts', () => {
  const base = { destination: 'Kandy', check_in: '2027-01-01', check_out: '2027-01-02', adults: '2', children: '0', top_k: '5' };
  assert.throws(() => buildRecommendationRequest({ ...base, budget_min: '20000', budget_max: '10000' }), /cannot exceed/);
  assert.throws(() => buildRecommendationRequest({ ...base, top_k: '51' }), /between 1 and 50/);
});

test('sends C2 request to the proxied endpoint and accepts multiple hotels', async () => {
  let called;
  const actual = await requestHotelRecommendations({ destination: 'Kandy' }, {
    fetchImpl: async (...args) => { called = args; return jsonResponse(validResponse); },
  });

  assert.equal(called[0], '/c2-api/recommendations');
  assert.equal(called[1].method, 'POST');
  assert.deepEqual(JSON.parse(called[1].body), { destination: 'Kandy' });
  assert.equal(actual.for_c3.recommended_hotels.length, 2);
});

test('accepts a valid response with an empty recommendation list', async () => {
  const empty = { ranked_hotels: [], for_c3: { ...validHandoff, recommended_hotels: [] } };
  assert.deepEqual(await requestHotelRecommendations({}, { fetchImpl: async () => jsonResponse(empty) }), empty);
});

test('surfaces C2 validation and unavailable-service errors', async () => {
  await assert.rejects(
    requestHotelRecommendations({}, { fetchImpl: async () => jsonResponse({ detail: [{ loc: ['body', 'destination'], msg: 'Field required' }] }, 422) }),
    (error) => error instanceof C2ApiError && error.status === 422 && /destination: Field required/.test(error.message),
  );
  await assert.rejects(
    requestHotelRecommendations({}, { fetchImpl: async () => jsonResponse({ detail: 'hotel dataset missing' }, 503) }),
    (error) => error instanceof C2ApiError && error.status === 503 && /hotel dataset missing/.test(error.message),
  );
});

test('surfaces C2 network and timeout errors', async () => {
  await assert.rejects(
    requestHotelRecommendations({}, { fetchImpl: async () => { throw new Error('offline'); } }),
    /Could not reach Component 2/,
  );
  const slowFetch = (_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
  });
  await assert.rejects(requestHotelRecommendations({}, { fetchImpl: slowFetch, timeoutMs: 5 }), /timed out/);
});

test('rejects malformed C2 JSON payloads and handoffs', () => {
  assert.throws(() => validateC2RecommendationResponse({ ranked_hotels: [], for_c3: {} }), /invalid C3 handoff/);
  assert.throws(() => validateC2RecommendationResponse({ ranked_hotels: [null], for_c3: validHandoff }), /unexpected response/);
  assert.throws(() => validateC2RecommendationResponse({ ranked_hotels: [], for_c3: { ...validHandoff, recommended_hotels: [null] } }), /invalid C3 handoff/);
});

test('makes only uniquely identified supported hotels with coordinates selectable', () => {
  const hotels = validHandoff.recommended_hotels;
  assert.equal(hotelSelectionIssue(hotels[0], hotels), null);
  assert.match(hotelSelectionIssue({ ...hotels[0], latitude: null }, hotels), /valid hotel coordinates/);
  assert.match(hotelSelectionIssue({ ...hotels[0], town: 'Matara' }, hotels), /cannot currently plan from this town/);
  const ambiguous = [hotels[0], { ...hotels[1], hotel_id: hotels[0].hotel_id }];
  assert.match(hotelSelectionIssue(ambiguous[0], ambiguous), /ambiguous/);
});

test('requires explicit selection and preserves the original C2 handoff in the C3 request', () => {
  assert.throws(() => buildC3PlanningPayload(validHandoff, null, validHandoff.recommended_hotels), /Select an available/);
  const payload = buildC3PlanningPayload(validHandoff, 'kandy-hotel-2', validHandoff.recommended_hotels);
  assert.strictEqual(payload.for_c3, validHandoff);
  assert.equal(payload.selected_hotel_id, 'kandy-hotel-2');
});

test('request gate marks older async responses stale', () => {
  const gate = createLatestRequestGate();
  const oldRequest = gate.start();
  const currentRequest = gate.start();
  assert.equal(gate.isCurrent(oldRequest), false);
  assert.equal(gate.isCurrent(currentRequest), true);
  gate.invalidate();
  assert.equal(gate.isCurrent(currentRequest), false);
});

test('proxies strip the C2 and C3 frontend prefixes and use the documented defaults', async () => {
  const loaded = await loadConfigFromFile({ command: 'serve', mode: 'test' }, resolve('vite.config.js'), process.cwd());
  const proxy = loaded.config.server.proxy;
  assert.equal(proxy['/c2-api'].target, 'http://127.0.0.1:8002');
  assert.equal(proxy['/api'].target, 'http://127.0.0.1:8003');
  assert.equal(proxy['/c2-api'].rewrite('/c2-api/recommendations'), '/recommendations');
  assert.equal(proxy['/api'].rewrite('/api/plan-itinerary'), '/plan-itinerary');
});

test('does not display a C3 itinerary if its selected hotel differs from the chosen C2 hotel', () => {
  const response = { hotel: { hotel_id: 'kandy-hotel-1' }, days: [] };
  assert.strictEqual(verifyC3Hotel(response, 'kandy-hotel-1'), response);
  assert.throws(() => verifyC3Hotel(response, 'kandy-hotel-2'), /different hotel/);
});

test('keeps demo scenarios available with explicit hotel selection', () => {
  assert.ok(DEMO_SCENARIOS.length > 0);
  const scenario = DEMO_SCENARIOS[0];
  const hotelId = scenario.for_c3.recommended_hotels[0].hotel_id;
  const payload = createScenarioRequest(scenario, hotelId);
  assert.strictEqual(payload.for_c3, scenario.for_c3);
  assert.equal(payload.selected_hotel_id, hotelId);
  assert.throws(() => createScenarioRequest(scenario, 'not-recommended'), /Select a recommended hotel/);
});

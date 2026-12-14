const C2_RECOMMENDATIONS_PATH = '/c2-api/recommendations';
const C2_REQUEST_TIMEOUT_MS = 30_000;

export class C2ApiError extends Error {
  constructor(message, status = null) {
    super(message);
    this.name = 'C2ApiError';
    this.status = status;
  }
}

const isRecord = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

function validationMessage(detail) {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const issues = detail.map((issue) => {
      const location = Array.isArray(issue?.loc) ? issue.loc.slice(1).join('.') : '';
      return [location, issue?.msg].filter(Boolean).join(': ');
    }).filter(Boolean);
    if (issues.length) return issues.join('; ');
  }
  return 'Component 2 rejected the trip preferences.';
}

export function validateTripWindow(checkIn, checkOut) {
  const isoDate = /^\d{4}-\d{2}-\d{2}$/;
  if (!isoDate.test(checkIn || '') || !isoDate.test(checkOut || '')) {
    throw new Error('Enter valid check-in and check-out dates.');
  }
  const start = Date.parse(`${checkIn}T00:00:00Z`);
  const end = Date.parse(`${checkOut}T00:00:00Z`);
  if (!Number.isFinite(start) || !Number.isFinite(end) || new Date(start).toISOString().slice(0, 10) !== checkIn
      || new Date(end).toISOString().slice(0, 10) !== checkOut) {
    throw new Error('Enter valid calendar dates.');
  }
  const days = (end - start) / 86_400_000;
  if (!Number.isInteger(days) || days < 1) {
    throw new Error('Check-out must be after check-in.');
  }
  if (days > 14) {
    throw new Error('C3 supports trips of 1 to 14 days. Choose a shorter date range.');
  }
  return days;
}

function optionalNumber(value, label) {
  if (value === '' || value === null || value === undefined) return undefined;
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) throw new Error(`${label} must be a non-negative number.`);
  return number;
}

export function buildRecommendationRequest(form) {
  const destination = String(form.destination || '').trim();
  if (!destination) throw new Error('Enter a destination.');
  validateTripWindow(form.check_in, form.check_out);

  const adults = Number(form.adults);
  const children = Number(form.children);
  const topK = Number(form.top_k);
  if (!Number.isInteger(adults) || adults < 1) throw new Error('At least one adult is required.');
  if (!Number.isInteger(children) || children < 0) throw new Error('Children must be a non-negative whole number.');
  if (!Number.isInteger(topK) || topK < 1 || topK > 50) throw new Error('Recommendation count must be between 1 and 50.');

  const budget = {};
  const minimum = optionalNumber(form.budget_min, 'Minimum nightly budget');
  const maximum = optionalNumber(form.budget_max, 'Maximum nightly budget');
  if (minimum !== undefined) budget.min = minimum;
  if (maximum !== undefined) budget.max = maximum;
  if (minimum !== undefined && maximum !== undefined && minimum > maximum) {
    throw new Error('Minimum nightly budget cannot exceed the maximum.');
  }

  const request = {
    destination,
    check_in: form.check_in,
    check_out: form.check_out,
    adults,
    children,
    interests: [...(form.interests || [])],
    accessibility_needs: [...(form.accessibility_needs || [])],
    top_k: topK,
    travel_purpose: form.travel_purpose || undefined,
    dates_fixed: Boolean(form.dates_fixed),
    want_to_visit: String(form.want_to_visit || '').split(/\r?\n/).map((place) => place.trim()).filter(Boolean),
  };
  if (Object.keys(budget).length) request.budget_lkr = budget;
  const totalBudget = optionalNumber(form.budget_total_lkr, 'Total trip budget');
  if (totalBudget !== undefined) request.budget_total_lkr = totalBudget;
  return request;
}

export function validateC2RecommendationResponse(data) {
  if (!isRecord(data) || !Array.isArray(data.ranked_hotels)
      || data.ranked_hotels.some((hotel) => !isRecord(hotel)) || !isRecord(data.for_c3)) {
    throw new C2ApiError('Component 2 returned an unexpected response.');
  }
  const handoff = data.for_c3;
  if (!isRecord(handoff.trip) || !Array.isArray(handoff.interests)
      || !isRecord(handoff.health) || !Array.isArray(handoff.recommended_hotels)
      || handoff.recommended_hotels.some((hotel) => !isRecord(hotel))) {
    throw new C2ApiError('Component 2 returned an invalid C3 handoff.');
  }
  return data;
}

export async function requestHotelRecommendations(
  request,
  { fetchImpl = globalThis.fetch, timeoutMs = C2_REQUEST_TIMEOUT_MS } = {},
) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  let body;
  try {
    response = await fetchImpl(C2_RECOMMENDATIONS_PATH, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      signal: controller.signal,
    });
    try {
      body = await response.json();
    } catch {
      throw new C2ApiError('Component 2 returned a response that was not valid JSON.', response.status);
    }
  } catch (error) {
    if (error instanceof C2ApiError) throw error;
    if (controller.signal.aborted) {
      throw new C2ApiError('The Component 2 request timed out. Check that C2 is running and try again.');
    }
    throw new C2ApiError('Could not reach Component 2. Check that C2 is running and try again.');
  } finally {
    clearTimeout(timeout);
  }

  if (!response.ok) {
    const message = validationMessage(body?.detail ?? body?.hint);
    if (response.status === 422) throw new C2ApiError(`Check the trip details: ${message}`, 422);
    if (response.status === 503) throw new C2ApiError(`Component 2 is unavailable: ${message}`, 503);
    throw new C2ApiError(`Component 2 request failed (HTTP ${response.status}): ${message}`, response.status);
  }
  return validateC2RecommendationResponse(body);
}

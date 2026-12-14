import { useState } from 'react';
import { buildRecommendationRequest } from '../api/c2.js';

const INTERESTS = [
  ['beach', 'Beach'], ['culture', 'Culture'], ['nature', 'Nature'], ['wildlife', 'Wildlife'],
  ['religious', 'Religious sites'], ['surfing', 'Surfing'], ['hiking', 'Hiking'],
  ['tea_country', 'Tea country'], ['nightlife', 'Nightlife'], ['food', 'Food'],
];
const ACCESSIBILITY = [
  ['wheelchair_access', 'Wheelchair access'], ['low_steps', 'Fewer stairs'], ['near_hospital', 'Near a hospital'],
];

const initialForm = {
  destination: '', check_in: '', check_out: '', adults: '2', children: '0',
  budget_min: '', budget_max: '', budget_total_lkr: '', travel_purpose: '',
  top_k: '5', interests: [], accessibility_needs: [], want_to_visit: '', dates_fixed: false,
};

function toggleValue(values, value, checked) {
  return checked ? [...values, value] : values.filter((item) => item !== value);
}

export default function TripPreferencesForm({ loading, error, onSearch, onPreferencesChange }) {
  const [form, setForm] = useState(initialForm);
  const [validationError, setValidationError] = useState('');

  function update(event) {
    const { name, value, checked, type } = event.target;
    onPreferencesChange();
    setForm((current) => ({ ...current, [name]: type === 'checkbox' ? checked : value }));
  }

  function toggleList(event, name) {
    const { value, checked } = event.target;
    onPreferencesChange();
    setForm((current) => ({ ...current, [name]: toggleValue(current[name], value, checked) }));
  }

  function submit(event) {
    event.preventDefault();
    setValidationError('');
    try {
      onSearch(buildRecommendationRequest(form));
    } catch (failure) {
      setValidationError(failure.message || 'Check the trip details and try again.');
    }
  }

  return (
    <form className="live-trip-form" onSubmit={submit}>
      <div className="control-heading">
        <span className="eyebrow">01 / TRIP PREFERENCES</span>
        <h2>Find a hotel for your trip</h2>
        <p>Component 2 will rank hotels using your trip details and preferences.</p>
      </div>

      <fieldset className="trip-form-fields" disabled={loading}>
        <label className="trip-field trip-field-wide">
          <span>Destination <b aria-hidden="true">*</b></span>
          <input name="destination" value={form.destination} onChange={update} autoComplete="address-level2" required placeholder="e.g. Kandy" />
        </label>

        <div className="trip-field-pair">
          <label className="trip-field"><span>Check in <b aria-hidden="true">*</b></span>
            <input type="date" name="check_in" value={form.check_in} onChange={update} required /></label>
          <label className="trip-field"><span>Check out <b aria-hidden="true">*</b></span>
            <input type="date" name="check_out" value={form.check_out} onChange={update} min={form.check_in || undefined} required /></label>
        </div>
        <p className="form-hint trip-field-wide">C3 supports itineraries of 1–14 days.</p>

        <div className="trip-field-pair">
          <label className="trip-field"><span>Adults</span>
            <input type="number" name="adults" value={form.adults} onChange={update} min="1" max="30" required /></label>
          <label className="trip-field"><span>Children</span>
            <input type="number" name="children" value={form.children} onChange={update} min="0" max="30" /></label>
        </div>

        <div className="trip-field-pair">
          <label className="trip-field"><span>Minimum per night (LKR)</span>
            <input type="number" name="budget_min" value={form.budget_min} onChange={update} min="0" step="100" placeholder="Optional" /></label>
          <label className="trip-field"><span>Maximum per night (LKR)</span>
            <input type="number" name="budget_max" value={form.budget_max} onChange={update} min="0" step="100" placeholder="Optional" /></label>
        </div>
        <label className="trip-field trip-field-wide"><span>Total trip budget (LKR)</span>
          <input type="number" name="budget_total_lkr" value={form.budget_total_lkr} onChange={update} min="0" step="500" placeholder="Optional" /></label>

        <label className="trip-field trip-field-wide"><span>Travel purpose</span>
          <select name="travel_purpose" value={form.travel_purpose} onChange={update}>
            <option value="">Choose if relevant</option>
            <option value="solo">Solo</option><option value="couple">Couple</option>
            <option value="honeymoon">Honeymoon</option><option value="family">Family</option>
            <option value="friends">Friends</option><option value="business">Business</option>
          </select></label>

        <fieldset className="trip-choice-group trip-field-wide">
          <legend>Interests</legend>
          <div className="trip-choice-grid">
            {INTERESTS.map(([value, label]) => <label className="trip-choice" key={value}>
              <input type="checkbox" value={value} checked={form.interests.includes(value)} onChange={(event) => toggleList(event, 'interests')} />
              <span>{label}</span>
            </label>)}
          </div>
        </fieldset>

        <fieldset className="trip-choice-group trip-field-wide">
          <legend>Accessibility needs</legend>
          <div className="trip-choice-grid">
            {ACCESSIBILITY.map(([value, label]) => <label className="trip-choice" key={value}>
              <input type="checkbox" value={value} checked={form.accessibility_needs.includes(value)} onChange={(event) => toggleList(event, 'accessibility_needs')} />
              <span>{label}</span>
            </label>)}
          </div>
        </fieldset>

        <label className="trip-field trip-field-wide"><span>Places you want to visit</span>
          <textarea name="want_to_visit" value={form.want_to_visit} onChange={update} rows="2" placeholder="One place per line (optional)" /></label>
        <label className="trip-choice trip-fixed-dates">
          <input type="checkbox" name="dates_fixed" checked={form.dates_fixed} onChange={update} />
          <span>My dates are fixed</span>
        </label>
        <label className="trip-field trip-field-wide"><span>Hotels to recommend</span>
          <select name="top_k" value={form.top_k} onChange={update}>
            {[3, 5, 8, 10, 15, 20].map((count) => <option key={count} value={count}>{count} hotels</option>)}
          </select></label>
      </fieldset>

      {validationError && <p className="inline-error" role="alert">{validationError}</p>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      <button className="generate-button" type="submit" disabled={loading}>
        {loading ? 'Finding hotel recommendations…' : 'Get Hotel Recommendations'}
        <span aria-hidden="true">{loading ? '· · ·' : '↗'}</span>
      </button>
      {loading && <p className="form-hint" role="status">Waiting for Component 2…</p>}
    </form>
  );
}

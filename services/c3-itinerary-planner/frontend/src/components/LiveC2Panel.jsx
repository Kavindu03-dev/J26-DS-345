import HotelRecommendations from './HotelRecommendations.jsx';
import TripPreferencesForm from './TripPreferencesForm.jsx';

export default function LiveC2Panel({
  loading, error, recommendations, selectedHotel, selectedHotelId, planLoading,
  onSearch, onPreferencesChange, onSelectHotel, onGenerate,
}) {
  const handoff = recommendations?.for_c3;
  const hotels = handoff?.recommended_hotels ?? [];
  const trip = handoff?.trip;
  const interests = handoff?.interests ?? [];

  return <aside className="control-panel card conversation-panel live-panel" aria-label="Live Component 2 recommendations">
    <TripPreferencesForm loading={loading || planLoading} error={error} onSearch={onSearch} onPreferencesChange={onPreferencesChange} />
    {recommendations && <HotelRecommendations
      hotels={hotels}
      rankedHotels={recommendations.ranked_hotels}
      selectedHotelId={selectedHotelId}
      disabled={planLoading}
      onSelect={onSelectHotel}
    />}
    {selectedHotel && <section className="planning-context" aria-labelledby="live-planning-context">
      <span className="eyebrow">02 / COMPONENT 3 PLANNING</span>
      <h3 id="live-planning-context">Selected C2 hotel</h3>
      <p className="selected-hotel-name">{selectedHotel.name}</p>
      <p className="context-intro">C3 will use this hotel’s returned coordinates as the route starting point.</p>
      <dl className="input-facts">
        <div><dt>Dates</dt><dd>{trip?.check_in || '—'} – {trip?.check_out || '—'}</dd></div>
        <div><dt>Nights</dt><dd>{trip?.nights ?? 'Not supplied'}</dd></div>
        <div><dt>Party</dt><dd>{trip?.adults ?? '—'} adults · {trip?.children ?? '—'} children</dd></div>
      </dl>
      {!!interests.length && <div className="interest-chips">{interests.map((interest) => <span key={interest}>{interest.replaceAll('_', ' ')}</span>)}</div>}
      <p className="planning-defaults"><strong>C3 defaults:</strong> Driving | 09:00–18:00</p>
      <p className="medical-context">C2 health preferences are not used to activate C3 medical optimization.</p>
      <button className="generate-button" type="button" disabled={planLoading || loading} onClick={onGenerate}>
        {planLoading ? 'Generating itinerary…' : 'Generate Optimized Itinerary'}
        <span aria-hidden="true">{planLoading ? '· · ·' : '↗'}</span>
      </button>
    </section>}
    {!selectedHotel && recommendations && hotels.length > 0 && <p className="selection-prompt">Select an available hotel above. C3 will not choose one automatically.</p>}
  </aside>;
}

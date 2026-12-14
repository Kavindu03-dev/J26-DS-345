import { hotelSelectionIssue } from '../lib/c2C3Integration.js';

const money = (value) => typeof value === 'number' && Number.isFinite(value)
  ? `LKR ${value.toLocaleString('en-US')}` : 'Not supplied';

export default function HotelRecommendations({ hotels, rankedHotels, selectedHotelId, disabled, onSelect }) {
  const rankedById = new Map(rankedHotels.map((hotel) => [hotel.hotel_id, hotel]));
  if (!hotels.length) {
    return <section className="hotel-recommendations" aria-live="polite">
      <h3>Component 2 Recommendations</h3>
      <p className="muted">Component 2 returned no hotels for these preferences. Adjust the trip details and search again.</p>
    </section>;
  }

  return <section className="hotel-recommendations" aria-labelledby="live-hotels-heading">
    <div className="recommendation-heading">
      <div><span className="eyebrow">COMPONENT 2</span><h3 id="live-hotels-heading">Recommended hotels</h3></div>
      <span className="count-badge">{hotels.length}</span>
    </div>
    {hotels.map((hotel, index) => {
      const reason = hotelSelectionIssue(hotel, hotels);
      const isSelected = hotel.hotel_id === selectedHotelId;
      const ranked = rankedById.get(hotel.hotel_id);
      return <article className={`hotel-choice ${isSelected ? 'selected' : ''} ${reason ? 'unavailable' : ''}`} key={`${hotel.hotel_id || 'invalid'}-${index}`}>
        {typeof hotel.photo_url === 'string' && hotel.photo_url.trim() && <img className="hotel-photo" src={hotel.photo_url} alt={`Exterior or room at ${hotel.name || 'recommended hotel'}`} loading="lazy" />}
        <div className="live-hotel-heading"><span className="hotel-rank">#{hotel.rank ?? ranked?.rank ?? index + 1}</span>
          <h4>{hotel.name || 'Hotel name unavailable'}</h4></div>
        <p className="hotel-town">{hotel.town || hotel.stay_in || 'Town unavailable'}{hotel.price_label ? ` · ${hotel.price_label}` : ''}</p>
        <dl className="hotel-prices">
          <div><dt>Price / night</dt><dd>{money(hotel.price_per_night_lkr)}</dd></div>
          <div><dt>Total stay</dt><dd>{money(hotel.total_hotel_cost_lkr)}</dd></div>
          {typeof hotel.budget_left_lkr === 'number' && <div><dt>Budget left</dt><dd>{money(hotel.budget_left_lkr)}</dd></div>}
          {hotel.book_on && <div><dt>Booking option</dt><dd>{hotel.book_on}</dd></div>}
        </dl>
        {ranked?.explanation && <p className="recommendation-explanation">{ranked.explanation}</p>}
        {typeof hotel.nearest_hospital_km === 'number' && <p className="form-hint">Nearest hospital: {hotel.nearest_hospital_km.toFixed(1)} km (C2 distance)</p>}
        {hotel.booking_url && <a className="hotel-booking-link" href={hotel.booking_url} target="_blank" rel="noreferrer">View booking option</a>}
        {reason ? <p className="hotel-unavailable-reason" role="note">Cannot plan from this hotel: {reason}</p> : <button type="button" className="select-hotel" aria-pressed={isSelected} disabled={disabled} onClick={() => onSelect(hotel.hotel_id)}>
          {isSelected ? 'Selected Hotel' : 'Select this hotel'}
        </button>}
      </article>;
    })}
  </section>;
}

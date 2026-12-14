const SUPPORTED_TOWNS = new Set(['ella', 'kandy', 'colombo', 'galle', 'galle fort']);

export function hotelSelectionIssue(hotel, recommendations) {
  if (!hotel || typeof hotel !== 'object' || Array.isArray(hotel)) return 'Hotel details are unavailable.';
  if (typeof hotel.hotel_id !== 'string' || !hotel.hotel_id.trim()) return 'This recommendation has no usable hotel ID.';
  const idMatches = recommendations.filter((candidate) => candidate?.hotel_id === hotel.hotel_id).length;
  if (idMatches !== 1) return 'This hotel ID appears more than once, so the selection is ambiguous.';
  if (typeof hotel.name !== 'string' || !hotel.name.trim()) return 'This recommendation has no hotel name.';
  if (typeof hotel.latitude !== 'number' || !Number.isFinite(hotel.latitude) || hotel.latitude < -90 || hotel.latitude > 90
      || typeof hotel.longitude !== 'number' || !Number.isFinite(hotel.longitude)
      || hotel.longitude < -180 || hotel.longitude > 180) {
    return 'C3 needs valid hotel coordinates to build the route.';
  }
  const town = hotel.town || hotel.stay_in;
  if (typeof town !== 'string' || !SUPPORTED_TOWNS.has(town.trim().toLowerCase().replace(/\s+/g, ' '))) {
    return 'C3 cannot currently plan from this town. Supported areas are Ella, Kandy, Colombo and Galle.';
  }
  return null;
}

export function buildC3PlanningPayload(handoff, selectedHotelId, recommendations) {
  const selected = recommendations.find((hotel) => hotel?.hotel_id === selectedHotelId);
  if (!selected || hotelSelectionIssue(selected, recommendations)) {
    throw new Error('Select an available recommended hotel before generating an itinerary.');
  }
  return { for_c3: handoff, selected_hotel_id: selectedHotelId };
}

export function verifyC3Hotel(response, selectedHotelId) {
  if (response?.hotel?.hotel_id !== selectedHotelId) {
    throw new Error('C3 returned an itinerary for a different hotel. Please request it again.');
  }
  return response;
}

export function createLatestRequestGate() {
  let latestRequest = 0;
  return {
    start() {
      latestRequest += 1;
      return latestRequest;
    },
    invalidate() {
      latestRequest += 1;
    },
    isCurrent(requestId) {
      return requestId === latestRequest;
    },
  };
}

"""Classify a structured trip request without making route-feasibility claims."""

from dataclasses import dataclass


@dataclass(frozen=True)
class JourneyDecision:
    journey_type: str | None
    clarification_required: bool
    reason: str


def determine_journey_type(request) -> JourneyDecision:
    """Use explicit trip intent and accommodation semantics, not city-distance heuristics."""
    explicit = getattr(request, "journey_type", None)
    days = request.trip.duration_days
    start = request.locations.starting_location
    end = request.locations.final_destination
    destinations = request.locations.requested_destinations
    prefs = request.journey_preferences

    if prefs.same_hotel is True and (prefs.allow_intermediate_overnight is True or prefs.accommodation_locations_flexible is True):
        return JourneyDecision(None, True, "same_hotel=true conflicts with flexible or intermediate overnight accommodation.")
    if prefs.same_hotel is False and prefs.accommodation_locations_flexible is False:
        return JourneyDecision(None, True, "same_hotel=false conflicts with accommodation_locations_flexible=false.")

    if explicit:
        if explicit == "fixed_base_multi_day" and start and end and start.name.casefold() != end.name.casefold():
            return JourneyDecision(None, True, "Explicit fixed-base journey conflicts with different start and final locations.")
        if explicit == "fixed_base_multi_day" and (prefs.same_hotel is False or prefs.allow_intermediate_overnight is True or prefs.accommodation_locations_flexible is True):
            return JourneyDecision(None, True, "Explicit fixed-base journey conflicts with flexible or changing accommodation preferences.")
        if explicit == "multi_destination" and prefs.same_hotel is True:
            return JourneyDecision(None, True, "Explicit multi-destination journey conflicts with same_hotel=true.")
        if explicit == "single_day" and prefs.allow_intermediate_overnight is True:
            return JourneyDecision(None, True, "single_day conflicts with allow_intermediate_overnight=true.")
        if explicit == "single_day" and start is None and end is None and not destinations:
            return JourneyDecision(None, True, "Provide a starting location, final destination, or requested destination for the single-day trip.")
        if explicit == "single_day" and days != 1:
            return JourneyDecision(None, True, "journey_type single_day conflicts with duration_days.")
        if explicit == "fixed_base_multi_day" and days < 2:
            return JourneyDecision(None, True, "fixed_base_multi_day requires at least two trip days.")
        if explicit == "multi_destination" and not destinations and not end:
            return JourneyDecision(None, True, "multi_destination requires a final destination or requested destinations.")
        if explicit == "single_day":
            return JourneyDecision(explicit, False, "Explicit single-day request.")
        if explicit == "fixed_base_multi_day":
            return JourneyDecision(explicit, False, "Explicit fixed-base request.")
        if explicit == "multi_destination":
            return JourneyDecision(explicit, False, "Explicit multi-destination request.")

    if days == 1:
        if start is None and end is None and not destinations:
            return JourneyDecision(None, True, "Provide a starting location, final destination, or requested destination.")
        if prefs.return_to_start is True and start is None:
            return JourneyDecision(None, True, "A starting location is required for a return-to-start single-day trip.")
        return JourneyDecision("single_day", False, "One trip day.")

    if prefs.same_hotel is True or prefs.accommodation_locations_flexible is False:
        return JourneyDecision("fixed_base_multi_day", False, "Accommodation preference specifies a fixed base.")

    if len(destinations) > 1:
        return JourneyDecision("multi_destination", False, "Multiple trip destinations were requested.")

    if prefs.allow_intermediate_overnight is True or prefs.accommodation_locations_flexible is True:
        if len(destinations) >= 2 or (start and end and start.name.casefold() != end.name.casefold()):
            return JourneyDecision("multi_destination", False, "Multiple locations and flexible/intermediate accommodation are requested.")
        return JourneyDecision(None, True, "Flexible accommodation is requested, but a route destination or overnight plan is missing.")

    if start and end and start.name.casefold() != end.name.casefold():
        return JourneyDecision("multi_destination", False, "Starting location and final destination differ.")
    if start is None and end is None and not destinations:
        return JourneyDecision(None, True, "Provide a starting location, final destination, or requested destination.")
    if prefs.return_to_start is True:
        return JourneyDecision("fixed_base_multi_day", False, "Return-to-start multi-day trip with no request to change base.")
    return JourneyDecision(None, True, "For a multi-day trip, specify a fixed hotel/base or indicate flexible overnight accommodation.")

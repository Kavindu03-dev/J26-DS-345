"""Versioned structured request contract for Component 4 to Component 3."""

from datetime import date, time
import math
import os
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Coordinates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(strict=True, ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(strict=True, ge=-180, le=180, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_coordinates(cls, value):
        if isinstance(value, dict) and any(type(value.get(key)) is bool for key in ("latitude", "longitude")):
            raise ValueError("coordinates must be numeric, not boolean.")
        return value


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    coordinates: Coordinates | None = None


class TripDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration_days: int = Field(strict=True, ge=1, le=14)
    accommodation_nights: int | None = Field(default=None, strict=True, ge=0, le=14)
    start_date: date | None = None
    end_date: date | None = None
    party_size: int | None = Field(default=None, strict=True, ge=1, le=100)
    travel_style: str | None = Field(default=None, min_length=1, max_length=80)
    total_budget: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")

    @model_validator(mode="after")
    def dates_and_duration(self):
        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("start_date and end_date must be supplied together.")
        if self.start_date is not None:
            if self.end_date <= self.start_date:
                raise ValueError("end_date must be later than start_date.")
            if (self.end_date - self.start_date).days != self.duration_days:
                raise ValueError("duration_days must equal the date difference; accommodation nights are separate.")
        if self.accommodation_nights is not None and self.accommodation_nights > self.duration_days:
            raise ValueError("accommodation_nights cannot exceed duration_days.")
        if self.currency is not None:
            self.currency = self.currency.upper()
        return self


class Locations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starting_location: Location | None = None
    final_destination: Location | None = None
    requested_destinations: list[Location] = Field(default_factory=list, max_length=30)
    must_visit_attractions: list[str] = Field(default_factory=list, max_length=50)
    flexible_visiting_order: bool = True


class TouristPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attraction_interests: list[str] = Field(default_factory=list, max_length=30)
    attraction_categories: dict[str, float] = Field(default_factory=dict)
    restaurant_cuisines: dict[str, float] = Field(default_factory=dict)
    dietary_requirements: list[str] = Field(default_factory=list, max_length=30)
    meal_budget: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def scores(self):
        for label, scores in (("attraction_categories", self.attraction_categories), ("restaurant_cuisines", self.restaurant_cuisines)):
            if any(not key.strip() or not 1 <= score <= 5 for key, score in scores.items()):
                raise ValueError(f"{label} keys must be non-empty and scores must be from 1 to 5.")
        return self


class TravelConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily_start_time: time = time(9, 0)
    daily_end_time: time = time(18, 0)
    max_daily_driving_minutes: int | None = Field(default=None, strict=True, gt=0, le=1440)
    transportation_mode: str = "driving"
    accessibility_requirements: list[str] = Field(default_factory=list, max_length=30)
    require_verified_opening_hours: bool = False

    @model_validator(mode="after")
    def time_window(self):
        if self.daily_start_time.utcoffset() is not None or self.daily_end_time.utcoffset() is not None:
            raise ValueError("daily time windows must be local times without a timezone offset.")
        if self.daily_end_time <= self.daily_start_time:
            raise ValueError("daily_end_time must be later than daily_start_time on the same day.")
        window = (self.daily_end_time.hour * 60 + self.daily_end_time.minute
                  - self.daily_start_time.hour * 60 - self.daily_start_time.minute)
        if self.max_daily_driving_minutes is not None and self.max_daily_driving_minutes > window:
            raise ValueError("max_daily_driving_minutes cannot exceed the daily time window.")
        return self


class JourneyPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    return_to_start: bool | None = None
    same_hotel: bool | None = None
    allow_intermediate_overnight: bool | None = None
    accommodation_locations_flexible: bool | None = None
    accommodation_preferences: dict[str, str | bool | int | float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def preference_values(self):
        for key, value in self.accommodation_preferences.items():
            if not key.strip() or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError("accommodation_preferences require non-empty keys and finite scalar values.")
        return self


class RecommendedHotel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    hotel_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    town: str = Field(min_length=1)
    latitude: float = Field(strict=True, ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(strict=True, ge=-180, le=180, allow_inf_nan=False)
    price_per_night: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)
    total_accommodation_cost: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)
    accessibility_information: list[str] = Field(default_factory=list)
    nearest_hospital_km: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)
    nearest_hospital_minutes: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_coordinates(cls, value):
        if isinstance(value, dict) and any(type(value.get(key)) is bool for key in ("latitude", "longitude")):
            raise ValueError("hotel coordinates must be numeric, not boolean.")
        return value


class HotelInformation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    recommended_hotels: list[RecommendedHotel] = Field(default_factory=list, max_length=100)
    selected_hotel_id: str | None = None

    @model_validator(mode="after")
    def selection(self):
        ids = [h.hotel_id for h in self.recommended_hotels]
        if len(ids) != len(set(ids)):
            raise ValueError("recommended hotel IDs must be unique.")
        if self.selected_hotel_id is not None and self.selected_hotel_id not in ids:
            raise ValueError("selected_hotel_id must identify one of the recommended hotels.")
        return self


class HealthPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent_given: bool = False
    medical_requirements: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def consent(self):
        if self.medical_requirements and not self.consent_given:
            raise ValueError("medical_requirements require explicit health consent.")
        return self


class StructuredItineraryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    journey_type: Literal["single_day", "fixed_base_multi_day", "multi_destination"] | None = None
    trip: TripDetails
    locations: Locations = Field(default_factory=Locations)
    preferences: TouristPreferences = Field(default_factory=TouristPreferences)
    constraints: TravelConstraints = Field(default_factory=TravelConstraints)
    journey_preferences: JourneyPreferences = Field(default_factory=JourneyPreferences)
    hotel: HotelInformation = Field(default_factory=HotelInformation)
    health: HealthPreferences = Field(default_factory=HealthPreferences)

    @model_validator(mode="after")
    def requirements(self):
        if self.constraints.transportation_mode.strip().lower() != "driving":
            raise ValueError("Only driving transportation_mode is currently supported.")
        if self.preferences.meal_budget is not None and self.trip.currency != "LKR":
            raise ValueError("meal_budget requires currency=LKR; currency conversion is unsupported.")
        return self


class ConfirmedAccommodation(BaseModel):
    """One explicitly selected C2 hotel attached to one stable OSM overnight requirement."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    overnight_requirement_id: str = Field(min_length=1, max_length=200)
    day_number: int = Field(strict=True, ge=1, le=14)
    place_osm_id: str = Field(min_length=1, max_length=80)
    requested_town: str = Field(min_length=1, max_length=160)
    recommendation_source: Literal["component_2", "fixture"]
    c2_handoff: dict = Field(min_length=1)
    c2_hotel_details: dict | None = None
    check_in_date: date | None = None
    check_out_date: date | None = None
    selected_hotel_id: str = Field(min_length=1, max_length=200)
    selected_hotel_name: str = Field(min_length=1, max_length=300)
    hotel_town: str = Field(min_length=1, max_length=160)
    hotel_latitude: float = Field(strict=True, ge=-90, le=90, allow_inf_nan=False)
    hotel_longitude: float = Field(strict=True, ge=-180, le=180, allow_inf_nan=False)
    price_per_night: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)
    total_accommodation_cost: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    accessibility_information: list[str] = Field(default_factory=list, max_length=50)
    nearest_hospital_name: str | None = Field(default=None, max_length=200)
    nearest_hospital_km: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)
    nearest_hospital_minutes: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_coordinates(cls, value):
        if isinstance(value, dict) and any(type(value.get(key)) is bool for key in ("hotel_latitude", "hotel_longitude")):
            raise ValueError("hotel coordinates must be numeric, not boolean.")
        return value

    @model_validator(mode="after")
    def dates(self):
        if (self.check_in_date is None) != (self.check_out_date is None):
            raise ValueError("check_in_date and check_out_date must be supplied together.")
        if self.check_in_date is not None and self.check_out_date <= self.check_in_date:
            raise ValueError("check_out_date must be after check_in_date.")
        if self.currency is not None:
            self.currency = self.currency.upper()
        return self


class AccommodationConfirmationRequest(BaseModel):
    """Stateless confirmation envelope. The server regenerates and verifies the provisional chain."""
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.1"] = "1.1"
    original_journey_request: StructuredItineraryRequest
    provisional_plan_id: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    overnight_requirement_ids: list[str] = Field(min_length=1, max_length=13)
    selected_accommodations: list[ConfirmedAccommodation] = Field(min_length=1, max_length=13)

    @model_validator(mode="after")
    def duplicate_ids(self):
        ids = [item.overnight_requirement_id for item in self.selected_accommodations]
        if len(ids) != len(set(ids)):
            raise ValueError("selected accommodation overnight identifiers must be unique.")
        if len(self.overnight_requirement_ids) != len(set(self.overnight_requirement_ids)):
            raise ValueError("provisional overnight requirement identifiers must be unique.")
        return self


class AccommodationUnavailableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.1"] = "1.1"
    original_journey_request: StructuredItineraryRequest
    provisional_plan_id: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    overnight_requirement_id: str = Field(min_length=1, max_length=200)
    rejected_place_osm_ids: list[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def duplicate_rejections(self):
        if len(self.rejected_place_osm_ids) != len(set(self.rejected_place_osm_ids)):
            raise ValueError("rejected place OSM IDs must be unique.")
        return self


def internal_plan_payload(request: StructuredItineraryRequest, *, multi_destination_plan=None) -> tuple[dict, list[str]]:
    """Translate the validated request without inventing accommodation."""
    from .adapters.c2_adapter import DEFAULT_RESTAURANT_PREFERENCES, INTEREST_CATEGORIES, map_interests_to_preferences
    from .journey_type import determine_journey_type
    decision = determine_journey_type(request)
    hotel = request.hotel
    selected = None
    hotel_payload = None
    route_start = route_end = None
    hotel_town = None
    if decision.journey_type == "fixed_base_multi_day":
        if hotel.selected_hotel_id is None:
            raise ValueError("Select a Component 2 recommended hotel before fixed-base planning.")
        selected = next(h for h in hotel.recommended_hotels if h.hotel_id == hotel.selected_hotel_id)
        hotel_town = " ".join(selected.town.split()).casefold()
        district = {"ella": "Badulla", "kandy": "Kandy", "colombo": "Colombo", "galle": "Galle", "galle fort": "Galle"}.get(hotel_town)
        if district is None:
            raise ValueError(f"Cannot resolve a supported C3 district for selected hotel town {selected.town!r}.")
        hotel_payload = {"hotel_id": selected.hotel_id, "name": selected.name, "latitude": selected.latitude,
                         "longitude": selected.longitude, "district": district}
    elif decision.journey_type == "single_day":
        start = request.locations.starting_location
        end = request.locations.final_destination
        if start is None or start.coordinates is None:
            raise ValueError("A single-day starting location with coordinates is required.")
        if request.journey_preferences.return_to_start is True:
            if end is not None:
                if end.coordinates is None or (start.coordinates.latitude, start.coordinates.longitude) != (end.coordinates.latitude, end.coordinates.longitude):
                    raise ValueError("return_to_start=true conflicts with a different or unverifiable final destination.")
            end = start
        elif end is None:
            raise ValueError("Supply a final destination or set return_to_start=true.")
        if end.coordinates is None:
            raise ValueError("A single-day final destination with coordinates is required.")
        route_start = {"name": start.name, "latitude": start.coordinates.latitude, "longitude": start.coordinates.longitude}
        route_end = {"name": end.name, "latitude": end.coordinates.latitude, "longitude": end.coordinates.longitude}
    elif decision.journey_type == "multi_destination" and multi_destination_plan is not None:
        if multi_destination_plan.get("status") != "accommodation_required":
            raise ValueError("A feasible provisional multi-destination endpoint chain is required.")
    else:
        raise ValueError("This journey type is not supported by the current optimizer.")
    interests = request.preferences.attraction_interests
    attraction = map_interests_to_preferences(interests)
    for category, score in request.preferences.attraction_categories.items():
        if category not in attraction:
            raise ValueError(f"Unsupported attraction category {category!r}.")
        attraction[category] = score
    restaurants = {**DEFAULT_RESTAURANT_PREFERENCES, "aspect_importance": dict(DEFAULT_RESTAURANT_PREFERENCES["aspect_importance"]), "cuisine_preferences": dict(DEFAULT_RESTAURANT_PREFERENCES["cuisine_preferences"])}
    if request.preferences.restaurant_cuisines:
        restaurants["cuisine_preferences"] = dict(request.preferences.restaurant_cuisines)

    unsupported = []
    unknown_interests = [item for item in interests if item.strip().lower() not in INTEREST_CATEGORIES]
    if unknown_interests:
        unsupported.append("unmapped attraction interests: " + ", ".join(unknown_interests))
    if request.locations.flexible_visiting_order is False and decision.journey_type != "multi_destination":
        unsupported.append("fixed destination visiting order")
    if request.constraints.accessibility_requirements:
        unsupported.append("accessibility-constrained optimization")
    if request.preferences.dietary_requirements:
        unsupported.append("dietary filtering")
    if request.preferences.meal_budget is not None:
        unsupported.append("meal-budget optimization")
    if request.trip.total_budget is not None:
        unsupported.append("trip-budget optimization")
    if request.trip.travel_style:
        unsupported.append("travel-style preference optimization")
    if request.health.medical_requirements:
        unsupported.append("medical-requirement-aware optimization")
    if request.locations.requested_destinations and decision.journey_type != "multi_destination":
        unsupported.append("requested destination inclusion")
    if decision.journey_type == "fixed_base_multi_day":
        for label, location, endpoint in (("starting", request.locations.starting_location, "starts"),
                                          ("final", request.locations.final_destination, "returns to")):
            if location and " ".join(location.name.split()).casefold() != hotel_town:
                unsupported.append(f"custom {label} location (pipeline {endpoint} the selected hotel)")
            elif location and location.coordinates and (location.coordinates.latitude != selected.latitude
                                                        or location.coordinates.longitude != selected.longitude):
                unsupported.append(f"custom {label} coordinates (pipeline {endpoint} the selected hotel)")
        if request.journey_preferences.return_to_start is False:
            unsupported.append("ending away from the selected hotel")
        if request.journey_preferences.same_hotel is False:
            unsupported.append("changing accommodation during the trip")
    if request.constraints.require_verified_opening_hours and request.trip.start_date is None:
        raise ValueError("Provide trip.start_date to verify weekday-specific attraction hours.")

    start_minute = request.constraints.daily_start_time.hour * 60 + request.constraints.daily_start_time.minute
    end_minute = request.constraints.daily_end_time.hour * 60 + request.constraints.daily_end_time.minute
    trip_payload = {
        "num_days": request.trip.duration_days,
        "day_start_hour": request.constraints.daily_start_time.hour,
        "day_end_hour": request.constraints.daily_end_time.hour,
        "day_start_minute_of_day": start_minute,
        "day_end_minute_of_day": end_minute,
        "max_daily_driving_minutes": request.constraints.max_daily_driving_minutes,
        "require_verified_opening_hours": request.constraints.require_verified_opening_hours,
        "start_date": request.trip.start_date.isoformat() if request.trip.start_date else None,
        "travel_mode": "driving",
        "spatial_temporal_constraints": True,
    }
    if request.locations.must_visit_attractions:
        trip_payload["want_to_visit"] = list(request.locations.must_visit_attractions)
    if route_start is not None:
        trip_payload.update(route_start=route_start, route_end=route_end)
    if decision.journey_type == "multi_destination":
        trip_payload["daily_locations"] = multi_destination_plan["day_routes"]
        trip_payload["independent_days"] = True
        try:
            trip_payload["optimizer_solve_seconds"] = max(1, min(30, int(os.environ.get("C3_MULTI_DESTINATION_SOLVE_SECONDS", "5"))))
        except ValueError:
            trip_payload["optimizer_solve_seconds"] = 5
    internal = {
        "trip_id": f"C3_V1_{uuid4().hex}",
        "hotel": hotel_payload,
        "trip": trip_payload,
        "attraction_preferences": attraction,
        "restaurant_preferences": restaurants,
        "medical_support": {"required": False, "priority": "normal"},
        "accessibility": {},
        "context": {"schema_version": request.schema_version, "accommodation_nights": request.trip.accommodation_nights,
                    "start_date": request.trip.start_date.isoformat() if request.trip.start_date else None,
                    "end_date": request.trip.end_date.isoformat() if request.trip.end_date else None,
                    "party_size": request.trip.party_size, "travel_style": request.trip.travel_style,
                    "total_budget": request.trip.total_budget, "currency": request.trip.currency,
                    "requested_destinations": [d.model_dump() for d in request.locations.requested_destinations],
                    "accommodation_preferences": request.journey_preferences.accommodation_preferences,
                    "selected_hotel_town": selected.town if selected else None,
                    "selected_hotel_price_per_night": selected.price_per_night if selected else None,
                    "selected_hotel_total_cost": selected.total_accommodation_cost if selected else None,
                    "health_consent_given": request.health.consent_given,
                    "health_requirements": request.health.medical_requirements if request.health.consent_given else [],
                    "dietary_requirements": request.preferences.dietary_requirements,
                    "meal_budget": request.preferences.meal_budget,
                    "unsupported_constraints": unsupported},
    }
    return internal, unsupported

"""Evidence-aware, advisory itinerary cost accounting; this module does not optimize routes."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
import csv
from pathlib import Path


CENT = Decimal("0.01")


def request_currency_issue(request) -> dict | None:
    """Return a structured capability/clarification response before spending route-search time."""
    if request.trip.total_budget is not None and request.trip.currency is None:
        return {"status": "clarification_required", "reason_code": "budget_currency_required",
                "message": "Supply trip.currency with trip.total_budget; C3 does not infer a currency."}
    currencies = set()
    if request.trip.total_budget is not None and request.trip.currency:
        currencies.add(request.trip.currency.upper())
    assumptions = request.cost_assumptions
    if assumptions is not None:
        currencies.add(assumptions.currency.upper())
        for key in ("attraction_estimates", "meal_estimates", "accommodation_estimates", "other_expenses"):
            currencies.update(item.currency.upper() for item in getattr(assumptions, key))
    unsupported = sorted(currencies - {"LKR"})
    if unsupported:
        return {"status": "unsupported", "reason_code": "unsupported_cost_currency",
                "currency": unsupported, "supported_currencies": ["LKR"],
                "message": "C3 cost accounting currently supports LKR only; no currency conversion is applied."}
    return None


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _record(*, category: str, amount: Decimal | None, currency: str = "LKR", unit: str,
            quantity: Decimal | int | None, pricing_basis: str, source: str,
            evidence_status: str, estimation_method: str | None = None,
            day_number: int | None = None, accommodation_night: int | None = None,
            applicable_date: str | None = None, reference_id: str | None = None,
            note: str | None = None) -> dict:
    return {"category": category, "amount": _money(amount), "currency": currency,
            "unit": unit, "quantity": str(quantity) if quantity is not None else None,
            "pricing_basis": pricing_basis, "day_number": day_number,
            "accommodation_night": accommodation_night, "applicable_date": applicable_date,
            "source": source, "evidence_status": evidence_status,
            "estimation_method": estimation_method, "reference_id": reference_id,
            "note": note}


def _mul(amount: Decimal, *quantities: int | Decimal) -> Decimal:
    result = amount
    for quantity in quantities:
        result *= Decimal(str(quantity))
    return result


def _date_for_day(request, day_number: int | None) -> str | None:
    if request.trip.start_date is None or day_number is None:
        return None
    return (request.trip.start_date + timedelta(days=day_number - 1)).isoformat()


def _days(itinerary: dict) -> list[dict]:
    return itinerary.get("itinerary", {}).get("days", []) if isinstance(itinerary.get("itinerary"), dict) else []


def _fee_lookup(path: Path | None) -> dict[str, str]:
    if not path or not path.is_file():
        return {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return {str(row.get("poi_id")): str(row.get("fee", "")).strip().lower()
                    for row in csv.DictReader(handle) if row.get("poi_id")}
    except (OSError, csv.Error):
        return {}


def assess_itinerary_costs(request, response: dict, *, confirmed_accommodations=None,
                           destination_master_path: Path | None = None) -> dict:
    """Return a transparent cost ledger. No missing value is converted to zero."""
    assumptions = request.cost_assumptions
    assumptions = assumptions.model_dump() if assumptions is not None else {}
    assumptions_currency = str(assumptions.get("currency", "LKR")).upper()
    fixture_label = assumptions.get("fixture_label")
    manual_source = f"fixture: {fixture_label}" if fixture_label else "user"
    manual_evidence = "fixture_estimate" if fixture_label else "user_estimate"
    supplied_currencies = {assumptions_currency}
    for key in ("attraction_estimates", "meal_estimates", "accommodation_estimates", "other_expenses"):
        supplied_currencies.update(str(item.get("currency", "LKR")).upper() for item in assumptions.get(key, []))
    budget = request.trip.total_budget
    budget_currency = request.trip.currency
    supplied_currencies.update(str(item.get("currency", "LKR")).upper()
                               for item in (confirmed_accommodations or []))
    if budget is not None and not budget_currency:
        return {"status": "clarification_required", "reason_code": "budget_currency_required",
                "message": "Supply trip.currency with trip.total_budget; C3 does not infer a currency."}
    if (budget is not None and budget_currency != "LKR") or supplied_currencies != {"LKR"}:
        return {"status": "unsupported", "reason_code": "unsupported_cost_currency",
                "currency": budget_currency if budget is not None and budget_currency != "LKR" else sorted(supplied_currencies - {"LKR"}),
                "supported_currencies": ["LKR"], "message": "C3 cost accounting currently supports LKR only; no currency conversion is applied."}
    records: list[dict] = []
    days = _days(response)
    party_size = request.trip.party_size
    accommodation_estimates = assumptions.get("accommodation_estimates", [])
    attraction_estimates = {item["poi_id"]: item for item in assumptions.get("attraction_estimates", [])}

    # Accommodation: a supplied stay total wins over nightly rate, preventing double-counting.
    hotels = confirmed_accommodations
    if hotels is None:
        selected = request.hotel.selected_hotel_id
        hotels = [item.model_dump() for item in request.hotel.recommended_hotels if item.hotel_id == selected]
    if hotels:
        for index, hotel in enumerate(hotels, start=1):
            total = hotel.get("total_accommodation_cost")
            nightly = hotel.get("price_per_night")
            rooms = hotel.get("room_quantity") or assumptions.get("fixed_hotel_room_quantity")
            nights = hotel.get("night_quantity")
            if nights is None:
                dates_in = hotel.get("check_in_date")
                dates_out = hotel.get("check_out_date")
                if dates_in and dates_out:
                    dates_in = dates_in if isinstance(dates_in, date) else date.fromisoformat(str(dates_in))
                    dates_out = dates_out if isinstance(dates_out, date) else date.fromisoformat(str(dates_out))
                    nights = (dates_out - dates_in).days
                elif len(hotels) == 1:
                    nights = request.trip.accommodation_nights
                    if nights is None and request.trip.start_date and request.trip.end_date:
                        nights = (request.trip.end_date - request.trip.start_date).days
            estimate = next((item for item in accommodation_estimates
                             if (hotel.get("overnight_requirement_id") and item.get("overnight_requirement_id") == hotel.get("overnight_requirement_id"))
                             or (hotel.get("selected_hotel_id") and item.get("selected_hotel_id") == hotel.get("selected_hotel_id"))
                             or (hotel.get("hotel_id") and item.get("selected_hotel_id") == hotel.get("hotel_id"))), None)
            if total is not None:
                amount = Decimal(str(total))
                records.append(_record(category="accommodation", amount=amount, unit="stay_total", quantity=1,
                    pricing_basis="per_stay", source=hotel.get("recommendation_source", "component_2"),
                    evidence_status="fixture_amount" if hotel.get("recommendation_source") == "fixture" else "source_supplied_component_2",
                    estimation_method="supplied total used; nightly amount excluded to prevent double-counting",
                    accommodation_night=hotel.get("day_number") or index,
                    applicable_date=str(hotel.get("check_in_date")) if hotel.get("check_in_date") else None,
                    reference_id=hotel.get("selected_hotel_id") or hotel.get("hotel_id")))
            elif estimate is not None:
                estimated_amount = Decimal(str(estimate["amount"]))
                quantity = 1
                if estimate["pricing_basis"] == "per_night_per_room":
                    quantity = estimate["room_quantity"] * estimate["night_quantity"]
                    estimated_amount = _mul(estimated_amount, quantity)
                records.append(_record(category="accommodation", amount=estimated_amount, unit=estimate["pricing_basis"],
                    quantity=quantity, pricing_basis=estimate["pricing_basis"], source=manual_source,
                    evidence_status=manual_evidence, estimation_method="explicit user estimate",
                    accommodation_night=hotel.get("day_number") or index,
                    reference_id=hotel.get("overnight_requirement_id") or hotel.get("selected_hotel_id") or hotel.get("hotel_id")))
            elif nightly is not None and hotel.get("price_pricing_basis") == "per_stay_per_night" and nights:
                amount = _mul(Decimal(str(nightly)), nights)
                is_fixture = hotel.get("recommendation_source") == "fixture"
                records.append(_record(category="accommodation", amount=amount, unit="stay_night", quantity=nights,
                    pricing_basis="per_stay_per_night",
                    source="fixture" if is_fixture else "Component 2 all-rooms nightly amount",
                    evidence_status="fixture_estimate" if is_fixture else "derived_estimate",
                    estimation_method="all-rooms nightly amount times applicable nights",
                    accommodation_night=hotel.get("day_number") or index,
                    reference_id=hotel.get("selected_hotel_id") or hotel.get("hotel_id")))
            elif nightly is not None and hotel.get("price_pricing_basis") == "per_room_per_night" and rooms is not None and nights:
                amount = _mul(Decimal(str(nightly)), rooms, nights)
                is_fixture = hotel.get("recommendation_source") == "fixture"
                records.append(_record(category="accommodation", amount=amount, unit="room_night", quantity=rooms * nights,
                    pricing_basis="per_room_per_night",
                    source="fixture" if is_fixture else "Component 2 nightly amount plus explicitly supplied room quantity",
                    evidence_status="fixture_estimate" if is_fixture else "derived_estimate",
                    estimation_method="nightly amount times explicitly supplied room quantity times applicable nights",
                    accommodation_night=hotel.get("day_number") or index,
                    reference_id=hotel.get("selected_hotel_id") or hotel.get("hotel_id")))
            else:
                records.append(_record(category="accommodation", amount=None, unit="stay_total", quantity=None,
                    pricing_basis="unknown", source="unavailable", evidence_status="unavailable",
                    note="A selected hotel has no total cost, or nightly price lacks an explicit room/night quantity.",
                    accommodation_night=hotel.get("day_number") or index,
                    reference_id=hotel.get("selected_hotel_id") or hotel.get("hotel_id")))
    elif response.get("journey_type") == "single_day" or request.trip.accommodation_nights == 0:
        records.append(_record(category="accommodation", amount=Decimal(0), unit="not_applicable", quantity=0,
            pricing_basis="no_overnight_stay", source="journey_request", evidence_status="not_applicable"))
    else:
        requirements = response.get("overnight_requirements", [])
        for requirement in requirements:
            estimate = next((item for item in accommodation_estimates
                             if item.get("overnight_requirement_id") == requirement.get("requirement_id")), None)
            if estimate:
                amount = Decimal(str(estimate["amount"]))
                if estimate["pricing_basis"] == "per_night_per_room":
                    amount = _mul(amount, estimate["room_quantity"], estimate["night_quantity"])
                records.append(_record(category="accommodation", amount=amount, unit=estimate["pricing_basis"],
                    quantity=estimate.get("room_quantity") or 1, pricing_basis=estimate["pricing_basis"],
                    source=manual_source, evidence_status=manual_evidence, estimation_method="explicit user estimate",
                    accommodation_night=requirement.get("day_number"), applicable_date=requirement.get("check_in_date"),
                    reference_id=requirement.get("requirement_id")))
            else:
                records.append(_record(category="accommodation", amount=None, unit="stay_total", quantity=None,
                    pricing_basis="unknown", source="unavailable", evidence_status="unavailable",
                    accommodation_night=requirement.get("day_number"), applicable_date=requirement.get("check_in_date"),
                    reference_id=requirement.get("requirement_id"),
                    note="A provisional OSM overnight is not a hotel and has no supplied price."))

    # Transportation derives only from routed OSRM distances. A per-km rate already includes fuel by definition.
    transport = assumptions.get("transportation")
    daily_transport = assumptions.get("daily_transportation_costs", [])
    route_distances = []
    for day in days:
        distance = (day.get("route") or {}).get("distance_km")
        if distance is not None:
            route_distances.append((int(day.get("day", len(route_distances) + 1)), Decimal(str(distance))))
    if daily_transport:
        provided_days = {item["day_number"] for item in daily_transport}
        for item in daily_transport:
            day_number = item["day_number"]
            records.append(_record(category="transportation", amount=Decimal(str(item["amount"])),
                unit="day", quantity=1, pricing_basis="user supplied fixed daily amount",
                source=manual_source, evidence_status=manual_evidence, estimation_method="fixed_daily",
                day_number=day_number, applicable_date=_date_for_day(request, day_number)))
        for day_number in range(1, request.trip.duration_days + 1):
            if day_number not in provided_days:
                records.append(_record(category="transportation", amount=None, unit="day", quantity=None,
                    pricing_basis="fixed_daily_missing", source="unavailable", evidence_status="unavailable",
                    day_number=day_number, applicable_date=_date_for_day(request, day_number),
                    note="No fixed transportation amount was supplied for this trip day."))
    elif transport is None:
        records.append(_record(category="transportation", amount=None, unit="trip", quantity=None,
            pricing_basis="unknown", source="unavailable", evidence_status="unavailable",
            note="No transportation rate, fuel inputs, or fixed transport amount was supplied."))
    else:
        method = transport["method"]
        if method in {"per_km", "fuel"} and len(route_distances) != len(days):
            records.append(_record(category="transportation", amount=None, unit="trip", quantity=None,
                pricing_basis=method, source="user", evidence_status="unavailable",
                note="One or more actual OSRM route distances are unavailable; transport estimate was not calculated."))
        elif method == "per_km":
            for day_number, distance in route_distances:
                rate = Decimal(str(transport["cost_per_km"]))
                vehicles = transport["vehicle_quantity"]
                amount = _mul(distance, rate, vehicles)
                records.append(_record(category="transportation", amount=amount, unit="vehicle_km", quantity=distance * vehicles,
                    pricing_basis="distance times user LKR/km rate times explicitly supplied vehicle quantity",
                    source=manual_source, evidence_status="fixture_estimate" if fixture_label else "derived_estimate", estimation_method="per_km",
                    day_number=day_number, applicable_date=_date_for_day(request, day_number),
                    note="The supplied rate is treated as inclusive of fuel; no second fuel charge is added."))
        elif method == "fuel":
            efficiency = Decimal(str(transport["fuel_efficiency_km_per_litre"]))
            rate = Decimal(str(transport["fuel_price_per_litre"]))
            vehicles = transport["vehicle_quantity"]
            for day_number, distance in route_distances:
                amount = (distance / efficiency * rate * vehicles)
                records.append(_record(category="transportation", amount=amount, unit="litre_and_vehicle", quantity=distance / efficiency * vehicles,
                    pricing_basis="distance divided by user km/litre times user LKR/litre times explicitly supplied vehicle quantity",
                    source=manual_source, evidence_status="fixture_estimate" if fixture_label else "derived_estimate", estimation_method="fuel_only",
                    day_number=day_number, applicable_date=_date_for_day(request, day_number),
                    note="Fuel-only: excludes rental, driver, tolls, parking, maintenance and other transport charges."))
        else:
            records.append(_record(category="transportation", amount=Decimal(str(transport["amount"])),
                unit="trip" if method == "fixed_trip" else "day", quantity=1,
                pricing_basis="user supplied fixed trip amount" if method == "fixed_trip" else "user supplied fixed daily amount",
                source=manual_source, evidence_status=manual_evidence, estimation_method=method,
                day_number=transport.get("day_number"), applicable_date=_date_for_day(request, transport.get("day_number"))))

    # Match stable itinerary POI IDs. OSM fee=yes has no amount; fee=no is only a source-indicated entrance zero.
    fee_tags = _fee_lookup(destination_master_path)
    visited = []
    for day in days:
        for stop in day.get("stops", []):
            if stop.get("stop_type") == "attraction":
                visited.append((int(day.get("day", 1)), stop))
    for day_number, stop in visited:
        poi_id = str(stop.get("poi_id", ""))
        estimate = attraction_estimates.get(poi_id)
        if estimate:
            amount = Decimal(str(estimate["amount"]))
            if estimate["pricing_basis"] == "per_person":
                if party_size is None:
                    records.append(_record(category="attraction", amount=None, unit="per_person", quantity=None,
                        pricing_basis="per_person", source="user", evidence_status="unavailable", day_number=day_number,
                        reference_id=poi_id, note="party_size is required to total a per-person estimate."))
                    continue
                amount *= party_size
            records.append(_record(category="attraction", amount=amount, unit=estimate["pricing_basis"], quantity=party_size if estimate["pricing_basis"] == "per_person" else 1,
                pricing_basis=estimate["pricing_basis"], source=manual_source, evidence_status=manual_evidence,
                estimation_method="explicit user estimate", day_number=day_number,
                applicable_date=_date_for_day(request, day_number), reference_id=poi_id))
        elif fee_tags.get(poi_id) == "no":
            records.append(_record(category="attraction", amount=Decimal(0), unit="entrance_fee", quantity=1,
                pricing_basis="per_group", source="OpenStreetMap fee=no", evidence_status="source_indicated_zero",
                day_number=day_number, reference_id=poi_id,
                note="Indicates no entrance fee only; it does not rule out other activity charges."))
        else:
            status = "amount_unknown_fee_yes" if fee_tags.get(poi_id) == "yes" else "fee_tag_unknown"
            records.append(_record(category="attraction", amount=None, unit="entrance_fee", quantity=None,
                pricing_basis="unknown", source="OpenStreetMap fee=yes" if status == "amount_unknown_fee_yes" else "unavailable",
                evidence_status="unavailable", day_number=day_number, reference_id=poi_id,
                note="OSM fee=yes contains no monetary amount." if status == "amount_unknown_fee_yes" else "No monetary fee evidence is available."))

    meals = assumptions.get("meal_estimates", [])
    if meals:
        for meal in meals:
            basis = meal["pricing_basis"]
            people = party_size if basis.startswith("per_person") else 1
            if people is None:
                amount = None
                note = "party_size is required for a per-person meal estimate."
            else:
                amount = _mul(Decimal(str(meal["amount"])), meal["quantity"], people)
                note = "A meal estimate is user-supplied expected expenditure; meal_budget remains a spending limit."
            records.append(_record(category="meal", amount=amount, unit=basis, quantity=meal["quantity"] * people if people else None,
                pricing_basis=basis, source=manual_source, evidence_status=manual_evidence, estimation_method="explicit meal estimate",
                day_number=meal.get("day_number"), applicable_date=_date_for_day(request, meal.get("day_number")), note=note))
        if not assumptions.get("meal_estimates_complete"):
            records.append(_record(category="meal", amount=None, unit="trip", quantity=None,
                pricing_basis="partial_estimate", source="unavailable", evidence_status="unavailable",
                note="The supplied meal estimates are not declared complete for all meals in the trip."))
    else:
        if not assumptions.get("meal_estimates_complete"):
            records.append(_record(category="meal", amount=None, unit="trip", quantity=None,
                pricing_basis="unknown", source="unavailable", evidence_status="unavailable",
                note="Restaurant records contain no prices. A meal budget limit is not an expenditure estimate."))

    for expense in assumptions.get("other_expenses", []):
        factor = party_size if expense["pricing_basis"] == "per_person" else expense["quantity"]
        amount = None if factor is None else _mul(Decimal(str(expense["amount"])), factor)
        records.append(_record(category="other", amount=amount, unit=expense["pricing_basis"], quantity=factor,
            pricing_basis=expense["pricing_basis"], source=manual_source, evidence_status=manual_evidence,
            estimation_method=f"user estimate: {expense['name']}", day_number=expense.get("day_number"),
            applicable_date=_date_for_day(request, expense.get("day_number")), note=expense["name"]))
    if not assumptions.get("other_expenses_complete"):
        records.append(_record(category="other", amount=None, unit="trip", quantity=None,
            pricing_basis="unknown", source="unavailable", evidence_status="unavailable",
            note="Other expenses may remain beyond the supplied estimates."))

    categories = ("accommodation", "transportation", "attraction", "meal", "other")
    if assumptions.get("meal_estimates_complete") and not meals:
        records.append(_record(category="meal", amount=Decimal(0), unit="trip_total", quantity=0,
            pricing_basis="user_attested_no_meal_cost", source=manual_source, evidence_status=manual_evidence,
            estimation_method="user attested that no meal expenditure is included"))
    if assumptions.get("other_expenses_complete") and not assumptions.get("other_expenses"):
        records.append(_record(category="other", amount=Decimal(0), unit="trip_total", quantity=0,
            pricing_basis="user_attested_no_other_expenses", source=manual_source, evidence_status=manual_evidence,
            estimation_method="user attested that no additional expenses are included"))
    totals = {}
    missing = []
    category_details = {}
    for category in categories:
        relevant = [record for record in records if record["category"] == category]
        amounts = [Decimal(record["amount"]) for record in relevant if record["amount"] is not None]
        unknown = any(record["amount"] is None for record in relevant)
        category_amount = sum(amounts, Decimal(0))
        totals[category] = category_amount
        category_details[category] = {"known_subtotal": _money(category_amount) if amounts else None,
                                      "coverage": "partial" if amounts and unknown else "complete" if amounts else "unavailable",
                                      "record_count": len(relevant), "known_record_count": sum(r["amount"] is not None for r in relevant),
                                      "unknown_record_count": sum(r["amount"] is None for r in relevant)}
        if unknown or not amounts:
            # Accommodation is not a missing cost for a no-overnight single-day request.
            if not (category == "accommodation" and any(r["evidence_status"] == "not_applicable" for r in relevant)):
                missing.append(category)
    known_total = sum(totals.values(), Decimal(0))
    has_accounted_amount = any(record["amount"] is not None for record in records)
    complete = not missing
    if budget is None:
        status = "budget_not_requested"
        remaining = None
    else:
        budget_decimal = Decimal(str(budget))
        status = ("exceeds_budget_under_assumptions" if known_total > budget_decimal else
                  "within_budget_under_assumptions" if complete else "budget_feasibility_unknown")
        remaining = budget_decimal - known_total
    meal_budget = request.preferences.meal_budget
    meal_unknown = any(record["amount"] is None for record in records if record["category"] == "meal")
    if meal_budget is None:
        meal_budget_status = "budget_not_requested"
    elif totals["meal"] > Decimal(str(meal_budget)):
        meal_budget_status = "exceeds_budget_under_assumptions"
    elif not assumptions.get("meal_estimates_complete") or meal_unknown:
        meal_budget_status = "budget_feasibility_unknown"
    else:
        meal_budget_status = "within_budget_under_assumptions"
    return {"status": status, "currency": "LKR", "requested_total_budget": _money(Decimal(str(budget))) if budget is not None else None,
            "meal_budget_limit": _money(Decimal(str(request.preferences.meal_budget))) if request.preferences.meal_budget is not None else None,
            "meal_budget_assessment": meal_budget_status,
            "category_subtotals": {key: category_details[key]["known_subtotal"] for key in categories},
            "category_coverage": category_details, "total_accounted_expenditure": _money(known_total) if has_accounted_amount else None,
            "complete_estimated_total": _money(known_total) if complete else None,
            "remaining_unallocated_budget_after_accounted_costs": _money(remaining),
            "remaining_is_savings": False, "missing_cost_categories": missing,
            "evidence_status": "mixed_or_incomplete" if missing else "complete_under_supplied_evidence",
            "cost_coverage": {"complete": complete, "categories_with_any_amount": sum(bool(item["known_record_count"]) for item in category_details.values()),
                              "total_categories": len(categories)},
            "financial_feasibility": status, "route_feasibility_is_separate": True,
            "budget_optimization_performed": False,
            "assumptions": ["Only supplied or explicitly tagged amounts are counted.",
                            "Unreported fees and expenses remain unknown, not zero.",
                            "Transportation estimates use itinerary OSRM road distances; restaurant detours are excluded."],
            "cost_records": records}

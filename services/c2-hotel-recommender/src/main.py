"""
Component 2 service: personalised hotel ranking and price intelligence.

    GET  /health                       is the service up?
    POST /recommendations              the tourist's requirements as JSON (team contract; Component 4 sends them)
                                       -> ranked hotels + output for C3
    GET  /hotels/{hotel_id}            facts, feature checks and nearest hospital for one hotel
    POST /recommendations/live         not enough hotels in our data -> search Booking.com live, save, rank again
    GET  /hotels/{hotel_id}/photos     the hotel's photos (saved, or read once from Booking.com)
    GET  /hotels/{hotel_id}/price-explanation   why the fair price is this number (SHAP, in rupees; 5-20 s)
    GET  /reviews/collection           recommended hotels whose reviews Component 1 is collecting (live/reviews.py)
    GET  /app                          the hotel finder page (React, built into src/ui/app from the ui/ folder):
                                       paste the requirements JSON, see the ranked hotels

Understanding the tourist's own sentence is Component 4's part, not C2's: C2 starts from the JSON.

Run:  uvicorn src.main:app --port 8002     then open http://localhost:8002 (hotel finder) or /docs (API page)
"""
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .c2 import settings
from .c2.c1_client import make_c1
from .c2.data import DataMissing, get_data
from .c2.features import check_features
from .c2.hills import hill_info
from .c2.hospitals import hospital_info
from .c2.output import contract_request_to_internal, plain, to_c3, to_contract
from .c2.ranker import recommend
from .c2.schemas import LiveRequest, RecommendationRequest

app = FastAPI(title="C2 Personalized Hotel Recommender",
              description="Hotel ranking with must-haves, feature checks, fair price and where to book. "
                          "Component 1 scores are DUMMY until Component 1 is ready (see c1_source in answers).")


@app.exception_handler(RequestValidationError)
async def explain_bad_request(request: Request, exc: RequestValidationError):
    """Same 422 answer as FastAPI, plus a hint in plain words."""
    errors = jsonable_encoder(exc.errors())
    missing = [e["loc"][-1] for e in errors if e.get("type") == "missing"]
    if request.url.path == "/recommendations" and "destination" in missing:
        hint = ("Send the tourist's requirements as JSON: at least \"destination\" (a town), usually also "
                "check_in, check_out (YYYY-MM-DD), adults and budget_lkr. The example on /docs shows every field.")
    else:
        hint = "Check the fields listed in 'detail'. Dates are YYYY-MM-DD."
    return JSONResponse(status_code=422, content={"detail": errors, "hint": hint})


def _data():
    try:
        return get_data()
    except DataMissing as e:
        raise HTTPException(status_code=503, detail=str(e))


UI_DIR = Path(__file__).with_name("ui")
APP_DIR = UI_DIR / "app"                      # made by "npm run build" in the ui/ folder
if (APP_DIR / "assets").is_dir():
    app.mount("/app/assets", StaticFiles(directory=APP_DIR / "assets"), name="app-assets")


@app.get("/", include_in_schema=False)
def home():
    """Opening http://localhost:8002 shows the hotel finder page (or the API page if it is not built)."""
    return RedirectResponse("/app" if (APP_DIR / "index.html").exists() else "/docs")


@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
def app_page():
    """The hotel finder page (React): paste the requirements JSON, see the ranked hotels, the fair price and why."""
    index = APP_DIR / "index.html"
    if not index.exists():
        return RedirectResponse("/docs")
    return FileResponse(index, media_type="text/html")


@app.get("/health")
def health():
    mode = settings.c1_mode()
    c1 = make_c1(None) if mode in ("file", "http") else None          # (no hotel data needed for these two)
    covered = ours = None
    if getattr(c1, "by_id", None) is not None:                         # the export file: how many of OUR hotels
        try:
            hotels = get_data().hotels
            ours, covered = len(hotels), int(hotels.index.isin(list(c1.by_id)).sum())
        except DataMissing:
            pass
    lay = settings.layout()
    model = {"data_version": lay["version"], "data": lay["label"], "prices_collected": lay["prices_collected"]}
    if lay["version"] == "weekly":
        info = lay.get("export_info") or {}
        model.update(weekly_export=lay.get("export"), model_learned_up_to=info.get("model_learned_up_to"),
                     model_choice=info.get("model_choice"))
    return {"service": "c2-hotel-recommender", "status": "ok", "c1_mode": mode,
            "c1_source": c1.source if c1 else "DUMMY", "c1_hotels": getattr(c1, "count", None),
            "c1_hotels_in_c2": covered, "c2_hotels": ours, "price_model": model,
            "c1_review_collection": settings.live_reviews_enabled()}


@app.post("/recommendations", summary="Ranked hotels from the tourist's requirements (JSON, from Component 4)")
def recommendations(body: RecommendationRequest):
    data = _data()
    request = contract_request_to_internal(body.model_dump())
    result = recommend(request, top_k=body.top_k, today=body.today, data=data)
    response = to_contract(result)
    response["for_c3"] = to_c3(request, result, body.health_consent)
    return plain(response)


@app.post("/recommendations/live", summary="Search Booking.com live for one town, save new hotels, rank again")
def recommendations_live(body: LiveRequest):
    from .c2.live.search import LiveUnavailable, run_live_search

    _data()
    if not settings.live_enabled():
        raise HTTPException(status_code=503, detail="Live search is switched off (C2_LIVE=0).")
    given = body.request
    if "destination" in given:                   # the same JSON as POST /recommendations
        try:
            given = contract_request_to_internal(RecommendationRequest(**given).model_dump())
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"The request JSON has a problem: {e}")
    try:
        report = run_live_search(given, body.town, today=body.today)
    except LiveUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:                       # the live search must never break the answer
        import traceback
        traceback.print_exc()
        report = {"status": "failed", "message": f"The live search stopped ({type(e).__name__}: {str(e)[:160]}). "
                                                 "Showing hotels from our data only.", "new_hotels": [], "seconds": 0}
    request = dict(given, trip=dict(given.get("trip", {}), stay_in=[body.town]))
    result = recommend(request, top_k=body.top_k, today=body.today, data=get_data())
    town = to_contract(result)
    town["live_search"] = {"needed": False, "reason": "", "done": True}
    return plain({"town": town, "live_report": report, "for_c3": to_c3(request, result, body.health_consent)})


@app.get("/reviews/collection", summary="Recommended hotels whose reviews Component 1 is collecting or has collected")
def review_collection(last: int = 20):
    """Hotels without Component 1 reviews that C2 recommended: Component 1 collects and checks their reviews in the
    background (one at a time, at most settings.LIVE_REVIEWS_PER_HOUR an hour); the next request uses them."""
    from .c2.live.reviews import get_collector

    if not settings.live_reviews_enabled():
        return {"on": False, "why": "Off: C2_LIVE_REVIEWS=0, C1_MODE is not file, C1_FILE is not Component 1's own "
                                    "c2_hotels.json, the live search is off, or Component 1 has no live_update.py."}
    data = _data()
    collector = get_collector(data.live_dir)
    rows = []
    if collector.ledger.exists():
        import csv
        with open(collector.ledger, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))[-max(0, last):]
    st = collector.status()
    return {"on": True, "c1_dir": str(collector.c1_dir), "c1_python": collector.python, "queue": st["queue"],
            "working": st["working"], "hotels_last_hour": st["hotels_last_hour"], "per_hour": st["per_hour"],
            "paused_until": st["paused_until"],
            "last_jobs": rows}


@app.get("/hotels/{hotel_id}/photos", summary="The hotel's photos (saved, or read once from its Booking.com page)")
def hotel_photos(hotel_id: str, fetch: bool = True):
    data = _data()
    if not fetch or not settings.live_enabled():
        return {"hotel_id": hotel_id, "photos": data.photos.get(hotel_id, []), "source": "saved"}
    from .c2.live.search import LiveUnavailable, fetch_photos
    try:
        photos, source = fetch_photos(hotel_id, data=data)
    except LiveUnavailable as e:
        return {"hotel_id": hotel_id, "photos": data.photos.get(hotel_id, []), "source": "saved", "note": str(e)}
    return {"hotel_id": hotel_id, "photos": photos, "source": source}


@app.get("/hotels/{hotel_id}/price-explanation",
         summary="Why is the fair price this number? SHAP in rupees, with the model that never saw the hotel")
def price_explanation(hotel_id: str, row_id: int | None = None, check_in: date | None = None, nights: int = 2,
                      adults: int = 2, children: int = 0, today: date | None = None):
    """Explains one room's fair price (a night). row_id is the price the ranking used (price.explanation.url);
    without it, the hotel's collected price closest to check_in for the group is used. Takes about 5-20 seconds
    the first time, then it is kept in memory."""
    from .c2.explain import explain_price
    from .c2.pricing import date_features, pick_stay

    data = _data()
    if hotel_id not in data.stay_index:
        raise HTTPException(status_code=404, detail="Unknown hotel_id, or no prices for it (use the Booking.com id).")
    if row_id is None:
        _, rows = pick_stay(data.stay_index[hotel_id], [(adults, children)], check_in)
        if not rows:
            raise HTTPException(status_code=404, detail="No collected price for this group.")
        row_id = int(rows[(adults, children)]["row_id"])
    elif row_id not in data.model_rows.index or data.model_rows.loc[[row_id]].booking_hotel_id.iloc[0] != hotel_id:
        raise HTTPException(status_code=404, detail="This row_id is not a price of this hotel.")
    changes = date_features(check_in, nights, today or date.today(), getattr(data, "events", None)) if check_in else {}
    return plain(explain_price(data, row_id, changes, check_in.isoformat() if check_in else None))


@app.get("/hotels/{hotel_id}", summary="One hotel: feature checks, nearest hospital, C1 scores")
def hotel_details(hotel_id: str):
    data = _data()
    if hotel_id not in data.hotels.index:
        raise HTTPException(status_code=404, detail="Unknown hotel_id (use the Booking.com id)")
    h = data.hotels.loc[hotel_id]
    c1 = make_c1(data.hotels)
    scores = c1.get(hotel_id)
    num = lambda x: None if x != x else float(x)      # NaN -> None
    return plain({"hotel_id": hotel_id, "name": h["hotel_name"], "town": h["destination_cluster"],
            "latitude": num(h["latitude"]), "longitude": num(h["longitude"]),
            "booking_rating": num(h["page_rating"]),
            "nearest_hospital": hospital_info(h), "hills": hill_info(h),
            "registration": data.registration.for_hotel(hotel_id, date.today()),
            "feature_checks": check_features(h, scores), "review_scores_c1": scores, "c1_source": c1.source})

# Component 3 itinerary planner

Requirements: Node.js 20.19+ or 22.12+, Component 2 on port 8002, C3 on port
8003, OSRM on port 5000, and the existing C2/C3 datasets and dependencies.

## Start the services

Start C2 in one terminal:

```powershell
cd D:\RP\J26-DS-345\services\c2-hotel-recommender
pip install -r requirements.txt
uvicorn src.main:app --port 8002
```

C2 needs its external hotel/model data. Configure `C2_DATA_DIR` and
`C2_EXTRA_DIR` as documented in `services/c2-hotel-recommender/README.md`.

Start C3 in another terminal:

```powershell
cd D:\RP\J26-DS-345\services\c3-itinerary-planner
pip install -r requirements.txt
uvicorn src.main:app --port 8003
```

C3 planning also needs the local pipeline datasets and an OSRM server on port
5000. The routing scripts currently use `http://localhost:5000`.

Start the frontend in a third terminal:

```powershell
cd D:\RP\J26-DS-345\services\c3-itinerary-planner\frontend
npm install
npm run dev
```

Open the Vite URL printed in the terminal.

Run the frontend integration tests and production build with `npm test` and
`npm run build` from the `frontend` directory.

## Use live recommendations

The initial mode is **Live Hotel Recommendations**. Enter structured trip
preferences to call C2's `POST /recommendations`, select an available hotel,
then generate the itinerary. C3 forwards the returned `for_c3` object and the
selected hotel ID to its existing planner endpoint. The live workflow does not
use C2's NLP endpoint or require Ollama.

C3 supports trips of 1–14 days. Hotel recommendations with missing or invalid
coordinates, duplicate IDs, or towns outside C3's supported Ella, Kandy,
Colombo, and Galle areas remain visible with an explanation and cannot be
selected. The UI never chooses a hotel automatically.

## Demo scenarios

**Demo Scenarios** remains available as an optional example mode. Its
predefined hotels are not presented as live C2 results. The samples in
`src/data/demoScenarios.js` contain C2-shaped `for_c3` objects; names, IDs,
towns, and coordinates were copied from repository hotel-profile data. Demo
ordering, example party details, and preferences are not current C2 output.

Changing mode, running a new hotel search, or changing the demo scenario clears
the previous selection and itinerary so old results are not associated with a
new request.

## API proxy settings

The Vite proxy strips `/c2-api` and forwards to C2, and strips `/api` and
forwards to C3. Defaults are `http://127.0.0.1:8002` and
`http://127.0.0.1:8003`. Override them in `frontend/.env.local`:

```dotenv
C2_API_TARGET=http://127.0.0.1:8002
C3_API_TARGET=http://127.0.0.1:8003
```

Restart Vite after changing targets. Proxying keeps browser requests
same-origin; C2 CORS settings do not need changes. Production hosting for the
built static frontend must provide equivalent `/c2-api/*` and `/api/*`
reverse-proxy routes to C2 and C3. `npm run build` writes the ignored `dist/`
folder.

The itinerary map, route metrics, attraction details, and restaurant panels
continue to use the C3 API response. OSM map tiles and optional Google Fonts
require internet access. C3 planning requests are serialized by its existing
backend lock.

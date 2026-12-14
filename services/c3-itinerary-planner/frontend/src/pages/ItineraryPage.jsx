import { useRef, useState } from 'react';
import { requestHotelRecommendations } from '../api/c2.js';
import { planItinerary } from '../api/c3.js';
import LiveC2Panel from '../components/LiveC2Panel.jsx';
import { DEMO_SCENARIOS, createScenarioRequest } from '../data/demoScenarios.js';
import { buildC3PlanningPayload, createLatestRequestGate, hotelSelectionIssue, verifyC3Hotel } from '../lib/c2C3Integration.js';
import ConversationInput from '../components/ConversationInput.jsx';
import DayTabs from '../components/DayTabs.jsx';
import TripSummary from '../components/TripSummary.jsx';
import ItineraryMap from '../components/ItineraryMap.jsx';
import DayItinerary from '../components/DayItinerary.jsx';
import RestaurantDetails from '../components/RestaurantDetails.jsx';

function RouteSymbol({ large = false }) {
  return <svg className={large ? 'route-symbol large' : 'route-symbol'} viewBox="0 0 40 40" fill="none" aria-hidden="true">
    <path d="M10 11h15a7 7 0 0 1 0 14H15a5 5 0 0 0 0 10h14" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
    <circle cx="10" cy="11" r="4" fill="currentColor" /><circle cx="29" cy="35" r="4" fill="currentColor" />
  </svg>;
}

export default function ItineraryPage() {
  const [mode, setMode] = useState('live');
  const [scenarioId, setScenarioId] = useState(DEMO_SCENARIOS[0].id);
  const [selectedHotelId, setSelectedHotelId] = useState(null);
  const [recommendations, setRecommendations] = useState(null);
  const [result, setResult] = useState(null);
  const [selectedDay, setSelectedDay] = useState(null);
  const [c2Loading, setC2Loading] = useState(false);
  const [c2Error, setC2Error] = useState('');
  const [c3Loading, setC3Loading] = useState(false);
  const [c3Error, setC3Error] = useState('');
  const c2RequestGate = useRef(createLatestRequestGate());
  const c3RequestGate = useRef(createLatestRequestGate());
  const day = result?.days.find((item) => item.day === selectedDay);
  const scenario = DEMO_SCENARIOS.find((item) => item.id === scenarioId);
  const hotels = mode === 'live' ? (recommendations?.for_c3.recommended_hotels ?? []) : scenario.for_c3.recommended_hotels;
  const selectedHotel = hotels.find((hotel) => hotel.hotel_id === selectedHotelId) ?? null;
  const c2Ready = mode === 'live' && recommendations !== null;

  function selectScenario(event) {
    c3RequestGate.current.invalidate();
    setScenarioId(event.target.value);
    setSelectedHotelId(null);
    setResult(null);
    setSelectedDay(null);
    setC3Error('');
  }

  function selectHotel(hotelId) {
    if (c3Loading) return;
    c3RequestGate.current.invalidate();
    setSelectedHotelId(hotelId);
    setResult(null);
    setSelectedDay(null);
    setC3Error('');
  }

  function selectMode(nextMode) {
    if (nextMode === mode) return;
    c2RequestGate.current.invalidate();
    c3RequestGate.current.invalidate();
    setMode(nextMode);
    setRecommendations(null);
    setSelectedHotelId(null);
    setResult(null);
    setSelectedDay(null);
    setC2Loading(false);
    setC2Error('');
    setC3Loading(false);
    setC3Error('');
  }

  async function findHotels(request) {
    const requestId = c2RequestGate.current.start();
    c3RequestGate.current.invalidate();
    setRecommendations(null);
    setSelectedHotelId(null);
    setResult(null);
    setSelectedDay(null);
    setC2Error('');
    setC3Error('');
    setC3Loading(false);
    setC2Loading(true);
    try {
      const response = await requestHotelRecommendations(request);
      if (!c2RequestGate.current.isCurrent(requestId)) return;
      setRecommendations(response);
    } catch (failure) {
      if (!c2RequestGate.current.isCurrent(requestId)) return;
      setC2Error(failure.message || 'Unable to retrieve Component 2 recommendations.');
    } finally {
      if (c2RequestGate.current.isCurrent(requestId)) setC2Loading(false);
    }
  }

  function clearLiveResultsForPreferenceChange() {
    if (!recommendations && !selectedHotelId && !result && !c2Error && !c3Error) return;
    c2RequestGate.current.invalidate();
    c3RequestGate.current.invalidate();
    setRecommendations(null);
    setSelectedHotelId(null);
    setResult(null);
    setSelectedDay(null);
    setC2Error('');
    setC3Error('');
    setC2Loading(false);
    setC3Loading(false);
  }

  async function generate() {
    if (!selectedHotelId || c2Loading || c3Loading) return;
    const availabilityIssue = hotelSelectionIssue(selectedHotel, hotels);
    if (availabilityIssue) {
      setC3Error(`This hotel cannot be used for C3 planning: ${availabilityIssue}`);
      return;
    }

    let payload;
    try {
      payload = mode === 'live'
        ? buildC3PlanningPayload(recommendations.for_c3, selectedHotelId, hotels)
        : createScenarioRequest(scenario, selectedHotelId);
    } catch (failure) {
      setC3Error(failure.message || 'Select an available hotel before planning.');
      return;
    }

    const requestId = c3RequestGate.current.start();
    const requestedHotelId = selectedHotelId;
    const requestedMode = mode;
    setC3Error('');
    setResult(null);
    setSelectedDay(null);
    setC3Loading(true);
    try {
      const response = await planItinerary(payload);
      if (!c3RequestGate.current.isCurrent(requestId)) return;
      verifyC3Hotel(response, requestedHotelId);
      if (mode !== requestedMode || selectedHotelId !== requestedHotelId) return;
      setResult(response);
      setSelectedDay(response.days[0]?.day ?? null);
    } catch (failure) {
      if (!c3RequestGate.current.isCurrent(requestId)) return;
      setC3Error(failure.message || 'Unable to generate an itinerary. Please try again.');
    } finally {
      if (c3RequestGate.current.isCurrent(requestId)) setC3Loading(false);
    }
  }

  const planningBusy = c2Loading || c3Loading;
  const statusText = c2Loading ? 'Getting C2 recommendations' : c3Loading ? 'Planning in progress'
    : result ? 'Itinerary generated' : c2Ready ? (hotels.length ? 'Hotels ready to select' : 'No hotels returned') : 'Ready to plan';

  return (
    <>
      <header className="site-header"><a className="brand" href="#main"><span className="brand-mark"><RouteSymbol /></span><span>Route & <strong>Discover</strong></span></a>
        <div className="header-context"><span className="status-dot" />Component 03<span className="header-divider" /><span>{mode === 'live' ? 'Live C2 Integration' : 'PP1 Research Demo'}</span></div>
      </header>
      <main id="main" className="page-shell">
        <div className="page-intro"><div><span className="eyebrow">PERSONALIZED JOURNEYS · SRI LANKA</span>
          <h1>Dynamic Spatial-Temporal<br className="desktop-break" /> Itinerary Planner</h1>
          <p>Route-Based Restaurant Recommendation</p></div>
          <div className="intro-note"><span className="note-line" />Your interests. A considered route.<br />A new way to explore.</div>
        </div>
        <nav className="architecture-flow" aria-label="Integration flow">
          <span>Conversation</span><span>C2 Recommendations</span><span>Hotel Selection</span><span>C3 Planning</span><span>Itinerary Results</span>
        </nav>
        <div className="workspace">
          <div className="controls-column">
            <div className="mode-switch" role="group" aria-label="Recommendation mode">
              <button type="button" className={mode === 'live' ? 'active' : ''} aria-pressed={mode === 'live'} disabled={planningBusy} onClick={() => selectMode('live')}>
                Live Hotel Recommendations
              </button>
              <button type="button" className={mode === 'demo' ? 'active' : ''} aria-pressed={mode === 'demo'} disabled={planningBusy} onClick={() => selectMode('demo')}>
                Demo Scenarios
              </button>
            </div>
            {mode === 'live' ? <LiveC2Panel loading={c2Loading} error={c2Error} recommendations={recommendations}
              selectedHotel={selectedHotel} selectedHotelId={selectedHotelId} planLoading={c3Loading}
              onSearch={findHotels} onPreferencesChange={clearLiveResultsForPreferenceChange}
              onSelectHotel={selectHotel} onGenerate={generate} />
              : <ConversationInput scenarios={DEMO_SCENARIOS} scenario={scenario} selectedHotelId={selectedHotelId}
                loading={planningBusy} onScenario={selectScenario} onHotel={selectHotel} onGenerate={generate} />}
          </div>
          <div className="results" aria-busy={planningBusy}>
            <div className="results-heading"><span className="eyebrow">02 / YOUR JOURNEY</span><span className={`result-state ${result ? 'ready' : ''}`}>{statusText}</span></div>
            {c3Error && <div className="error-banner" role="alert"><strong>Could not generate itinerary</strong><pre>{c3Error}</pre></div>}
            <div className="sr-only" role="status" aria-live="polite">{c2Loading ? 'Requesting Component 2 hotel recommendations.' : c3Loading ? 'Generating your itinerary. This may take a minute.' : result ? `Itinerary generated with ${result.days.length} days.` : ''}</div>
            {result && day ? <>
              <DayTabs days={result.days} selectedDay={selectedDay} onSelect={setSelectedDay} />
              <TripSummary result={result} day={day} />
              <ItineraryMap hotel={result.hotel} day={day} />
              <div className="detail-panels"><DayItinerary day={day} /><RestaurantDetails day={day} /></div>
              <p className="response-reference">Trip reference: {result.trip_id}</p>
            </> : <section className="empty-journey card">
              <div className="empty-graphic"><RouteSymbol large /></div>
              <span className="eyebrow">{planningBusy ? (c2Loading ? 'REQUESTING HOTEL OPTIONS' : 'FINDING YOUR WAY') : 'A JOURNEY SHAPED AROUND YOU'}</span>
              <h2>{c2Loading ? 'Finding recommended hotels' : c3Loading ? 'Building your itinerary' : result ? 'No itinerary days returned' : 'Your next journey starts here'}</h2>
              <p>{c2Loading ? 'Component 2 is ranking hotels for your trip preferences.' : c3Loading ? 'Optimizing attractions, tracing road routes and ranking nearby restaurants. This may take a minute.' : result ? 'No itinerary days were found for the supplied Component 2 input.' : 'Get real hotel recommendations, select your base, then explore a day-by-day plan with road routes and route-side restaurants.'}</p>
              {!planningBusy && !result && <div className="empty-steps"><span><b>01</b> Get C2 recommendations</span><span><b>02</b> Select your hotel</span><span><b>03</b> Explore your C3 itinerary</span></div>}
              {planningBusy && <div className="loading-track"><span /></div>}
            </section>}
          </div>
        </div>
        <footer className="page-footer"><span>COMPONENT 03 · SPATIAL-TEMPORAL ITINERARY OPTIMIZATION</span><span>Sri Lanka Tourism Research · PP1</span></footer>
      </main>
    </>
  );
}

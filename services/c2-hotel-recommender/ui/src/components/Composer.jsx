import { useState } from "react";
import { Gem } from "./Bits.jsx";
import { examples, FIELDS, pretty } from "../examples.js";

// The tourist's requirements as JSON - the format Component 4 sends to POST /recommendations.
// (Understanding the tourist's own sentence is Component 4's part, not Component 2's.)
export function readRequest(text) {
  let obj;
  try {
    obj = JSON.parse(text);
  } catch (e) {
    return { error: `This is not valid JSON: ${e.message}` };
  }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return { error: "The request must be one JSON object { … }." };
  if (!obj.destination) return { error: "Add \"destination\": the town to stay in, e.g. \"destination\": \"Kandy\"." };
  return { request: obj };
}

export default function Composer({ onSend, busy, options, setOptions, health, searches, currentId, onPick }) {
  const [list] = useState(examples);
  const [text, setText] = useState(() => pretty(list[0][1]));
  const [problem, setProblem] = useState(null);

  function send() {
    if (busy) return;
    const { request, error } = readRequest(text);
    setProblem(error || null);
    if (request) onSend(request);
  }

  return (
    <header className={`hero${searches.length ? " compact" : ""}`}>
      <div className="hero-in">
        <div className="topline">
          <div className="brand"><Gem /> <span>Hotel finder</span><small>Sri Lanka, Component 2</small></div>
          <Status health={health} />
        </div>
        <h1>{searches.length ? "Another request?" : "The tourist's requirements, as JSON."}</h1>
        <p className="lede">The same JSON Component 4 sends to <code>POST /recommendations</code>. Pick an example,
          change any field, then press Find hotels (or Ctrl + Enter).</p>
        <form className="ask json-form" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <label htmlFor="trip" className="sr">The request as JSON</label>
          <textarea id="trip" className="json" rows={14} value={text} disabled={busy} spellCheck={false}
                    aria-invalid={problem ? "true" : "false"} aria-describedby={problem ? "json-problem" : undefined}
                    onChange={(e) => { setText(e.target.value); setProblem(null); }}
                    onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } }} />
          <button type="submit" className="go" disabled={busy || !text.trim()}>{busy ? "Finding…" : "Find hotels"}</button>
        </form>
        {problem && <p id="json-problem" className="json-problem" role="alert">{problem}</p>}
        <div className="examples" aria-label="Example requests">
          {list.map(([title, obj]) => (
            <button key={title} type="button" className="example" disabled={busy}
                    onClick={() => { setText(pretty(obj)); setProblem(null); }}>{title}</button>
          ))}
        </div>
        <details className="fields-help">
          <summary>What the fields mean</summary>
          <dl>
            {FIELDS.map(([k, v]) => <div key={k}><dt><code>{k}</code></dt><dd>{v}</dd></div>)}
          </dl>
        </details>
        <div className="options">
          <label><input type="checkbox" checked={options.live}
                        onChange={(e) => setOptions({ ...options, live: e.target.checked })} />
            Search Booking.com live when our data is not enough</label>
        </div>
        {searches.length > 1 && (
          <nav className="recent" aria-label="Your searches">
            <span>Your searches:</span>
            {searches.map((s) => (
              <button key={s.id} type="button" className={s.id === currentId ? "on" : ""} onClick={() => onPick(s.id)}
                      title={s.label}>{s.label.length > 38 ? s.label.slice(0, 36) + "…" : s.label}</button>
            ))}
          </nav>
        )}
      </div>
    </header>
  );
}

function Status({ health }) {
  if (!health) return <div className="status"><span className="pill">Checking the service…</span></div>;
  if (!health.ok) return <div className="status"><span className="pill bad">Service not reachable</span></div>;
  return (
    <div className="status">
      <span className="pill ok">Service running</span>
      {health.c1_mode === "dummy"
        ? <span className="pill warn">Review scores are made up until Component 1 is ready</span>
        : <span className="pill ok">Reviews from Component 1{health.c1_hotels_in_c2 != null
            ? ` for ${health.c1_hotels_in_c2.toLocaleString("en-US")} of ${health.c2_hotels.toLocaleString("en-US")} hotels`
            : ` (${health.c1_mode})`}</span>}
    </div>
  );
}

import { feature, guests, HEALTH, IMPORTANCE, niceDate, plural, rs, STYLE } from "../format.js";

function Field({ k, children, wide }) {
  return (
    <div className={`field${wide ? " wide" : ""}`}>
      <div className="k">{k}</div>
      <div className="v">{children}</div>
    </div>
  );
}
const None = () => <span className="none">not given</span>;
const Chips = ({ items }) => (items.length ? <div className="chips">{items}</div> : <None />);

const nights = (a, b) => Math.round((new Date(b) - new Date(a)) / 86400000);

// The request JSON in plain words, with the must-haves the service actually checked (budget and health needs
// become must-haves on the service side).
export default function RequestSummary({ request: r, town }) {
  let dates = <None />;
  if (r.check_in) {
    const n = r.nights || (r.check_out ? nights(r.check_in, r.check_out) : null);
    dates = <>{niceDate(r.check_in, !r.check_out)}{r.check_out ? ` to ${niceDate(r.check_out)}` : ""}
      {n ? ` (${plural(n, "night")})` : ""}
      {r.dates_fixed === false && <span className="none"> dates may change</span>}</>;
  } else if (r.nights) dates = `${plural(r.nights, "night")}, no dates`;
  const who = guests(r.adults, r.children);
  const max = r.budget_lkr?.max;
  const budget = [max != null ? `${rs(max)} a night` : null,
                  r.budget_total_lkr ? `${rs(r.budget_total_lkr)} for the whole trip` : null].filter(Boolean);
  const checked = new Set();
  (town?.ranked_hotels || []).forEach((h) => Object.keys(h.must_check || {}).forEach((m) => checked.add(m)));
  const mustList = checked.size ? [...checked] : [...(max != null ? ["budget"] : []), ...(r.must || [])];
  const musts = mustList.map((m) => <span key={m} className="chip must">
    {m === "budget" ? `Under ${rs(max)}` : feature(m)}</span>);
  const wishes = Object.entries(r.wishes || {}).map(([k, v]) => <span key={k} className={`chip wish-${v}`}>
    {feature(k)}: {IMPORTANCE[v] || v}</span>);
  const notNeeded = (r.not_needed || []).map((k) => <span key={k} className="chip not">{feature(k)}</span>);
  const health = (r.health || []).map((x) => <span key={x} className="chip">{HEALTH[x] || x}</span>);
  const interests = (r.interests || []).map((x) => <span key={x} className="chip">{String(x).replace(/_/g, " ")}</span>);
  const style = STYLE[String(r.travel_purpose || "").toLowerCase()];

  return (
    <section className="ticket" aria-label="The request">
      <div className="stub">
        <b>The request</b>
        <span>as JSON, the format Component 4 sends</span>
      </div>
      <div className="ticket-body">
        <Field k="Stay in">{r.destination}</Field>
        <Field k="Dates">{dates}</Field>
        <Field k="Who">{who || <None />}{style && <span className="none"> {style}</span>}</Field>
        <Field k="Budget">{budget.length ? budget.map((b) => <div key={b}>{b}</div>) : <None />}</Field>
        <Field k="Must have" wide><Chips items={musts} /></Field>
        <Field k="Wishes"><Chips items={wishes} /></Field>
        {notNeeded.length > 0 && <Field k="Doesn't need"><Chips items={notNeeded} /></Field>}
        <Field k="Health"><Chips items={health} /></Field>
        <Field k="Interests"><Chips items={interests} /></Field>
        {r.want_to_visit?.length > 0 && <Field k="Wants to visit">{r.want_to_visit.join(", ")}</Field>}
      </div>
      <div className="ticket-foot">
        Health needs and a nightly budget become must-haves here.
        {r.health?.length ? (r.health_consent ? " Health needs are shared with Component 3." : " Health needs are not shared with Component 3 (no consent).") : ""}
      </div>
    </section>
  );
}

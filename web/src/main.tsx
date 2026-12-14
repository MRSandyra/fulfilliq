import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  CircleHelp,
  Database,
  Gauge,
  Menu,
  Route,
  ShieldCheck,
} from "lucide-react";
import { useEffect, useMemo, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import { loadDashboard } from "./data";
import { brl, pct, triage } from "./math";
import { pageFromHash, type Page } from "./routes";
import type { Group, Manifest, Overview, Quality } from "./types";
import "./styles.css";
import { OpsApp } from "./ops-app";
import { ErrorBoundary } from "./boundary";

const nav: Array<[Page, string, typeof Gauge]> = [
  ["overview", "Overview", Gauge],
  ["sla", "SLA explorer", BarChart3],
  ["risk", "Risk explorer", AlertTriangle],
  ["triage", "Triage simulator", Route],
  ["quality", "Data quality", ShieldCheck],
  ["about", "About", CircleHelp],
];

function Spark({ rows }: { rows: Group[] }) {
  const max = Math.max(
    0.01,
    ...rows.flatMap((r) =>
      r.late_delivery_rate === null ? [] : [r.late_delivery_rate],
    ),
  );
  const segments: string[][] = [[]];
  rows.forEach((row, i) => {
    if (row.late_delivery_rate === null) {
      segments.push([]);
      return;
    }
    segments
      .at(-1)!
      .push(
        `${(i / Math.max(rows.length - 1, 1)) * 100},${56 - (row.late_delivery_rate / max) * 46}`,
      );
  });
  return (
    <div
      className="pulse"
      aria-label="Daily late-delivery-rate trend; missing labels are gaps"
    >
      <svg viewBox="0 0 100 60" preserveAspectRatio="none" role="img">
        <line x1="0" x2="100" y1="56" y2="56" />
        {segments.map((points, i) => (
          <polyline key={i} points={points.join(" ")} />
        ))}
      </svg>
      <span>Purchase-date SLA; unknown labels are not zero.</span>
    </div>
  );
}
function Metric({
  label,
  value,
  detail,
  tone = "ink",
}: {
  label: string;
  value: string;
  detail: string;
  tone?: string;
}) {
  return (
    <article className={`metric ${tone}`}>
      <span>{label}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </article>
  );
}
function Table({ rows, label }: { rows: Group[]; label: string }) {
  return (
    <div className="table-wrap">
      <table>
        <caption>{label}</caption>
        <thead>
          <tr>
            <th scope="col">Group</th>
            <th scope="col">Orders</th>
            <th scope="col">Eligible</th>
            <th scope="col">Late rate</th>
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, 8).map((row, i) => (
            <tr key={i}>
              <td>
                {row.customer_state ??
                  row.product_category_primary ??
                  row.purchase_date}
              </td>
              <td>{row.orders_placed.toLocaleString()}</td>
              <td>{row.eligible_delivered_orders.toLocaleString()}</td>
              <td>{pct(row.late_delivery_rate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function Banner({ manifest }: { manifest: Manifest }) {
  const synthetic = manifest.dataset_mode === "synthetic";
  return (
    <div className={`banner ${synthetic ? "synthetic" : "historical"}`}>
      <Database size={16} />
      <span>
        {synthetic ? "SYNTHETIC DEMO DATA" : "HISTORICAL DATA"} ·{" "}
        {manifest.source_system} · Generated{" "}
        {new Date(manifest.generated_at_utc).toLocaleString()}
      </span>
    </div>
  );
}
function OverviewPage({
  overview,
  daily,
  regions,
  quality,
}: {
  overview: Overview;
  daily: Group[];
  regions: Group[];
  quality: Quality;
}) {
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>Delivery signal, at order grain.</h1>
          <p>
            Promised-date performance is calculated only for delivered orders
            with both calendar dates present.
          </p>
        </div>
        <span className="status">
          <CheckCircle2 size={16} /> Historical snapshot
        </span>
      </header>
      <section className="metric-grid">
        <Metric
          label="Orders placed"
          value={overview.total_orders.toLocaleString()}
          detail="unique checkout events"
        />
        <Metric
          label="Eligible deliveries"
          value={overview.eligible_delivered_orders.toLocaleString()}
          detail={`${pct(quality.label_coverage)} label coverage`}
        />
        <Metric
          label="Late delivery rate"
          value={pct(overview.late_delivery_rate)}
          detail={`${overview.late_delivered_orders.toLocaleString()} late / eligible`}
          tone="risk"
        />
        <Metric
          label="GMV represented"
          value={brl(overview.gmv_brl)}
          detail="item-price total, not payments"
        />
      </section>
      <section className="split">
        <article className="panel trend">
          <div className="panel-heading">
            <div>
              <h2>SLA route pulse</h2>
              <p>Late-delivery rate by purchase date</p>
            </div>
            <span>{daily.length} dates</span>
          </div>
          <Spark rows={daily} />
        </article>
        <article className="panel notice">
          <h2>Coverage note</h2>
          <p>
            {overview.undelivered_orders.toLocaleString()} orders do not enter
            the on-time/late denominator. Canceled, non-delivered, and
            missing-date orders are deliberately unlabeled.
          </p>
          <a href="#quality">Open data quality</a>
        </article>
      </section>
      <section className="panel">
        <div className="panel-heading">
          <div>
            <h2>Regional SLA</h2>
            <p>Customer-state grouping, ranked by available aggregate export</p>
          </div>
          <span>Small groups require context</span>
        </div>
        <Table rows={regions} label="Regional delivery SLA" />
      </section>
    </>
  );
}
function SLA({
  regions,
  categories,
}: {
  regions: Group[];
  categories: Group[];
}) {
  const [scope, setScope] = useState("regions");
  const [query, setQuery] = useState("");
  const source = scope === "regions" ? regions : categories;
  const rows = source.filter((row) =>
    String(row.customer_state ?? row.product_category_primary)
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>SLA explorer</h1>
          <p>
            Filter safe aggregate groups; no free-text SQL and no browser access
            to cloud systems.
          </p>
        </div>
      </header>
      <section className="filters" aria-label="SLA filters">
        <label>
          Group
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="regions">Customer state</option>
            <option value="categories">Product category</option>
          </select>
        </label>
        <label>
          Find group
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g. SP or housewares"
          />
        </label>
        <button
          onClick={() => {
            setScope("regions");
            setQuery("");
          }}
        >
          Clear filters
        </button>
      </section>
      {rows.length ? (
        <section className="panel">
          <Table rows={rows} label="Filtered SLA aggregates" />
        </section>
      ) : (
        <section className="empty">
          <AlertTriangle />
          <h2>No aggregate groups match this filter.</h2>
          <p>
            Clear filters or regenerate an export with the required dimensions.
          </p>
        </section>
      )}
    </>
  );
}
function Risk({ risk }: { risk: Record<string, unknown> }) {
  const available = Boolean(risk.model_available);
  const metrics = risk.metrics as Record<string, number> | undefined;
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>Risk explorer</h1>
          <p>
            Checkout-time risk scores must exclude eventual delivery status and
            other future information.
          </p>
        </div>
      </header>
      <section className="panel risk-panel">
        <AlertTriangle size={28} />
        <div>
          <h2>
            {available
              ? `Measured model · ${String(risk.model_version)}`
              : "No measured model is attached"}
          </h2>
          <p>
            {available
              ? "Aggregate historical score bins are safe to publish; IDs and eventual outcomes remain offline."
              : String(
                  risk.message ??
                    "Train locally and regenerate exports before using risk scores.",
                )}
          </p>
        </div>
      </section>
      {available && metrics && (
        <section className="metric-grid">
          <Metric
            label="ROC-AUC"
            value={metrics.roc_auc.toFixed(3)}
            detail="held-out future period"
          />
          <Metric
            label="PR-AUC"
            value={metrics.pr_auc.toFixed(3)}
            detail="class-imbalance sensitive"
          />
          <Metric
            label="Recall"
            value={pct(metrics.recall)}
            detail={`threshold ${metrics.threshold.toFixed(2)}`}
          />
          <Metric
            label="Brier score"
            value={metrics.brier_score.toFixed(3)}
            detail={`${metrics.n.toLocaleString()} test orders`}
          />
        </section>
      )}
      <section className="definition">
        <h2>Model boundary</h2>
        <p>
          Scores are for historical, completed deliveries with valid labels.
          They do not predict canceled, lost, or unfulfilled orders, and they
          are not live operational alerts.
        </p>
      </section>
    </>
  );
}
function Triage() {
  const [count, setCount] = useState(25),
    [risk, setRisk] = useState(0.3),
    [effect, setEffect] = useState(0.2),
    [cost, setCost] = useState(8),
    [penalty, setPenalty] = useState(40);
  const result = useMemo(
    () => triage(count, risk, effect, cost, penalty),
    [count, risk, effect, cost, penalty],
  );
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>Triage simulator</h1>
          <p>
            Explore assumptions about a finite intervention capacity; this is
            not a causal estimate.
          </p>
        </div>
      </header>
      <section className="simulator">
        <form className="controls" onSubmit={(e) => e.preventDefault()}>
          <label>
            Orders selected
            <input
              type="number"
              min="0"
              value={count}
              onChange={(e) => setCount(+e.target.value)}
            />
          </label>
          <label>
            Mean late risk
            <input
              type="number"
              min="0"
              max="1"
              step=".01"
              value={risk}
              onChange={(e) => setRisk(+e.target.value)}
            />
          </label>
          <label>
            Assumed mitigation effectiveness
            <input
              type="number"
              min="0"
              max="1"
              step=".01"
              value={effect}
              onChange={(e) => setEffect(+e.target.value)}
            />
          </label>
          <label>
            Intervention cost (BRL)
            <input
              type="number"
              min="0"
              value={cost}
              onChange={(e) => setCost(+e.target.value)}
            />
          </label>
          <label>
            Avoided-penalty assumption (BRL)
            <input
              type="number"
              min="0"
              value={penalty}
              onChange={(e) => setPenalty(+e.target.value)}
            />
          </label>
        </form>
        <article className="scenario">
          <span>Illustrative scenario only</span>
          <strong>{result.avoided.toFixed(1)}</strong>
          <p>expected avoided late deliveries</p>
          <h2>{brl(result.net)}</h2>
          <p>
            expected net value = Î£ selected (p Ã— effectiveness Ã— penalty âˆ’
            cost)
          </p>
        </article>
      </section>
    </>
  );
}
function QualityPage({
  quality,
  manifest,
}: {
  quality: Quality;
  manifest: Manifest;
}) {
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>Data quality</h1>
          <p>
            Quality counters disclose what is excluded or quarantined instead of
            silently repairing it.
          </p>
        </div>
      </header>
      <section className="metric-grid">
        <Metric
          label="Label coverage"
          value={pct(quality.label_coverage)}
          detail="eligible delivered / orders placed"
        />
        <Metric
          label="Quarantined batches"
          value={String(quality.quarantined_batches)}
          detail="whole batches rejected"
          tone="risk"
        />
        <Metric
          label="Duplicate retries"
          value={String(quality.duplicate_batches)}
          detail="same immutable batch key"
        />
        <Metric
          label="Orphan outcomes"
          value={String(quality.orphan_outcomes)}
          detail="outcomes without a placed order"
        />
      </section>
      <section className="definition">
        <h2>Metric contract</h2>
        <p>{quality.definition}</p>
        <p>
          Source: {manifest.source_name}. Source period:{" "}
          {manifest.source_period}. This dashboard reads a static export, not a
          live warehouse.
        </p>
      </section>
    </>
  );
}
function About({ manifest }: { manifest: Manifest }) {
  return (
    <>
      <header className="page-heading">
        <div>
          <h1>About FulfillIQ</h1>
          <p>
            A local-first portfolio system for historical delivery SLA analysis
            and leakage-aware risk research.
          </p>
        </div>
      </header>
      <section className="about-grid">
        <article>
          <h2>Data provenance</h2>
          <p>
            {manifest.source_name} is used under CC BY-NC-SA 4.0. Raw records
            and personal identifiers are not included in this dashboard.
          </p>
          <a href={manifest.source_url}>Dataset source</a>
        </article>
        <article>
          <h2>Architecture</h2>
          <p>
            Local validation â†’ deterministic JSONL replay â†’ local curated
            files â†’ DuckDB aggregates â†’ static dashboard. S3/Lambda/Athena
            is an optional, owner-approved cloud path.
          </p>
        </article>
        <article>
          <h2>Limits</h2>
          <p>
            Brazilian historical data from 2016â€“2018 is not a current tracking
            feed. Intervention outcomes are assumptions, not causal proof.
          </p>
        </article>
      </section>
    </>
  );
}
function App() {
  const [data, setData] = useState<Awaited<
    ReturnType<typeof loadDashboard>
  > | null>(null);
  const [error, setError] = useState<string | null>(null),
    [page, setPage] = useState<Page>(() => pageFromHash(window.location.hash));
  const [open, setOpen] = useState(false),
    [mobile, setMobile] = useState(
      () => window.matchMedia("(max-width:900px)").matches,
    );
  const [tick, setTick] = useState(Date.now());
  const menu = useRef<HTMLButtonElement>(null),
    rail = useRef<HTMLElement>(null);
  const refresh = () => {
    setError(null);
    setData(null);
    loadDashboard()
      .then(setData)
      .catch(() =>
        setError(
          "The aggregate snapshot is missing, invalid, or inconsistent. Regenerate exports and retry.",
        ),
      );
  };
  useEffect(() => {
    refresh();
  }, []);
  useEffect(() => {
    const timer = setInterval(() => setTick(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    const media = window.matchMedia("(max-width:900px)");
    const sync = () => setMobile(media.matches);
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);
  useEffect(() => {
    const sync = () => setPage(pageFromHash(window.location.hash));
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  useEffect(() => {
    if (open && mobile)
      rail.current?.querySelector<HTMLButtonElement>("nav button")?.focus();
  }, [open, mobile]);
  const close = () => {
    setOpen(false);
    if (mobile) requestAnimationFrame(() => menu.current?.focus());
  };
  const navigate = (next: Page) => {
    if (next === "overview")
      window.history.replaceState(null, "", window.location.pathname);
    else window.location.hash = next;
    setPage(next);
    close();
  };
  if (error)
    return (
      <main className="failure" role="alert">
        <AlertTriangle />
        <h1>Dashboard export unavailable</h1>
        <p>{error}</p>
        <button onClick={refresh}>Retry snapshot</button>
      </main>
    );
  if (!data)
    return (
      <main className="loading" aria-busy="true">
        <Route />
        <p>Reading a versioned historical export…</p>
      </main>
    );
  const [manifest, overview, daily, regions, categories, quality, risk] = data;
  const stale = tick - Date.parse(manifest.generated_at_utc) > 36 * 3600000;
  const content = {
    overview: (
      <OverviewPage
        overview={overview}
        daily={daily}
        regions={regions}
        quality={quality}
      />
    ),
    sla: <SLA regions={regions} categories={categories} />,
    risk: <Risk risk={risk} />,
    triage: <Triage />,
    quality: <QualityPage quality={quality} manifest={manifest} />,
    about: <About manifest={manifest} />,
  }[page];
  return (
    <div className="app">
      <aside
        ref={rail}
        id="historical-navigation"
        className={open ? "open" : ""}
        hidden={mobile && !open}
        onKeyDown={(e) => {
          if (e.key === "Escape") close();
        }}
      >
        <div className="brand">
          <Route />
          <span>
            FulfillIQ<small>Historical</small>
          </span>
        </div>
        <nav aria-label="Main navigation">
          {nav.map(([id, label, Icon]) => (
            <button
              className={page === id ? "active" : ""}
              key={id}
              onClick={() => navigate(id)}
            >
              <Icon size={18} />
              {label}
            </button>
          ))}
        </nav>
        <footer>
          <span>Historical SLA intelligence</span>
          <span>v{manifest.schema_version} · static snapshot</span>
        </footer>
      </aside>
      <main>
        <div className="mobile-bar">
          <button
            ref={menu}
            aria-label={open ? "Close navigation" : "Open navigation"}
            aria-expanded={open}
            aria-controls="historical-navigation"
            onClick={() => (open ? close() : setOpen(true))}
          >
            <Menu />
          </button>
          <span>FulfillIQ Historical</span>
        </div>
        <Banner manifest={manifest} />
        {stale && (
          <p role="status" className="ops-warning">
            This export is older than 36 hours. Source data remains historical (
            {manifest.source_period}); refresh the export before comparing
            snapshots.
          </p>
        )}
        {content}
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    {window.location.pathname.startsWith("/ops") ? <OpsApp /> : <App />}
  </ErrorBoundary>,
);

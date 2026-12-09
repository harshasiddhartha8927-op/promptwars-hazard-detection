import { useEffect, useRef, useState } from "react";
import {
  CircleMarker,
  MapContainer,
  Polygon,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
} from "react-leaflet";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";
const ADMIN_TOKEN = import.meta.env.VITE_ADMIN_TOKEN || "";
const adminHeaders = ADMIN_TOKEN ? { "X-Admin-Token": ADMIN_TOKEN } : {};
const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";
const BUCHAREST_CENTER = [44.4268, 26.1025];

export default function App() {
  const [state, setState] = useState({
    hazards: [],
    vehicles: [],
    warehouses: [],
    demand_points: [],
    routes: {},
    pending_approvals: [],
  });
  const [routeStatuses, setRouteStatuses] = useState({});
  const [kpis, setKpis] = useState({
    coverage_pct: 0,
    avg_delivery_time_min: 0,
    stockout_count: 0,
    routes_avoided_due_to_hazards: 0,
  });
  const [decisions, setDecisions] = useState([]);
  const [notifications, setNotifications] = useState([]);
  const [activeTab, setActiveTab] = useState("decisions");
  const [wsConnected, setWsConnected] = useState(false);
  const [summary, setSummary] = useState("");
  const [reportText, setReportText] = useState("");
  const [reportStatus, setReportStatus] = useState("");
  const [narration, setNarration] = useState("");
  const [weatherDown, setWeatherDown] = useState(false);
  const [comparison, setComparison] = useState(null);
  const [agents, setAgents] = useState([]);
  const [showTable, setShowTable] = useState(false);
  const wsRef = useRef(null);

  const fetchKpis = async () => {
    try {
      const res = await fetch(`${API_URL}/kpis`);
      if (res.ok) setKpis(await res.json());
      const cmp = await fetch(`${API_URL}/kpis/comparison`);
      if (cmp.ok) setComparison(await cmp.json());
      const ag = await fetch(`${API_URL}/agents`);
      if (ag.ok) setAgents(await ag.json());
    } catch {
      // ignore transient fetch errors
    }
  };

  const fetchDecisions = async () => {
    try {
      const res = await fetch(`${API_URL}/decisions`);
      if (res.ok) {
        const list = await res.json();
        setDecisions(list.slice().reverse());
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    let cancelled = false;
    let reconnectTimer = null;

    const connect = () => {
      if (cancelled) return;
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        setWsConnected(true);
        fetchKpis();
        fetchDecisions();
      };

      ws.onclose = () => {
        setWsConnected(false);
        if (!cancelled) {
          reconnectTimer = setTimeout(connect, 2000);
        }
      };

      ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        const { stream, payload } = msg;

        if (stream === "state.snapshot") {
          setState(payload);
          if (payload.notifications) {
            setNotifications(payload.notifications.slice().reverse());
          }
        } else if (stream === "hazard.updated") {
          setState((prev) => ({
            ...prev,
            hazards: [
              ...prev.hazards.filter((h) => h.id !== payload.id),
              payload,
            ],
          }));
        } else if (stream === "vehicle.position") {
          setState((prev) => ({
            ...prev,
            vehicles: prev.vehicles.map((v) =>
              v.id === payload.vehicle_id
                ? { ...v, lat: payload.lat, lon: payload.lon, status: payload.status }
                : v
            ),
          }));
        } else if (stream === "route.proposed") {
          setState((prev) => ({
            ...prev,
            routes: { ...prev.routes, [payload.route_id]: payload.route },
          }));
          if (payload.rerouted) {
            setRouteStatuses((prev) => ({ ...prev, [payload.route_id]: "rerouted" }));
          }
        } else if (stream === "route.approved") {
          setRouteStatuses((prev) => ({
            ...prev,
            [payload.route_id]:
              prev[payload.route_id] === "rerouted" ? "rerouted" : "approved",
          }));
        } else if (stream === "route.rejected") {
          setRouteStatuses((prev) => ({ ...prev, [payload.route_id]: "rejected" }));
        } else if (stream === "approval.requested") {
          setState((prev) => ({
            ...prev,
            pending_approvals: [
              ...prev.pending_approvals.filter(
                (a) => a.approval_id !== payload.approval_id
              ),
              { approval_id: payload.approval_id, ...payload.order },
            ],
          }));
        } else if (stream === "approval.resolved") {
          setState((prev) => ({
            ...prev,
            pending_approvals: prev.pending_approvals.filter(
              (a) => a.approval_id !== payload.approval_id
            ),
          }));
        } else if (stream === "notification.sent") {
          setNotifications((prev) => [payload, ...prev].slice(0, 100));
        } else if (stream === "system.degraded") {
          setWeatherDown(Boolean(payload.degraded));
        }

        if (stream !== "vehicle.position" && stream !== "state.snapshot") {
          fetchKpis();
          fetchDecisions();
        }
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (wsRef.current) wsRef.current.close();
    };
  }, []);

  const triggerHazard = async () => {
    await fetch(`${API_URL}/scenario/trigger-hazard`, { method: "POST" });
  };

  const resetScenario = async () => {
    setRouteStatuses({});
    setNotifications([]);
    await fetch(`${API_URL}/scenario/reset`, { method: "POST" });
    const res = await fetch(`${API_URL}/state`);
    if (res.ok) setState(await res.json());
    fetchKpis();
    fetchDecisions();
  };

  const toggleWeather = async () => {
    const next = !weatherDown;
    setWeatherDown(next);
    await fetch(`${API_URL}/scenario/weather-down?down=${next}`, { method: "POST" });
  };

  const runScenarioScript = async () => {
    setNarration("Step 1/5: Normal operations — vehicles dispatched to demand zones.");
    await resetScenario();
    await new Promise((r) => setTimeout(r, 1500));
    setNarration("Step 2/5: T+60s Flood hazard detected on Dambovita bridge!");
    await triggerHazard();
    await new Promise((r) => setTimeout(r, 1500));
    setNarration("Step 3/5: Route Safety rejected unsafe legs; Dispatcher rerouted around flood.");
    await new Promise((r) => setTimeout(r, 1500));
    setNarration("Step 4/5: Warehouse shortfall detected — check Approvals tab to approve restock.");
    await new Promise((r) => setTimeout(r, 1500));
    setNarration("Step 5/5: Recovery complete — hospital and shelters served.");
  };

  const resolveApproval = async (id, approve) => {
    await fetch(`${API_URL}/approvals/${id}/${approve ? "approve" : "reject"}`, {
      method: "POST",
    });
  };

  const fetchSummary = async () => {
    try {
      const res = await fetch(`${API_URL}/summary`);
      if (res.ok) {
        const data = await res.json();
        setSummary(data.summary);
      }
    } catch {
      // ignore
    }
  };

  const submitFieldReport = async (e) => {
    e.preventDefault();
    if (!reportText.trim()) return;
    const res = await fetch(`${API_URL}/field-reports`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: reportText }),
    });
    if (res.ok) {
      setReportStatus("Accepted");
      setReportText("");
    } else {
      const err = await res.json().catch(() => ({}));
      setReportStatus(err.detail || "Rejected");
    }
  };

  const vehicleMap = Object.fromEntries(state.vehicles.map((v) => [v.id, v]));

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>
      <header className="top-bar">
        <div className="brand">
          <span>Disaster Swarm</span>
          <span className={`ws-badge ${wsConnected ? "ws-connected" : "ws-disconnected"}`}>
            {wsConnected ? "WS Connected" : "WS Reconnecting..."}
          </span>
        </div>

        <div className="kpi-strip">
          <div className="kpi-card">
            <div className="kpi-label">Coverage</div>
            <div className="kpi-value">{kpis.coverage_pct}%</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Avg Delivery</div>
            <div className="kpi-value">{kpis.avg_delivery_time_min} sim min</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Stockouts</div>
            <div className="kpi-value">{kpis.stockout_count}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Routes Avoided</div>
            <div className="kpi-value">{kpis.routes_avoided_due_to_hazards}</div>
          </div>
        </div>

        <div className="controls">
          <button className="btn btn-secondary" onClick={() => setShowTable((s) => !s)}>
            {showTable ? "Show map" : "Show data table"}
          </button>
          <button className="btn btn-secondary" onClick={runScenarioScript}>
            Scenario script
          </button>
          <button className="btn btn-secondary" onClick={toggleWeather}>
            {weatherDown ? "Restore weather" : "Weather feed down"}
          </button>
          <button className="btn btn-danger" onClick={triggerHazard}>
            Trigger flood now
          </button>
          <button className="btn btn-secondary" onClick={resetScenario}>
            Reset scenario
          </button>
        </div>
      </header>

      {weatherDown && (
        <div role="alert" style={{ background: "#b45309", color: "#fff", padding: "6px 16px", fontSize: 13, fontWeight: 600 }}>
          DEGRADED MODE: Weather feed down — using cached hazard data.
        </div>
      )}
      {narration && (
        <div role="status" aria-live="polite" style={{ background: "#1d4ed8", color: "#fff", padding: "6px 16px", fontSize: 13, fontWeight: 600 }}>
          {narration}
        </div>
      )}

      <main id="main-content" className="main-content">
        <div className="map-wrap">
          {showTable ? (
            <div style={{ padding: 16, overflowY: "auto", height: "100%" }}>
              <h2>Live Operational Data Table</h2>
              <table style={{ width: "100%", borderCollapse: "collapse", marginTop: 8, fontSize: 13 }}>
                <thead>
                  <tr style={{ borderBottom: "1px solid #334155", textAlign: "left" }}>
                    <th>ID</th><th>Type</th><th>Status / Priority</th><th>Position</th>
                  </tr>
                </thead>
                <tbody>
                  {state.vehicles.map((v) => (
                    <tr key={v.id} style={{ borderBottom: "1px solid #1e293b" }}>
                      <td>{v.id}</td><td>Vehicle</td><td>{v.status}</td><td>{v.lat.toFixed(4)}, {v.lon.toFixed(4)}</td>
                    </tr>
                  ))}
                  {state.demand_points.map((dp) => (
                    <tr key={dp.id} style={{ borderBottom: "1px solid #1e293b" }}>
                      <td>{dp.id}</td><td>{dp.priority >= 5 ? "Hospital" : "Demand"}</td><td>P{dp.priority}</td><td>{dp.lat.toFixed(4)}, {dp.lon.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
          <>
          <MapContainer
            center={BUCHAREST_CENTER}
            zoom={12}
            style={{ height: "100%", width: "100%" }}
          >
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />

            {state.hazards.map((h) => (
              <Polygon
                key={h.id}
                positions={h.polygon}
                pathOptions={{ color: "#ef4444", fillColor: "#ef4444", fillOpacity: 0.35 }}
              >
                <Popup>
                  <strong>{h.id}</strong>
                  <br />
                  Type: {h.type} | Severity: {h.severity}
                </Popup>
              </Polygon>
            ))}

            {state.warehouses.map((w) => (
              <CircleMarker
                key={w.id}
                center={[w.lat, w.lon]}
                radius={8}
                pathOptions={{ color: "#3b82f6", fillColor: "#60a5fa", fillOpacity: 0.9 }}
              >
                <Tooltip>{w.id} (Warehouse)</Tooltip>
                <Popup>
                  <strong>Warehouse {w.id}</strong>
                  <br />
                  Stock: {JSON.stringify(w.stock)}
                </Popup>
              </CircleMarker>
            ))}

            {state.demand_points.map((dp) => {
              const isHospital = dp.priority >= 5;
              const delivered = dp.delivered || {};
              return (
                <CircleMarker
                  key={dp.id}
                  center={[dp.lat, dp.lon]}
                  radius={isHospital ? 10 : 7}
                  pathOptions={{
                    color: isHospital ? "#f43f5e" : "#eab308",
                    fillColor: isHospital ? "#fb7185" : "#fde047",
                    fillOpacity: 0.9,
                  }}
                >
                  <Tooltip>{dp.id} ({isHospital ? "Hospital" : "Demand"})</Tooltip>
                  <Popup>
                    <strong>{dp.id}</strong> (Priority {dp.priority})
                    <br />
                    Remaining: {JSON.stringify(dp.needs)}
                    <br />
                    Delivered: {JSON.stringify(delivered)}
                  </Popup>
                </CircleMarker>
              );
            })}

            {state.vehicles.map((v) => (
              <CircleMarker
                key={v.id}
                center={[v.lat, v.lon]}
                radius={6}
                pathOptions={{ color: "#10b981", fillColor: "#34d399", fillOpacity: 1 }}
              >
                <Tooltip>{v.id} ({v.status})</Tooltip>
                <Popup>
                  <strong>{v.id}</strong> ({v.status})
                  <br />
                  Cap: {v.capacity_kg} kg
                </Popup>
              </CircleMarker>
            ))}

            {Object.entries(state.routes).map(([vid, route]) => {
              const veh = vehicleMap[vid];
              if (!veh || !route.stops || route.stops.length === 0) return null;
              const positions = [[veh.lat, veh.lon]];
              for (const stop of route.stops) {
                if (stop.waypoints) {
                  for (const wp of stop.waypoints) {
                    positions.push(wp);
                  }
                }
                positions.push([stop.lat, stop.lon]);
              }
              const status = routeStatuses[vid] || "approved";
              const color =
                status === "rejected"
                  ? "#ef4444"
                  : status === "rerouted"
                  ? "#f97316"
                  : "#22c55e";
              return (
                <Polyline
                  key={vid}
                  positions={positions}
                  pathOptions={{
                    color,
                    weight: 3,
                    dashArray: status === "rejected" ? "6 6" : undefined,
                  }}
                />
              );
            })}
          </MapContainer>
          <div className="map-legend">
            <div className="legend-item"><span className="legend-dot" style={{ background: "#60a5fa" }} /> Warehouse</div>
            <div className="legend-item"><span className="legend-dot" style={{ background: "#fb7185" }} /> Hospital (P5)</div>
            <div className="legend-item"><span className="legend-dot" style={{ background: "#fde047" }} /> Demand Point</div>
            <div className="legend-item"><span className="legend-dot" style={{ background: "#34d399" }} /> Vehicle</div>
            <div className="legend-item"><span className="legend-dot" style={{ background: "#ef4444" }} /> Flood Hazard</div>
            <div className="legend-item"><span className="legend-line" style={{ background: "#22c55e" }} /> Approved Route</div>
            <div className="legend-item"><span className="legend-line" style={{ background: "#f97316" }} /> Rerouted</div>
            <div className="legend-item"><span className="legend-line" style={{ borderTop: "3px dashed #ef4444" }} /> Rejected</div>
          </div>
          </>
          )}
        </div>

        <aside className="sidebar" aria-label="Operations sidebar">
          <div className="tabs" role="tablist" aria-label="Sidebar views">
            <button
              className={`tab ${activeTab === "decisions" ? "active" : ""}`}
              onClick={() => setActiveTab("decisions")}
            >
              Decisions ({decisions.length})
            </button>
            <button
              className={`tab ${activeTab === "approvals" ? "active" : ""}`}
              onClick={() => setActiveTab("approvals")}
            >
              Approvals ({state.pending_approvals.length})
            </button>
            <button
              className={`tab ${activeTab === "notifications" ? "active" : ""}`}
              onClick={() => setActiveTab("notifications")}
            >
              Comms ({notifications.length})
            </button>
            <button
              className={`tab ${activeTab === "agents" ? "active" : ""}`}
              onClick={() => setActiveTab("agents")}
            >
              Agents ({agents.length})
            </button>
          </div>

          <div className="tab-body">
            <div className="log-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong>Situation Summary</strong>
                <button className="btn btn-secondary" onClick={fetchSummary}>Refresh</button>
              </div>
              <div style={{ marginTop: 6, fontSize: 12, color: "#cbd5e1" }}>
                {summary || "Click Refresh for command briefing."}
              </div>
            </div>

            <form className="log-card" onSubmit={submitFieldReport}>
              <strong>Field Report</strong>
              <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
                <input
                  value={reportText}
                  onChange={(e) => setReportText(e.target.value)}
                  placeholder="e.g. no water in dp-hospital-1, 40 people"
                  style={{ flex: 1, padding: "4px 8px", borderRadius: 4, border: "1px solid #334155", background: "#1e293b", color: "#fff" }}
                />
                <button className="btn btn-approve" type="submit">Send</button>
              </div>
              {reportStatus && <div style={{ marginTop: 4, fontSize: 11, color: "#94a3b8" }}>{reportStatus}</div>}
            </form>

            {comparison && (
              <div className="log-card">
                <strong>Baseline vs Swarm</strong>
                <div style={{ fontSize: 12, marginTop: 4, color: "#cbd5e1" }}>
                  Naive: {comparison.naive_baseline.coverage_pct}% cov, {comparison.naive_baseline.routes_avoided_due_to_hazards} avoided
                  <br />
                  Swarm: {comparison.swarm.coverage_pct}% cov, {comparison.swarm.routes_avoided_due_to_hazards} avoided
                </div>
              </div>
            )}

            {activeTab === "decisions" &&
              decisions.map((d, idx) => (
                <div key={idx} className="log-card">
                  <div className="agent-badge">{d.agent}</div>
                  <div>{d.reasoning}</div>
                </div>
              ))}

            {activeTab === "approvals" &&
              (state.pending_approvals.length === 0 ? (
                <div className="log-card">No pending approvals.</div>
              ) : (
                state.pending_approvals.map((a) => (
                  <div key={a.approval_id} className="log-card">
                    <div>
                      <strong>{a.approval_id}</strong> — {a.quantity} {a.item} ($
                      {a.total_cost_usd})
                    </div>
                    <div className="controls" style={{ marginTop: 8 }}>
                      <button
                        className="btn btn-approve"
                        onClick={() => resolveApproval(a.approval_id, true)}
                      >
                        Approve
                      </button>
                      <button
                        className="btn btn-reject"
                        onClick={() => resolveApproval(a.approval_id, false)}
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                ))
              ))}

            {activeTab === "notifications" &&
              notifications.map((n, idx) => (
                <div key={idx} className="log-card">
                  <div className="agent-badge">{n.channel}</div>
                  <div>
                    <strong>{n.recipient}</strong>: {n.message}
                  </div>
                </div>
              ))}

            {activeTab === "agents" &&
              agents.map((a) => (
                <div key={a.name} className="log-card">
                  <div className="agent-badge">{a.name} ({a.status})</div>
                  <div style={{ fontSize: 12 }}>{a.role}</div>
                  <div style={{ fontSize: 11, color: "#94a3b8", marginTop: 4 }}>
                    Last: {a.last_event} | Handled: {a.messages_handled}
                  </div>
                </div>
              ))}
          </div>
        </aside>
      </main>
    </div>
  );
}

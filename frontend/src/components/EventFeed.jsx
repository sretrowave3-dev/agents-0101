import React, { useState } from "react";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "dialogue", label: "Dialogue" },
  { id: "tools", label: "Tools / Web" },
  { id: "artifact", label: "Artifacts" },
  { id: "starred", label: "Starred ★" },
  { id: "system", label: "Router / Gate" },
];

export default function EventFeed({ events = [], zones = [], onSelectAgent }) {
  const [filter, setFilter] = useState("all");
  const [showThoughts, setShowThoughts] = useState(true);
  const zoneMap = Object.fromEntries(zones.map((z) => [z.id, z.name]));

  const filtered = [...events].reverse().filter((ev) => {
    if (filter === "dialogue") return ["speech", "whisper", "dm", "human", "emergent", "ceremony", "echo"].includes(ev.type);
    if (filter === "tools") return ["tool", "web", "mcp", "music", "github", "discovery", "world_edit"].includes(ev.type);
    if (filter === "artifact") return ev.type === "artifact";
    if (filter === "starred") return ev.starred || ["emergent", "ceremony", "echo"].includes(ev.type);
    if (filter === "system") return ["router", "guardrail", "rule", "system"].includes(ev.type);
    return true;
  });

  return (
    <>
      <div className="filter-row">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            className={`small ${filter === f.id ? "primary" : ""}`}
            onClick={() => setFilter(f.id)}
          >
            {f.label}
          </button>
        ))}
        <label style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, color: "var(--text-dim)", cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={showThoughts}
            onChange={(e) => setShowThoughts(e.target.checked)}
            style={{ width: "auto" }}
          />
          Thoughts
        </label>
      </div>

      {filtered.length === 0 && (
        <div className="card muted" style={{ textAlign: "center", padding: 20 }}>
          No events yet for this filter. Open <strong>Dev Console → World &amp; Agents</strong> to start the simulation or run 1 tick!
        </div>
      )}

      {filtered.map((ev) => (
        <div
          key={ev.id}
          className={`event-item type-${ev.type} ${ev.starred ? "starred" : ""}`}
        >
          <div className="event-head">
            <span className="row" style={{ gap: 6 }}>
              {ev.starred && <span style={{ color: "var(--amber)" }}>★</span>}
              <strong
                style={{ cursor: ev.agent_id && ev.agent_id !== "human" ? "pointer" : "default" }}
                onClick={() => {
                  if (ev.agent_id && ev.agent_id !== "human") onSelectAgent(ev.agent_id);
                }}
              >
                {ev.agent_name}
              </strong>
              {(ev.type === "whisper" || ev.type === "dm") && (
                <span className="badge">→ {ev.metadata?.target_name || ev.target_agent_id}</span>
              )}
              <span className="badge">{ev.type}</span>
              {ev.metadata?.react_steps > 0 && (
                <span className="badge">{ev.metadata.react_steps} step{ev.metadata.react_steps > 1 ? "s" : ""}</span>
              )}
              {ev.is_local && <span className="badge local_fallback">local qwen</span>}
            </span>
            <span className="event-meta">
              T{ev.tick}
              {ev.zone_id && zoneMap[ev.zone_id] ? ` · ${zoneMap[ev.zone_id]}` : ""}
            </span>
          </div>

          <div style={{ whiteSpace: "pre-wrap" }}>{ev.message}</div>

          {showThoughts && ev.thought && (
            <div className="thought-box">💭 {ev.thought}</div>
          )}

          {ev.provider_used && (
            <div className="event-meta" style={{ marginTop: 4 }}>
              via {ev.provider_used}
              {ev.model_used ? ` · ${ev.model_used}` : ""}
            </div>
          )}
        </div>
      ))}
    </>
  );
}

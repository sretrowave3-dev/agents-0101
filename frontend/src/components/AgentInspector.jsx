import React, { useEffect, useState } from "react";
import { api } from "../api.js";

export default function AgentInspector({
  agents = [],
  zones = [],
  selectedAgentId,
  onSelectAgent,
  isDevAuthed = false,
  onWorldRefresh,
}) {
  const agent = agents.find((a) => a.id === selectedAgentId) || agents[0];
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const [draft, setDraft] = useState({});

  useEffect(() => {
    setEditing(false);
    setErr("");
    if (agent) {
      setDraft({
        current_project: agent.current_project || "",
        goals: (agent.goals || []).join("\n"),
        todo_list: (agent.todo_list || []).join("\n"),
        private_notes: agent.private_notes || "",
        knowledge_domain: agent.knowledge_domain || "",
        preferred_model_tier: agent.preferred_model_tier || "auto",
        preferred_model: agent.preferred_model || "",
        temperature: agent.temperature ?? "",
        zone_id: agent.zone_id || "",
      });
    }
  }, [agent?.id]);

  if (!agent) return <div className="card muted">No agents currently in the world.</div>;
  const zoneMap = Object.fromEntries(zones.map((z) => [z.id, z]));
  const agentMap = Object.fromEntries(agents.map((a) => [a.id, a]));
  const curZone = zoneMap[agent.zone_id];

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    setErr("");
    try {
      const payload = {
        current_project: draft.current_project,
        goals: draft.goals.split("\n").map((s) => s.trim()).filter(Boolean),
        todo_list: draft.todo_list.split("\n").map((s) => s.trim()).filter(Boolean),
        private_notes: draft.private_notes,
        knowledge_domain: draft.knowledge_domain,
        preferred_model_tier: draft.preferred_model_tier,
        preferred_model: draft.preferred_model,
        zone_id: draft.zone_id,
      };
      if (draft.temperature !== "" && !Number.isNaN(Number(draft.temperature))) {
        payload.temperature = Number(draft.temperature);
      }
      await api.updateAgent(agent.id, payload);
      setEditing(false);
      if (onWorldRefresh) await onWorldRefresh();
    } catch (ex) {
      setErr(ex.message || "Failed to save agent.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="agent-chips">
        {agents.map((a) => (
          <button
            key={a.id}
            className={`agent-chip ${a.id === agent.id ? "active" : ""}`}
            onClick={() => onSelectAgent(a.id)}
          >
            <span style={{ color: a.color }}>{a.avatar_emoji}</span>
            {a.name}
          </button>
        ))}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
          <div>
            <div style={{ fontSize: 16, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
              <span style={{ color: agent.color }}>{agent.avatar_emoji}</span>
              {agent.name}
            </div>
            <div className="dim" style={{ fontSize: 12 }}>{agent.role}</div>
          </div>
          <div className="row" style={{ gap: 6 }}>
            <span className="pill">{agent.mood}</span>
            {isDevAuthed && (
              <button className="small" onClick={() => setEditing((v) => !v)}>
                {editing ? "Cancel" : "Edit"}
              </button>
            )}
          </div>
        </div>

        <p style={{ margin: "10px 0 6px", color: "var(--text-dim)" }}>{agent.persona}</p>

        <div className="row" style={{ gap: 6, marginTop: 8, flexWrap: "wrap" }}>
          <span className="badge">{curZone ? `${curZone.icon} ${curZone.name}` : agent.zone_id}</span>
          {agent.knowledge_domain && <span className="badge">{agent.knowledge_domain}</span>}
          <span className="badge">tier: {agent.preferred_model_tier || "auto"}</span>
          {agent.temperature != null && <span className="badge">temp: {agent.temperature}</span>}
          <span className="badge">msgs: {agent.messages_sent}</span>
          <span className="badge">artifacts: {agent.artifacts_created}</span>
        </div>

        {agent.last_provider_used && (
          <div className="event-meta" style={{ marginTop: 8 }}>
            Last turn: {agent.last_provider_used} ({agent.last_model_used})
          </div>
        )}
      </div>

      {editing && (
        <form className="card" onSubmit={handleSave} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase" }}>
            Edit Agent Plan &amp; Asymmetry
          </div>
          {err && <div className="pill bad">{err}</div>}
          <label className="dim" style={{ fontSize: 11 }}>Zone
            <select value={draft.zone_id} onChange={(e) => setDraft({ ...draft, zone_id: e.target.value })}>
              {zones.map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}
            </select>
          </label>
          <label className="dim" style={{ fontSize: 11 }}>Current Project
            <input value={draft.current_project} onChange={(e) => setDraft({ ...draft, current_project: e.target.value })} />
          </label>
          <label className="dim" style={{ fontSize: 11 }}>Knowledge Domain
            <input value={draft.knowledge_domain} onChange={(e) => setDraft({ ...draft, knowledge_domain: e.target.value })} />
          </label>
          <div className="row" style={{ gap: 8 }}>
            <label className="dim" style={{ fontSize: 11, flex: 1 }}>Model Tier
              <select value={draft.preferred_model_tier} onChange={(e) => setDraft({ ...draft, preferred_model_tier: e.target.value })}>
                <option value="auto">auto</option>
                <option value="fast">fast</option>
                <option value="strong">strong</option>
              </select>
            </label>
            <label className="dim" style={{ fontSize: 11, flex: 1 }}>Temp
              <input value={draft.temperature} onChange={(e) => setDraft({ ...draft, temperature: e.target.value })} placeholder="0.4–1.0" />
            </label>
          </div>
          <label className="dim" style={{ fontSize: 11 }}>Preferred Model (optional)
            <input value={draft.preferred_model} onChange={(e) => setDraft({ ...draft, preferred_model: e.target.value })} placeholder="e.g. gemini-4-hydrogen" />
          </label>
          <label className="dim" style={{ fontSize: 11 }}>Goals (one per line)
            <textarea rows={3} value={draft.goals} onChange={(e) => setDraft({ ...draft, goals: e.target.value })} />
          </label>
          <label className="dim" style={{ fontSize: 11 }}>Todo List (one per line)
            <textarea rows={3} value={draft.todo_list} onChange={(e) => setDraft({ ...draft, todo_list: e.target.value })} />
          </label>
          <label className="dim" style={{ fontSize: 11 }}>Private Notes
            <textarea rows={3} value={draft.private_notes} onChange={(e) => setDraft({ ...draft, private_notes: e.target.value })} />
          </label>
          <button type="submit" className="primary small" disabled={saving}>
            {saving ? "Saving…" : "Save Agent"}
          </button>
        </form>
      )}

      {agent.last_thought && (
        <div className="card">
          <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em" }}>
            Private Inner Thought (reasoning_content)
          </div>
          <div className="thought-box" style={{ marginTop: 6 }}>{agent.last_thought}</div>
        </div>
      )}

      <div className="card">
        <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
          Project &amp; Todo
        </div>
        <div style={{ fontSize: 12.5, marginBottom: 6 }}>
          <strong>Project:</strong> {agent.current_project || <span className="muted">(none)</span>}
        </div>
        <ul style={{ margin: 0, paddingLeft: 18, color: "var(--text-dim)" }}>
          {(agent.todo_list || []).length === 0 ? (
            <li className="muted">No active todo items.</li>
          ) : (
            (agent.todo_list || []).map((t, i) => (
              <li key={i} style={{ marginBottom: 3 }}>{t}</li>
            ))
          )}
        </ul>
        {agent.private_notes && (
          <div className="thought-box" style={{ marginTop: 8 }}>{agent.private_notes}</div>
        )}
      </div>

      <div className="card">
        <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
          Goals
        </div>
        <ul style={{ margin: 0, paddingLeft: 18, color: "var(--text-dim)" }}>
          {(agent.goals || []).map((g, i) => (
            <li key={i} style={{ marginBottom: 3 }}>{g}</li>
          ))}
        </ul>
      </div>

      {(agent.inbox || []).length > 0 && (
        <div className="card">
          <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
            Cross-Zone Inbox ({agent.inbox.length})
          </div>
          {[...agent.inbox].reverse().slice(0, 5).map((m, i) => (
            <div key={i} style={{ marginBottom: 6, fontSize: 12, color: "var(--text-dim)" }}>
              <strong>{m.from_name}</strong> · <em>{m.subject || "DM"}</em> (T{m.tick}): {m.message}
            </div>
          ))}
        </div>
      )}

      <div className="card">
        <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
          Relationships
        </div>
        {Object.keys(agent.relationships || {}).length === 0 ? (
          <div className="muted">Still meeting everyone.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {Object.entries(agent.relationships).map(([oid, score]) => {
              const other = agentMap[oid];
              const pct = Math.max(4, Math.min(100, (Number(score) / 10) * 100));
              return (
                <div key={oid} className="row" style={{ gap: 8 }}>
                  <span style={{ width: 70, fontSize: 12 }}>{other ? other.name : oid}</span>
                  <div className="rel-bar-track">
                    <div className="rel-bar-fill" style={{ width: `${pct}%` }} />
                  </div>
                  <span className="event-meta">{Number(score).toFixed(1)}</span>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="card">
        <div className="dim" style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
          Recent Memories ({(agent.memory_log || agent.recent_memories || []).length})
        </div>
        <ul style={{ margin: 0, paddingLeft: 18, color: "var(--text-dim)" }}>
          {[...(agent.recent_memories || [])].reverse().slice(0, 10).map((m, i) => (
            <li key={i} style={{ marginBottom: 4 }}>{m}</li>
          ))}
        </ul>
      </div>
    </>
  );
}

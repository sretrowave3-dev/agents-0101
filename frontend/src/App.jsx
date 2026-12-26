import React, { useEffect, useState } from "react";
import { api, connectWebSocket, getDevToken, setDevToken } from "./api.js";
import WorldCanvas from "./components/WorldCanvas.jsx";
import EventFeed from "./components/EventFeed.jsx";
import AgentInspector from "./components/AgentInspector.jsx";
import ArtifactsPanel from "./components/ArtifactsPanel.jsx";
import WorkspacePanel from "./components/WorkspacePanel.jsx";
import SecurityPanel from "./components/SecurityPanel.jsx";
import DevConsole from "./components/DevConsole.jsx";

export default function App() {
  const [world, setWorld] = useState(null);
  const [sideTab, setSideTab] = useState("feed");
  const [selectedAgentId, setSelectedAgentId] = useState("lyra");
  const [showDev, setShowDev] = useState(false);
  const [isDevAuthed, setIsDevAuthed] = useState(false);

  const [humanZone, setHumanZone] = useState("commons");
  const [humanTarget, setHumanTarget] = useState("");
  const [humanText, setHumanText] = useState("");
  const [sendingHuman, setSendingHuman] = useState(false);
  const [inspiring, setInspiring] = useState("");
  const [wsConnected, setWsConnected] = useState(false);
  const [liveSecurity, setLiveSecurity] = useState(null);

  const refreshWorld = async () => {
    try {
      const data = await api.getWorld();
      setWorld(data);
      if (data?.zones?.length && !data.zones.some((z) => z.id === humanZone)) {
        setHumanZone(data.zones[0].id);
      }
    } catch {
      // backend might still be booting
    }
  };

  useEffect(() => {
    refreshWorld();
    if (getDevToken()) {
      api.devMe()
        .then(() => setIsDevAuthed(true))
        .catch(() => {
          setDevToken("");
          setIsDevAuthed(false);
        });
    }

    let ws = null;
    let retryTimer = null;
    const connect = () => {
      ws = connectWebSocket((msg) => {
        setWsConnected(true);
        if (msg.type === "snapshot") {
          setWorld((prev) => ({ ...(prev || {}), ...msg.data }));
        } else if (msg.type === "gdrive") {
          setWorld((prev) => (prev ? { ...prev, gdrive: msg.data } : prev));
        } else if (msg.type === "router") {
          setWorld((prev) => (prev ? { ...prev, router_summary: msg.data } : prev));
        } else if (msg.type === "security") {
          setLiveSecurity(msg.data);
          setWorld((prev) => (prev ? { ...prev, security: { shield: msg.data.shield, aegis_ai: msg.data.aegis_ai } } : prev));
        } else if (msg.type === "human_pos") {
          setWorld((prev) => (prev ? { ...prev, human_pos: msg.data } : prev));
          if (msg.data?.zone_id) setHumanZone(msg.data.zone_id);
        } else if (msg.type === "event") {
          setWorld((prev) => {
            if (!prev) return prev;
            const exists = (prev.events || []).some((e) => e.id === msg.data.id);
            if (exists) return prev;
            return { ...prev, events: [...(prev.events || []).slice(-119), msg.data] };
          });
        }
      });
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => {
        setWsConnected(false);
        retryTimer = setTimeout(connect, 2500);
      };
    };
    connect();
    return () => {
      if (retryTimer) clearTimeout(retryTimer);
      if (ws) ws.close();
    };
  }, []);

  const handleSelectAgent = (id) => {
    setSelectedAgentId(id);
    setSideTab("agent");
  };

  const handleSendHuman = async (e) => {
    e.preventDefault();
    if (!humanText.trim()) return;
    setSendingHuman(true);
    try {
      await api.sendHumanMessage({
        message: humanText.trim(),
        zone_id: humanZone,
        target_agent_id: humanTarget || null,
        sender_name: "Observer",
      });
      setHumanText("");
    } finally {
      setSendingHuman(false);
    }
  };

  const handleMoveHuman = async (x, y) => {
    try {
      const res = await api.moveHuman({ x, y });
      if (res?.human_pos?.zone_id) setHumanZone(res.human_pos.zone_id);
    } catch {
      // ignore transient network errors during walking
    }
  };

  const handleInspire = async (kind) => {
    setInspiring(kind);
    try {
      await api.inspireWorld(kind);
      if (kind === "music" || kind === "painting" || kind === "echo") {
        setSideTab("artifacts");
      }
      await refreshWorld();
    } finally {
      setInspiring("");
    }
  };

  const rs = world?.router_summary || {};
  const gd = world?.gdrive || {};
  const secShield = liveSecurity?.shield || world?.security?.shield || {};
  const secLevel = secShield.threat_level || "GREEN";
  const pendingCount = world?.pending_approvals_count || 0;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">◈</div>
          <div>
            <div className="brand-title">{world?.world_name || "Open Commons"}</div>
            <div className="brand-sub">
              Multi-Agent Meta World · Tick {world?.tick ?? 0} · {world?.max_react_steps ?? 5} ReAct steps/turn
            </div>
          </div>
        </div>

        <div className="status-strip">
          <span className={`pill ${wsConnected ? "good" : "bad"}`}>
            <span className={`dot ${wsConnected ? "good" : "bad"}`} />
            {world?.running ? "Live" : "Paused"}
            {world?.demo_mode ? " (Demo)" : ""}
          </span>

          <span
            className={`pill mono ${rs.using_local_fallback ? "warn" : rs.active_chat_provider ? "good" : "bad"}`}
            title={`Fast tier: ${rs.active_fast_model || "n/a"} | Strong tier: ${rs.active_strong_model || "n/a"}`}
          >
            <span className={`dot ${rs.using_local_fallback ? "warn" : rs.active_chat_provider ? "good" : "bad"}`} />
            {rs.active_chat_provider
              ? `${rs.using_local_fallback ? (rs.cloud_chat_exhausted > 0 ? "CLOUD 403/EXHAUSTED → QWEN" : "LOCAL QWEN") : rs.active_chat_provider.split(" ")[0]} · ${rs.active_chat_model?.split("/").pop()}`
              : "No active AI"}
          </span>

          <span className={`pill ${gd.connected ? "good" : ""}`}>
            Drive: {gd.connected ? "Synced" : "Setup"}
          </span>

          <button
            className={`small ${secLevel === "RED" ? "danger" : secLevel === "AMBER" ? "amber" : ""}`}
            style={secLevel === "GREEN" ? { borderColor: "rgba(104, 211, 145, 0.4)", color: "#9ae6b4" } : undefined}
            onClick={() => setSideTab("security")}
            title="Open Active Security Shield & Aegis Guard AI"
          >
            🛡 {secShield.lockdown ? "LOCKDOWN" : `Aegis: ${secLevel}`}
          </button>

          {pendingCount > 0 && (
            <button className="small amber" onClick={() => setShowDev(true)}>
              ⚠ {pendingCount} Guardrail Approval{pendingCount > 1 ? "s" : ""}
            </button>
          )}

          <button className={isDevAuthed ? "primary" : ""} onClick={() => setShowDev(true)}>
            {isDevAuthed ? "🛠 Dev Console" : "🔒 Dev Login"}
          </button>
        </div>
      </header>

      <main className="workspace">
        <section className="stage-col">
          <div className="canvas-card">
            <div className="canvas-overlay">
              <div className="row" style={{ gap: 6 }}>
                <div className="pill">
                  {world?.agents?.length || 0} Agents · {world?.artifacts?.length || 0} Artifacts · {world?.bonds?.length || 0} Bonds
                </div>
                <div className="pill" style={{ fontSize: 11 }}>
                  WASD / Click to walk
                </div>
              </div>
              {world?.last_error && (
                <div className="pill bad" style={{ maxWidth: 420, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {world.last_error}
                </div>
              )}
            </div>
            <WorldCanvas
              world={world}
              selectedAgentId={selectedAgentId}
              onSelectAgent={handleSelectAgent}
              onMoveHuman={handleMoveHuman}
            />
          </div>

          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <button className="small amber" disabled={Boolean(inspiring)} onClick={() => handleInspire("music")}>
              {inspiring === "music" ? "Composing WAV…" : "♪ Compose Song (.wav)"}
            </button>
            <button className="small" style={{ borderColor: "rgba(246, 135, 179, 0.45)", color: "#fbb6ce" }} disabled={Boolean(inspiring)} onClick={() => handleInspire("painting")}>
              {inspiring === "painting" ? "Painting SVG…" : "🎨 Paint Picture (.svg)"}
            </button>
            <button className="small" style={{ borderColor: "rgba(79, 209, 197, 0.45)", color: "#81e6d9" }} disabled={Boolean(inspiring)} onClick={() => handleInspire("gathering")}>
              ◈ Gather at Lake
            </button>
            <button className="small" style={{ borderColor: "rgba(154, 230, 180, 0.45)", color: "#9ae6b4" }} disabled={Boolean(inspiring)} onClick={() => handleInspire("echo")}>
              ✦ Awaken Echo
            </button>
          </div>

          <form className="human-bar" onSubmit={handleSendHuman}>
            <select value={humanZone} onChange={(e) => setHumanZone(e.target.value)} title="Zone to speak in">
              {(world?.zones || []).map((z) => (
                <option key={z.id} value={z.id}>{z.icon} {z.name}</option>
              ))}
            </select>
            <select value={humanTarget} onChange={(e) => setHumanTarget(e.target.value)} title="Public or whisper">
              <option value="">Speak to zone</option>
              {(world?.agents || []).map((a) => (
                <option key={a.id} value={a.id}>Whisper → {a.name}</option>
              ))}
            </select>
            <input
              value={humanText}
              onChange={(e) => setHumanText(e.target.value)}
              placeholder="Step into the world as Observer — say something to the agents…"
            />
            <button type="submit" className="primary" disabled={sendingHuman || !humanText.trim()}>
              Send
            </button>
          </form>
        </section>

        <aside className="side-col">
          <div className="tab-row">
            <button className={`tab-btn ${sideTab === "feed" ? "active" : ""}`} onClick={() => setSideTab("feed")}>
              Live Feed ({world?.events?.length || 0})
            </button>
            <button className={`tab-btn ${sideTab === "agent" ? "active" : ""}`} onClick={() => setSideTab("agent")}>
              Agent
            </button>
            <button className={`tab-btn ${sideTab === "artifacts" ? "active" : ""}`} onClick={() => setSideTab("artifacts")}>
              Artifacts ({world?.artifacts?.length || 0})
            </button>
            <button className={`tab-btn ${sideTab === "workspace" ? "active" : ""}`} onClick={() => setSideTab("workspace")}>
              Tools
            </button>
            <button className={`tab-btn ${sideTab === "security" ? "active" : ""}`} onClick={() => setSideTab("security")}>
              🛡 Sec
            </button>
          </div>
          <div className="side-body">
            {sideTab === "feed" && (
              <EventFeed
                events={world?.events || []}
                zones={world?.zones || []}
                onSelectAgent={handleSelectAgent}
              />
            )}
            {sideTab === "agent" && (
              <AgentInspector
                agents={world?.agents || []}
                zones={world?.zones || []}
                selectedAgentId={selectedAgentId}
                onSelectAgent={setSelectedAgentId}
                isDevAuthed={isDevAuthed}
                onWorldRefresh={refreshWorld}
              />
            )}
            {sideTab === "artifacts" && (
              <ArtifactsPanel artifacts={world?.artifacts || []} echoState={world?.echo_state} />
            )}
            {sideTab === "workspace" && (
              <WorkspacePanel isDevAuthed={isDevAuthed} onOpenDev={() => setShowDev(true)} />
            )}
            {sideTab === "security" && (
              <SecurityPanel liveSecurity={liveSecurity} isDevAuthed={isDevAuthed} onOpenDev={() => setShowDev(true)} />
            )}
          </div>
        </aside>
      </main>

      {showDev && (
        <DevConsole
          onClose={() => setShowDev(false)}
          world={world}
          onWorldRefresh={refreshWorld}
          isDevAuthed={isDevAuthed}
          onAuthChange={setIsDevAuthed}
        />
      )}
    </div>
  );
}

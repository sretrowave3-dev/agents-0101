import React, { useEffect, useState } from "react";
import { api, getDevToken, setDevToken } from "../api.js";

export default function DevConsole({ onClose, world, onWorldRefresh, isDevAuthed, onAuthChange }) {
  const [authStatus, setAuthStatus] = useState({ configured: true, username: "dev" });
  const [username, setUsername] = useState("dev");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState("");
  const [authLoading, setAuthLoading] = useState(false);

  const [tab, setTab] = useState("apis");
  const [providers, setProviders] = useState([]);
  const [summary, setSummary] = useState(null);
  const [gdrive, setGdrive] = useState(null);
  const [approvals, setApprovals] = useState([]);
  const [banner, setBanner] = useState(null);

  // Smart Auto-Detector state
  const [rawPaste, setRawPaste] = useState("");
  const [urlOverride, setUrlOverride] = useState("");
  const [modelOverride, setModelOverride] = useState("");
  const [detecting, setDetecting] = useState(false);
  const [detected, setDetected] = useState(null);
  const [addForm, setAddForm] = useState(null);
  const [localRuntimes, setLocalRuntimes] = useState(null);
  const [scanningLocal, setScanningLocal] = useState(false);

  // Agent creation state
  const [editingId, setEditingId] = useState(null);
  const [editForm, setEditForm] = useState(null);
  const [newAgent, setNewAgent] = useState({
    name: "",
    role: "",
    persona: "",
    goals: "",
    zone_id: "commons",
    color: "#4fd1c5",
    avatar_emoji: "✧",
  });

  // World rules editor
  const [rulesDraft, setRulesDraft] = useState((world?.world_rules || []).join("\n"));

  useEffect(() => {
    setRulesDraft((world?.world_rules || []).join("\n"));
  }, [world?.world_rules]);

  const showMsg = (type, text) => setBanner({ type, text });

  const loadDevData = async () => {
    try {
      const [provRes, gdRes, apRes] = await Promise.all([
        api.getProviders(),
        api.getGDriveStatus(),
        api.getApprovals(),
      ]);
      setProviders(provRes.providers || []);
      setSummary(provRes.summary || null);
      setGdrive(gdRes);
      setApprovals(apRes.approvals || []);
    } catch (err) {
      if (err.status === 401) {
        setDevToken("");
        onAuthChange(false);
      } else {
        showMsg("error", err.message);
      }
    }
  };

  useEffect(() => {
    api.getAuthStatus().then((st) => {
      setAuthStatus(st);
      if (st.username) setUsername(st.username);
    }).catch(() => {});
    if (isDevAuthed && getDevToken()) {
      loadDevData();
    }
  }, [isDevAuthed]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setAuthError("");
    setAuthLoading(true);
    try {
      const res = authStatus.configured
        ? await api.devLogin(username, password)
        : await api.devSetup(username, password);
      setDevToken(res.token);
      setPassword("");
      onAuthChange(true);
      await loadDevData();
    } catch (err) {
      setAuthError(err.message);
    } finally {
      setAuthLoading(false);
    }
  };

  const handleLogout = () => {
    setDevToken("");
    onAuthChange(false);
    setDetected(null);
    setAddForm(null);
  };

  // Auto-detect pasted key / cURL / Python snippet / URL
  const handleDetect = async () => {
    if (!rawPaste.trim() && !urlOverride.trim()) {
      showMsg("error", "Paste an API key, cURL command, Python/JS snippet, or local server URL.");
      return;
    }
    setDetecting(true);
    setBanner(null);
    try {
      const res = await api.detectProvider({
        raw_input: rawPaste,
        base_url_override: urlOverride.trim() || null,
        model_override: modelOverride.trim() || null,
        probe_live: true,
      });
      setDetected(res);
      if (res.detected) {
        setAddForm({
          name: res.suggested_name,
          provider_family: res.provider_family,
          lane: res.lane,
          api_format: res.api_format,
          base_url: res.base_url,
          endpoint_url: res.endpoint_url,
          api_key: res.api_key,
          model: res.selected_model,
          available_models: res.available_models || [],
          is_local: res.is_local,
          enable_thinking: res.enable_thinking,
          extra_body: res.extra_body || {},
        });
      }
    } catch (err) {
      showMsg("error", err.message);
    } finally {
      setDetecting(false);
    }
  };

  const handleAddDetected = async () => {
    if (!addForm || !addForm.base_url || !addForm.model) {
      showMsg("error", "Base URL and Model are required.");
      return;
    }
    try {
      const res = await api.addProvider(addForm);
      setProviders(res.providers || []);
      setSummary(res.summary || null);
      setRawPaste("");
      setUrlOverride("");
      setModelOverride("");
      setDetected(null);
      setAddForm(null);
      showMsg("ok", `Added '${addForm.name}' to ${addForm.lane} pool! Router updated live.`);
      onWorldRefresh();
    } catch (err) {
      showMsg("error", err.message);
    }
  };

  const handleScanLocal = async () => {
    setScanningLocal(true);
    try {
      const res = await api.scanLocal();
      setLocalRuntimes(res.runtimes || []);
    } catch (err) {
      showMsg("error", err.message);
    } finally {
      setScanningLocal(false);
    }
  };

  const handleQuickAddLocal = async (rt, model) => {
    try {
      const res = await api.addProvider({
        name: `${rt.name} (${model})`,
        provider_family: rt.family,
        lane: "local_fallback",
        api_format: "openai_chat",
        base_url: rt.base_url,
        endpoint_url: `${rt.base_url.replace(/\/$/, "")}/chat/completions`,
        api_key: "",
        model,
        available_models: rt.models,
        is_local: true,
        enable_thinking: false,
      });
      setProviders(res.providers || []);
      setSummary(res.summary || null);
      showMsg("ok", `Added local fallback '${model}' from ${rt.name}.`);
      onWorldRefresh();
    } catch (err) {
      showMsg("error", err.message);
    }
  };

  const handleProviderAction = async (fn, successMsg) => {
    try {
      const res = await fn();
      if (res?.providers) setProviders(res.providers);
      if (res?.summary) setSummary(res.summary);
      if (successMsg) showMsg("ok", typeof successMsg === "function" ? successMsg(res) : successMsg);
      await loadDevData();
      onWorldRefresh();
    } catch (err) {
      showMsg("error", err.message);
    }
  };

  const movePriority = async (p, delta) => {
    const newPrio = Math.max(1, p.priority + delta);
    await handleProviderAction(() => api.updateProvider(p.id, { priority: newPrio }), `Updated priority for ${p.name}.`);
  };

  const startEdit = (p) => {
    setEditingId(p.id);
    setEditForm({
      name: p.name,
      lane: p.lane,
      model: p.model,
      endpoint_url: p.endpoint_url,
      enable_thinking: Boolean(p.enable_thinking),
      max_tokens: p.max_tokens || 2048,
      api_key: "",
    });
  };

  const saveEdit = async (providerId) => {
    if (!editForm) return;
    const payload = {
      name: editForm.name,
      lane: editForm.lane,
      model: editForm.model,
      endpoint_url: editForm.endpoint_url,
      enable_thinking: editForm.enable_thinking,
      max_tokens: Number(editForm.max_tokens) || 2048,
    };
    if (editForm.api_key && editForm.api_key.trim()) {
      payload.api_key = editForm.api_key.trim();
    }
    await handleProviderAction(() => api.updateProvider(providerId, payload), `Updated '${editForm.name}'.`);
    setEditingId(null);
    setEditForm(null);
  };

  const isLocalAlreadyAdded = (rt, model) =>
    providers.some(
      (p) => p.is_local && p.model === model && p.base_url.replace(/\/$/, "") === rt.base_url.replace(/\/$/, "")
    );

  const handleUploadCreds = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      await api.uploadGDriveCredentials(file);
      showMsg("ok", "Uploaded OAuth credentials.json! Now click 'Connect Google Drive'.");
      await loadDevData();
    } catch (err) {
      showMsg("error", err.message);
    }
  };

  const handleCreateAgent = async (e) => {
    e.preventDefault();
    if (!newAgent.name.trim() || !newAgent.role.trim()) return;
    try {
      await api.createAgent({
        ...newAgent,
        goals: newAgent.goals.split("\n").map((g) => g.trim()).filter(Boolean),
      });
      setNewAgent({ name: "", role: "", persona: "", goals: "", zone_id: world?.zones?.[0]?.id || "commons", color: "#4fd1c5", avatar_emoji: "✧" });
      showMsg("ok", "Added new autonomous agent!");
      onWorldRefresh();
    } catch (err) {
      showMsg("error", err.message);
    }
  };

  // Unauthenticated Dev Login View
  if (!isDevAuthed) {
    return (
      <div className="modal-backdrop" onClick={onClose}>
        <div className="modal narrow" onClick={(e) => e.stopPropagation()}>
          <div className="modal-header">
            <div>
              <div style={{ fontWeight: 700, fontSize: 15 }}>
                {authStatus.configured ? "🔐 Dev Console Login" : "🔐 First-Time Dev Setup"}
              </div>
              <div className="muted">
                Protected panel for AI API keys, Auto-Router, Drive OAuth &amp; Guardrails
              </div>
            </div>
            <button className="small ghost" onClick={onClose}>✕</button>
          </div>
          <form className="modal-body" onSubmit={handleLogin}>
            {authError && <div className="error-banner">{authError}</div>}
            <div className="field">
              <label>Dev Username</label>
              <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
            </div>
            <div className="field">
              <label>{authStatus.configured ? "Dev Password (from .env → DEV_PASSWORD)" : "Choose Dev Password (min 6 chars)"}</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={authStatus.configured ? "Enter DEV_PASSWORD from .env" : "Create password"}
              />
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button type="button" onClick={onClose}>Cancel</button>
              <button type="submit" className="primary" disabled={authLoading}>
                {authLoading ? "Verifying…" : authStatus.configured ? "Sign In" : "Create Dev Account"}
              </button>
            </div>
          </form>
        </div>
      </div>
    );
  }

  const pendingCount = approvals.filter((a) => a.status === "pending").length;
  const lanes = [
    { id: "chat", title: "Chat Generation Pool (Primary → Auto-Failover)" },
    { id: "decision", title: "Decision / Guardrail Pool (Safety Gate & Drift Monitor)" },
    { id: "local_fallback", title: "Local Qwen Fallback (Runs When Cloud Credits Finish)" },
  ];

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="row">
            <strong style={{ fontSize: 15 }}>🛠 Dev Console</strong>
            {summary?.using_local_fallback && (
              <span className="pill warn"><span className="dot warn" /> Local Qwen Fallback Active</span>
            )}
          </div>
          <div className="row">
            <button className="small" onClick={handleLogout}>Sign Out</button>
            <button className="small ghost" onClick={onClose}>✕</button>
          </div>
        </div>

        <div className="tab-row" style={{ padding: "8px 16px" }}>
          <button className={`tab-btn ${tab === "apis" ? "active" : ""}`} onClick={() => setTab("apis")}>
            AI APIs &amp; Auto-Router
          </button>
          <button className={`tab-btn ${tab === "drive" ? "active" : ""}`} onClick={() => setTab("drive")}>
            Google Drive Sync
          </button>
          <button className={`tab-btn ${tab === "world" ? "active" : ""}`} onClick={() => setTab("world")}>
            World &amp; Agents
          </button>
          <button className={`tab-btn ${tab === "approvals" ? "active" : ""}`} onClick={() => setTab("approvals")}>
            Approvals {pendingCount > 0 ? `(${pendingCount})` : ""}
          </button>
        </div>

        <div className="modal-body">
          {banner && (
            <div className={banner.type === "error" ? "error-banner" : banner.type === "warn" ? "warn-banner" : "ok-banner"}>
              {banner.text}
            </div>
          )}

          {/* ── TAB 1: AI APIs & Smart Auto-Detector ── */}
          {tab === "apis" && (
            <>
              <div className="card" style={{ borderColor: "rgba(79, 209, 197, 0.35)" }}>
                <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                  <div>
                    <strong style={{ fontSize: 14 }}>✨ Smart API Auto-Detector</strong>
                    <div className="muted">
                      Paste a raw API key (<code>nvapi-...</code>, <code>sk-...</code>, <code>gsk_...</code>, <code>AIza...</code>), a full <code>curl</code> command, Python/JS snippet, or a local server URL. It detects the endpoint, lane, and available models automatically.
                    </div>
                  </div>
                  <button className="small amber" onClick={handleScanLocal} disabled={scanningLocal}>
                    {scanningLocal ? "Scanning…" : "Scan Local Qwen"}
                  </button>
                </div>

                <textarea
                  rows={4}
                  className="mono"
                  style={{ fontSize: 12 }}
                  value={rawPaste}
                  onChange={(e) => setRawPaste(e.target.value)}
                  placeholder={`Examples:\n• nvapi-xxxx...  (or sk-or-..., gsk_..., AIza..., sk-...)\n• curl --url https://integrate.api.nvidia.com/v1/decisions ...\n• OpenAI(base_url="https://...", api_key="...")\n• http://localhost:11434/v1`}
                />

                <div className="grid-2" style={{ marginTop: 8 }}>
                  <div className="field">
                    <label>Optional Base URL override</label>
                    <input value={urlOverride} onChange={(e) => setUrlOverride(e.target.value)} placeholder="Leave blank to auto-detect" />
                  </div>
                  <div className="field">
                    <label>Optional Model override</label>
                    <input value={modelOverride} onChange={(e) => setModelOverride(e.target.value)} placeholder="Leave blank to pick best model" />
                  </div>
                </div>

                <div className="row" style={{ marginTop: 10 }}>
                  <button className="primary" onClick={handleDetect} disabled={detecting}>
                    {detecting ? "Probing endpoint…" : "Auto-Detect Endpoint & Model"}
                  </button>
                  {detected && (
                    <span className={`pill ${detected.probe_ok ? "good" : "warn"}`}>
                      {detected.probe_ok ? `✓ ${detected.probe_message}` : detected.probe_message}
                    </span>
                  )}
                </div>

                {localRuntimes && (
                  <div className="card" style={{ marginTop: 10, background: "rgba(8,13,24,0.75)" }}>
                    <strong style={{ fontSize: 12 }}>Local Runtimes Detected</strong>
                    <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
                      {localRuntimes.map((rt) => (
                        <div key={rt.family} className="row" style={{ justifyContent: "space-between" }}>
                          <div>
                            <span className={`badge ${rt.online ? "healthy" : "offline"}`}>{rt.online ? "online" : "offline"}</span>{" "}
                            <strong>{rt.name}</strong> <span className="event-meta">{rt.base_url}</span>
                          </div>
                          {rt.online && rt.models.length > 0 ? (
                            <div className="row">
                              {rt.models.map((m) => {
                                const added = isLocalAlreadyAdded(rt, m);
                                return (
                                  <button
                                    key={m}
                                    className={`small ${added ? "" : "primary"}`}
                                    disabled={added}
                                    onClick={() => handleQuickAddLocal(rt, m)}
                                  >
                                    {added ? `✓ ${m}` : `+ ${m}`}
                                  </button>
                                );
                              })}
                            </div>
                          ) : (
                            <span className="muted">{rt.message}</span>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {addForm && (
                  <div className="card" style={{ marginTop: 12, background: "#0b1526", borderColor: "rgba(104, 211, 145, 0.45)" }}>
                    <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                      <strong>Detected Configuration — Review &amp; Add</strong>
                      <div className="row" style={{ gap: 6 }}>
                        <span className={`badge ${addForm.lane}`}>{addForm.lane}</span>
                        <span className="badge">{addForm.api_format}</span>
                        {detected?.api_key_masked && <span className="badge">{detected.api_key_masked}</span>}
                      </div>
                    </div>

                    {detected?.warnings?.length > 0 && (
                      <div className="warn-banner" style={{ marginBottom: 8 }}>
                        {detected.warnings.join(" • ")}
                      </div>
                    )}

                    <div className="grid-3">
                      <div className="field">
                        <label>Display Name</label>
                        <input value={addForm.name} onChange={(e) => setAddForm({ ...addForm, name: e.target.value })} />
                      </div>
                      <div className="field">
                        <label>Routing Lane</label>
                        <select
                          value={addForm.lane}
                          onChange={(e) => {
                            const lane = e.target.value;
                            setAddForm({
                              ...addForm,
                              lane,
                              api_format: lane === "decision" ? "nvidia_decisions" : addForm.api_format === "nvidia_decisions" ? "openai_chat" : addForm.api_format,
                              endpoint_url: lane === "decision"
                                ? `${addForm.base_url.replace(/\/$/, "")}/decisions`
                                : `${addForm.base_url.replace(/\/$/, "")}/chat/completions`,
                              is_local: lane === "local_fallback",
                            });
                          }}
                        >
                          <option value="chat">chat (Primary / Failover Pool)</option>
                          <option value="decision">decision (Guardrail / Drift Monitor)</option>
                          <option value="local_fallback">local_fallback (Local Qwen)</option>
                        </select>
                      </div>
                      <div className="field">
                        <label>Model ({addForm.available_models.length} discovered)</label>
                        {addForm.available_models.length > 1 ? (
                          <select
                            value={addForm.model}
                            onChange={(e) => {
                              const nextModel = e.target.value;
                              const oldShort = addForm.model.split("/").pop();
                              const nextShort = nextModel.split("/").pop();
                              const nextName = oldShort && addForm.name.includes(oldShort)
                                ? addForm.name.replace(oldShort, nextShort)
                                : addForm.name;
                              setAddForm({ ...addForm, model: nextModel, name: nextName });
                            }}
                          >
                            {addForm.available_models.map((m) => (
                              <option key={m} value={m}>{m}</option>
                            ))}
                          </select>
                        ) : (
                          <input value={addForm.model} onChange={(e) => setAddForm({ ...addForm, model: e.target.value })} />
                        )}
                      </div>
                    </div>

                    <div className="grid-2" style={{ marginTop: 8 }}>
                      <div className="field">
                        <label>Base URL</label>
                        <input className="mono" value={addForm.base_url} onChange={(e) => setAddForm({ ...addForm, base_url: e.target.value })} />
                      </div>
                      <div className="field">
                        <label>Endpoint URL</label>
                        <input className="mono" value={addForm.endpoint_url} onChange={(e) => setAddForm({ ...addForm, endpoint_url: e.target.value })} />
                      </div>
                    </div>

                    <div className="row" style={{ justifyContent: "space-between", marginTop: 10 }}>
                      <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                        <input
                          type="checkbox"
                          style={{ width: "auto" }}
                          checked={addForm.enable_thinking}
                          onChange={(e) => setAddForm({ ...addForm, enable_thinking: e.target.checked })}
                        />
                        Enable Thinking / capture <code>reasoning_content</code>
                      </label>
                      <div className="row">
                        <button onClick={() => { setDetected(null); setAddForm(null); }}>Discard</button>
                        <button className="primary" onClick={handleAddDetected}>+ Add to Auto-Router</button>
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Provider Pools */}
              {lanes.map((lane) => {
                const items = providers.filter((p) => p.lane === lane.id);
                return (
                  <div key={lane.id}>
                    <div className="dim" style={{ fontSize: 11.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
                      {lane.title} ({items.length})
                    </div>
                    {items.length === 0 ? (
                      <div className="card muted">No providers in this lane yet.</div>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        {items.map((p) => (
                          <div key={p.id} className={`provider-card ${p.status === "exhausted" ? "exhausted" : ""} ${p.is_local ? "local" : ""}`}>
                            <div className="row" style={{ justifyContent: "space-between" }}>
                              <div className="row" style={{ gap: 6 }}>
                                <span className={`badge ${p.status}`}>{p.status}</span>
                                <strong>{p.name}</strong>
                                <span className="badge">{p.model}</span>
                                {p.api_key_masked && <span className="event-meta">{p.api_key_masked}</span>}
                                {p.enable_thinking && <span className="badge decision">thinking</span>}
                              </div>
                              <div className="event-meta">
                                prio {p.priority} · reqs {p.total_requests} · fails {p.total_failures} · {p.last_latency_ms}ms
                              </div>
                            </div>
                            <div className="event-meta">{p.endpoint_url}</div>
                            {p.last_error && (
                              <div style={{ fontSize: 11.5, color: "#feb2b2" }}>Last error: {p.last_error}</div>
                            )}
                            <div className="row" style={{ gap: 6 }}>
                              <button
                                className="small"
                                onClick={() => handleProviderAction(
                                  () => api.testProvider(p.id),
                                  (r) => {
                                    if (r.lane === "decision") {
                                      const ans = r.response?.safe_to_run;
                                      const prob = typeof ans?.confidence === "number" ? `noul=${ans.confidence.toFixed(3)}` : "";
                                      return `Test OK (${r.model}, ${r.latency_ms}ms): safe=${String(ans?.value)} ${prob}`;
                                    }
                                    return `Test OK (${r.model}, ${r.latency_ms}ms): ${r.content}`;
                                  }
                                )}
                              >
                                Test
                              </button>
                              <button className="small" onClick={() => (editingId === p.id ? setEditingId(null) : startEdit(p))}>
                                {editingId === p.id ? "Close Edit" : "Edit"}
                              </button>
                              <button className="small" onClick={() => movePriority(p, -5)}>↑ Higher</button>
                              <button className="small" onClick={() => movePriority(p, 5)}>↓ Lower</button>
                              {p.status !== "healthy" ? (
                                <button className="small primary" onClick={() => handleProviderAction(() => api.resetProvider(p.id), `Reset ${p.name} to healthy.`)}>
                                  Reset Status
                                </button>
                              ) : !p.is_local ? (
                                <button className="small amber" onClick={() => handleProviderAction(() => api.simulateExhaustion(p.id), `Simulated credit exhaustion on ${p.name}.`)}>
                                  Simulate Exhaustion
                                </button>
                              ) : null}
                              <button className="small" onClick={() => handleProviderAction(() => api.updateProvider(p.id, { enabled: !p.enabled }))}>
                                {p.enabled ? "Disable" : "Enable"}
                              </button>
                              <button className="small danger" onClick={() => handleProviderAction(() => api.deleteProvider(p.id), `Removed ${p.name}.`)}>
                                Delete
                              </button>
                            </div>
                            {editingId === p.id && editForm && (
                              <div className="card" style={{ marginTop: 6, background: "#091222" }}>
                                <div className="grid-3">
                                  <div className="field">
                                    <label>Name</label>
                                    <input value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} />
                                  </div>
                                  <div className="field">
                                    <label>Model</label>
                                    {p.available_models?.length > 1 ? (
                                      <select value={editForm.model} onChange={(e) => setEditForm({ ...editForm, model: e.target.value })}>
                                        {p.available_models.map((m) => <option key={m} value={m}>{m}</option>)}
                                      </select>
                                    ) : (
                                      <input value={editForm.model} onChange={(e) => setEditForm({ ...editForm, model: e.target.value })} />
                                    )}
                                  </div>
                                  <div className="field">
                                    <label>Max Tokens</label>
                                    <input type="number" min={64} max={32768} value={editForm.max_tokens} onChange={(e) => setEditForm({ ...editForm, max_tokens: e.target.value })} />
                                  </div>
                                </div>
                                <div className="grid-2" style={{ marginTop: 6 }}>
                                  <div className="field">
                                    <label>Endpoint URL</label>
                                    <input className="mono" value={editForm.endpoint_url} onChange={(e) => setEditForm({ ...editForm, endpoint_url: e.target.value })} />
                                  </div>
                                  <div className="field">
                                    <label>Replace API Key (leave blank to keep)</label>
                                    <input type="password" value={editForm.api_key} onChange={(e) => setEditForm({ ...editForm, api_key: e.target.value })} placeholder="Keep existing key" />
                                  </div>
                                </div>
                                <div className="row" style={{ justifyContent: "space-between", marginTop: 8 }}>
                                  <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                                    <input
                                      type="checkbox"
                                      style={{ width: "auto" }}
                                      checked={editForm.enable_thinking}
                                      onChange={(e) => setEditForm({ ...editForm, enable_thinking: e.target.checked })}
                                    />
                                    Thinking mode (uses 4096+ tokens + empty-content rescue)
                                  </label>
                                  <button className="small primary" onClick={() => saveEdit(p.id)}>Save Changes</button>
                                </div>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </>
          )}

          {/* ── TAB 2: Google Drive Sync ── */}
          {tab === "drive" && gdrive && (
            <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <strong style={{ fontSize: 15 }}>Google Drive Persistence ({gdrive.folder_name})</strong>
                  <div className="muted">
                    World state, agent memories, daily JSONL event logs, and artifacts are written locally first and incrementally synced via OAuth 2.0 (no duplicate files!).
                  </div>
                </div>
                <span className={`pill ${gdrive.connected ? "good" : "warn"}`}>
                  {gdrive.connected ? "Connected" : gdrive.oauth_in_progress ? "Waiting for browser…" : "Not connected"}
                </span>
              </div>

              {gdrive.last_error && <div className="error-banner">{gdrive.last_error}</div>}

              <div className="grid-3">
                <div className="card" style={{ background: "#0a1220" }}>
                  <div className="muted">Local World Files</div>
                  <div style={{ fontSize: 20, fontWeight: 700 }}>{gdrive.local_files}</div>
                </div>
                <div className="card" style={{ background: "#0a1220" }}>
                  <div className="muted">Tracked on Drive</div>
                  <div style={{ fontSize: 20, fontWeight: 700 }}>{gdrive.tracked_files}</div>
                </div>
                <div className="card" style={{ background: "#0a1220" }}>
                  <div className="muted">Last Sync</div>
                  <div style={{ fontSize: 13, fontWeight: 600, marginTop: 4 }}>
                    {gdrive.last_sync_at ? new Date(gdrive.last_sync_at * 1000).toLocaleString() : "Never"}
                  </div>
                </div>
              </div>

              <div className="card" style={{ background: "#0a1220" }}>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>1. Upload Google OAuth Desktop credentials.json</div>
                <div className="muted" style={{ marginBottom: 8 }}>
                  Status: {gdrive.credentials_present ? "✓ Found at secrets/credentials.json" : "Missing — create an OAuth Desktop Client ID in Google Cloud Console with Drive API enabled, then upload the JSON here."}
                </div>
                <input type="file" accept=".json,application/json" onChange={handleUploadCreds} />
              </div>

              <div className="row">
                {!gdrive.connected ? (
                  <button
                    className="primary"
                    disabled={!gdrive.credentials_present || gdrive.oauth_in_progress}
                    onClick={async () => {
                      try {
                        const r = await api.connectGDrive();
                        showMsg("ok", r.message);
                        setTimeout(loadDevData, 3000);
                      } catch (err) {
                        showMsg("error", err.message);
                      }
                    }}
                  >
                    2. Connect Google Drive
                  </button>
                ) : (
                  <>
                    <button
                      className="primary"
                      disabled={gdrive.syncing}
                      onClick={async () => {
                        const r = await api.syncGDrive(false);
                        showMsg(r.ok ? "ok" : "error", r.ok ? `Synced! Uploaded ${r.uploaded}, unchanged ${r.skipped}.` : r.error);
                        loadDevData();
                      }}
                    >
                      {gdrive.syncing ? "Syncing…" : "Sync Now"}
                    </button>
                    <button
                      className="amber"
                      disabled={gdrive.syncing}
                      onClick={async () => {
                        const r = await api.syncGDrive(true);
                        showMsg(r.ok ? "ok" : "error", r.ok ? `Snapshot + Sync done! Uploaded ${r.uploaded}.` : r.error);
                        loadDevData();
                      }}
                    >
                      Sync + Backup ZIP
                    </button>
                    <button
                      onClick={async () => {
                        const r = await api.restoreGDrive();
                        showMsg(r.ok ? "ok" : "error", r.ok ? `Restored ${r.restored} files from Drive.` : r.error);
                        onWorldRefresh();
                        loadDevData();
                      }}
                    >
                      Restore from Drive
                    </button>
                    {gdrive.folder_url && (
                      <a href={gdrive.folder_url} target="_blank" rel="noreferrer" style={{ color: "var(--teal)", fontSize: 12 }}>
                        Open Drive Folder ↗
                      </a>
                    )}
                    <button className="danger small" onClick={async () => { await api.disconnectGDrive(); loadDevData(); }}>
                      Disconnect
                    </button>
                  </>
                )}
              </div>
            </div>
          )}

          {/* ── TAB 3: World & Agents ── */}
          {tab === "world" && (
            <>
              <div className="card">
                <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
                  <strong>Simulation Controls</strong>
                  <div className="row">
                    <button
                      className={world?.running ? "amber" : "primary"}
                      onClick={async () => {
                        await api.toggleWorld(!world?.running);
                        onWorldRefresh();
                      }}
                    >
                      {world?.running ? "⏸ Pause World" : "▶ Start Autonomous Loop"}
                    </button>
                    <button
                      onClick={async () => {
                        const r = await api.stepWorld();
                        showMsg(r.ok ? "ok" : "error", r.ok ? `Tick ${r.tick}: ${r.agent} performed '${r.action}'` : r.error);
                        onWorldRefresh();
                      }}
                    >
                      Step 1 Tick
                    </button>
                    <button
                      className="small"
                      onClick={async () => {
                        const res = await api.scatterWorld();
                        showMsg("ok", `Scattered ${res.moved ?? 0} agent(s) across zones.`);
                        onWorldRefresh();
                      }}
                    >
                      Scatter Agents
                    </button>
                    <button
                      className="danger small"
                      onClick={async () => {
                        if (!window.confirm("Reset the world state, artifacts, and memories? (Your API keys stay saved.)")) return;
                        await api.resetWorld();
                        showMsg("ok", "World reset.");
                        onWorldRefresh();
                      }}
                    >
                      Reset World
                    </button>
                  </div>
                </div>

                <div className="grid-3">
                  <div className="field">
                    <label>Tick Interval (seconds)</label>
                    <input
                      type="number"
                      min={3}
                      max={120}
                      value={world?.tick_seconds || 12}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ tick_seconds: Number(e.target.value) });
                        onWorldRefresh();
                      }}
                    />
                  </div>
                  <label className="card" style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", background: "#0a1220" }}>
                    <input
                      type="checkbox"
                      style={{ width: "auto" }}
                      checked={Boolean(world?.demo_mode)}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ demo_mode: e.target.checked });
                        onWorldRefresh();
                      }}
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12 }}>Demo Mode (Offline Mock)</div>
                      <div className="muted" style={{ fontSize: 11 }}>Preview UI without calling APIs</div>
                    </div>
                  </label>
                  <label className="card" style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", background: "#0a1220" }}>
                    <input
                      type="checkbox"
                      style={{ width: "auto" }}
                      checked={Boolean(world?.enable_drift_monitor)}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ enable_drift_monitor: e.target.checked });
                        onWorldRefresh();
                      }}
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12 }}>Emergent Moment Monitor</div>
                      <div className="muted" style={{ fontSize: 11 }}>Star highlights via Decider</div>
                    </div>
                  </label>
                </div>

                <div className="grid-3" style={{ marginTop: 10 }}>
                  <div className="field">
                    <label>World Name (Editable)</label>
                    <input
                      defaultValue={world?.world_name || "Open Commons"}
                      key={world?.world_name || "Open Commons"}
                      onBlur={async (e) => {
                        const v = e.target.value.trim();
                        if (v && v !== world?.world_name) {
                          await api.updateWorldSettings({ world_name: v });
                          onWorldRefresh();
                        }
                      }}
                    />
                  </div>
                  <div className="field">
                    <label>Max ReAct Tool Steps / Turn (1–6)</label>
                    <input
                      type="number"
                      min={1}
                      max={6}
                      value={world?.max_react_steps ?? 5}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ max_react_steps: Number(e.target.value) });
                        onWorldRefresh();
                      }}
                    />
                  </div>
                  <div className="field">
                    <label>Reflect Every N Turns / Explore Every N Ticks</label>
                    <div className="row" style={{ gap: 6 }}>
                      <input
                        type="number"
                        min={2}
                        max={20}
                        title="Reflection interval (agent turns)"
                        value={world?.reflection_interval_turns ?? 4}
                        onChange={async (e) => {
                          await api.updateWorldSettings({ reflection_interval_turns: Number(e.target.value) });
                          onWorldRefresh();
                        }}
                      />
                      <input
                        type="number"
                        min={0}
                        max={50}
                        title="Auto explore_knowledge every N world ticks (0=off)"
                        value={world?.auto_explore_every_ticks ?? 4}
                        onChange={async (e) => {
                          await api.updateWorldSettings({ auto_explore_every_ticks: Number(e.target.value) });
                          onWorldRefresh();
                        }}
                      />
                    </div>
                  </div>
                </div>

                <div className="grid-3" style={{ marginTop: 10 }}>
                  <label className="card" style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", background: "#0a1220" }}>
                    <input
                      type="checkbox"
                      style={{ width: "auto" }}
                      checked={world?.tools_enabled !== false}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ tools_enabled: e.target.checked });
                        onWorldRefresh();
                      }}
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12 }}>Dev Tools Sandbox</div>
                      <div className="muted" style={{ fontSize: 11 }}>Python, Vite, GCC, G++, MSVC, Git</div>
                    </div>
                  </label>
                  <label className="card" style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", background: "#0a1220" }}>
                    <input
                      type="checkbox"
                      style={{ width: "auto" }}
                      checked={world?.internet_enabled !== false}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ internet_enabled: e.target.checked });
                        onWorldRefresh();
                      }}
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12 }}>Internet Access</div>
                      <div className="muted" style={{ fontSize: 11 }}>web_search &amp; SSRF-safe fetch_url</div>
                    </div>
                  </label>
                  <div className="field">
                    <label>Command Permission Mode</label>
                    <select
                      value={world?.tool_mode || "guarded"}
                      onChange={async (e) => {
                        await api.updateWorldSettings({ tool_mode: e.target.value });
                        onWorldRefresh();
                      }}
                    >
                      <option value="guarded">guarded (Shield + Aegis AI checks each cmd — default)</option>
                      <option value="sandboxed">sandboxed (Non-AI Shield only inside workspace)</option>
                    </select>
                  </div>
                </div>

                <div className="field" style={{ marginTop: 10 }}>
                  <label>World Rules (one per line)</label>
                  <textarea rows={4} value={rulesDraft} onChange={(e) => setRulesDraft(e.target.value)} />
                  <div style={{ marginTop: 6 }}>
                    <button
                      className="small primary"
                      onClick={async () => {
                        await api.updateWorldSettings({ world_rules: rulesDraft.split("\n") });
                        showMsg("ok", "Saved world rules.");
                        onWorldRefresh();
                      }}
                    >
                      Save Rules
                    </button>
                  </div>
                </div>
              </div>

              <div className="card">
                <strong style={{ display: "block", marginBottom: 8 }}>Agents in World ({world?.agents?.length || 0})</strong>
                <div className="row" style={{ marginBottom: 12 }}>
                  {(world?.agents || []).map((a) => (
                    <div key={a.id} className="pill" style={{ gap: 6 }}>
                      <span style={{ color: a.color }}>{a.avatar_emoji}</span>
                      <strong>{a.name}</strong>
                      <span className="muted">({a.role})</span>
                      <button
                        className="ghost small"
                        style={{ padding: "0 4px", color: "var(--red)" }}
                        onClick={async () => { await api.deleteAgent(a.id); onWorldRefresh(); }}
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                </div>

                <form onSubmit={handleCreateAgent} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <strong style={{ fontSize: 12.5 }}>+ Spawn New Agent</strong>
                  <div className="grid-3">
                    <input placeholder="Name (e.g. Mira)" value={newAgent.name} onChange={(e) => setNewAgent({ ...newAgent, name: e.target.value })} required />
                    <input placeholder="Role (e.g. Astronomer)" value={newAgent.role} onChange={(e) => setNewAgent({ ...newAgent, role: e.target.value })} required />
                    <select value={newAgent.zone_id} onChange={(e) => setNewAgent({ ...newAgent, zone_id: e.target.value })}>
                      {(world?.zones || []).map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}
                    </select>
                  </div>
                  <input placeholder="Persona / speaking style" value={newAgent.persona} onChange={(e) => setNewAgent({ ...newAgent, persona: e.target.value })} />
                  <div className="grid-3">
                    <input placeholder="Goal(s) separated by Enter" value={newAgent.goals} onChange={(e) => setNewAgent({ ...newAgent, goals: e.target.value })} />
                    <input placeholder="Symbol (e.g. ✧)" value={newAgent.avatar_emoji} onChange={(e) => setNewAgent({ ...newAgent, avatar_emoji: e.target.value })} />
                    <input type="color" value={newAgent.color} onChange={(e) => setNewAgent({ ...newAgent, color: e.target.value })} style={{ height: 34, padding: 2 }} />
                  </div>
                  <div><button type="submit" className="primary small">Add Agent</button></div>
                </form>
              </div>
            </>
          )}

          {/* ── TAB 4: Approvals & Guardrail ── */}
          {tab === "approvals" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {approvals.length === 0 ? (
                <div className="card muted" style={{ textAlign: "center", padding: 24 }}>
                  No guardrail reviews yet. Whenever an agent proposes a rule change or sensitive action, <code>pplx-decider-v1.3</code> (or local Qwen fallback) inspects it and logs it here.
                </div>
              ) : (
                approvals.map((ap) => (
                  <div key={ap.id} className="card">
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <div className="row">
                        <span className={`badge ${ap.status === "approved" ? "healthy" : ap.status === "rejected" ? "exhausted" : "rate_limited"}`}>
                          {ap.status}
                        </span>
                        <strong>{ap.agent_name}</strong>
                        <span className="badge">{ap.action_type}</span>
                      </div>
                      <span className="event-meta">T{ap.tick} · {ap.decision_provider} ({ap.decision_model})</span>
                    </div>
                    <div style={{ margin: "6px 0" }}>{ap.summary}</div>
                    {ap.decision_reason && <div className="muted">Guardrail note: {ap.decision_reason}</div>}
                    {ap.status === "pending" && (
                      <div className="row" style={{ marginTop: 8 }}>
                        <button
                          className="primary small"
                          onClick={async () => {
                            await api.resolveApproval(ap.id, "approve");
                            loadDevData();
                            onWorldRefresh();
                          }}
                        >
                          Approve
                        </button>
                        <button
                          className="danger small"
                          onClick={async () => {
                            await api.resolveApproval(ap.id, "reject");
                            loadDevData();
                            onWorldRefresh();
                          }}
                        >
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

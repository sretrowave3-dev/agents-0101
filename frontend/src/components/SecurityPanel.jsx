import React, { useEffect, useState } from "react";
import { api } from "../api.js";

export default function SecurityPanel({ liveSecurity, isDevAuthed, onOpenDev }) {
  const [sec, setSec] = useState(liveSecurity || null);
  const [mcp, setMcp] = useState(null);
  const [mcpUrl, setMcpUrl] = useState("https://example.com");
  const [mcpOut, setMcpOut] = useState(null);
  const [scanKind, setScanKind] = useState("command");
  const [scanText, setScanText] = useState("");
  const [scanOut, setScanOut] = useState(null);
  const [newDomain, setNewDomain] = useState("");
  const [busy, setBusy] = useState(false);

  const loadStatus = async () => {
    try {
      const [data, mData] = await Promise.all([
        api.getSecurityStatus(),
        api.getMcpStatus(),
      ]);
      setSec(data);
      setMcp(mData);
    } catch {
      // ignore transient errors
    }
  };

  useEffect(() => {
    loadStatus();
  }, []);

  useEffect(() => {
    if (liveSecurity) setSec(liveSecurity);
  }, [liveSecurity]);

  const needDev = (fn) => async () => {
    if (!isDevAuthed) {
      onOpenDev();
      return;
    }
    setBusy(true);
    try {
      await fn();
      await loadStatus();
    } catch (err) {
      setScanOut({ error: err.message });
    } finally {
      setBusy(false);
    }
  };

  const sh = sec?.shield || {};
  const ai = sec?.aegis_ai || {};
  const events = sec?.events || [];
  const quarantine = sec?.quarantine || [];
  const counters = sh.counters || {};
  const level = sh.threat_level || "GREEN";
  const levelCls = level === "RED" ? "bad" : level === "AMBER" ? "warn" : "good";

  return (
    <>
      <div className="card" style={{ borderColor: level === "RED" ? "rgba(252,129,129,0.6)" : level === "AMBER" ? "rgba(246,173,85,0.45)" : "rgba(104,211,145,0.35)" }}>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <div>
            <strong style={{ fontSize: 13.5 }}>🛡 Active Security Shield + Aegis AI</strong>
            <div className="muted" style={{ fontSize: 11 }}>
              Non-AI firewall, FIM, anti-injection &amp; isolated Sentinel AI patrol
            </div>
          </div>
          <span className={`pill ${levelCls}`}>
            <span className={`dot ${levelCls}`} />
            {sh.lockdown ? "LOCKDOWN" : level}
          </span>
        </div>

        {sh.lockdown && (
          <div className="error-banner" style={{ marginBottom: 8 }}>
            <strong>EMERGENCY LOCKDOWN ACTIVE:</strong> {sh.lockdown_reason}
          </div>
        )}

        <div className="grid-3" style={{ gap: 6, marginBottom: 8 }}>
          <div className="card" style={{ padding: 7, background: "#0a1220" }}>
            <div className="muted" style={{ fontSize: 10.5 }}>Blocked Cmds</div>
            <strong style={{ fontSize: 16 }}>{counters.commands_blocked || 0}</strong>
          </div>
          <div className="card" style={{ padding: 7, background: "#0a1220" }}>
            <div className="muted" style={{ fontSize: 10.5 }}>Injections</div>
            <strong style={{ fontSize: 16 }}>{counters.injections_caught || 0}</strong>
          </div>
          <div className="card" style={{ padding: 7, background: "#0a1220" }}>
            <div className="muted" style={{ fontSize: 10.5 }}>Quarantined</div>
            <strong style={{ fontSize: 16 }}>{quarantine.length}</strong>
          </div>
        </div>

        <div className="event-meta" style={{ marginBottom: 8 }}>
          FIM: {sh.fim_tampered?.length ? `⚠ TAMPERED (${sh.fim_tampered.length})` : `✓ ${sh.fim_files_watched || 0} protected host files intact`} · Web: {sh.web_requests_last_min || 0}/{sh.web_rate_limit_per_min || 12}/min
        </div>

        <div className="row" style={{ gap: 6 }}>
          {sh.lockdown ? (
            <button className="small primary" disabled={busy} onClick={needDev(() => api.securityUnlock())}>
              🔓 Unlock &amp; Re-baseline FIM
            </button>
          ) : (
            <button className="small danger" disabled={busy} onClick={needDev(() => api.securityLockdown("Manual lockdown from Security Center."))}>
              🚨 Emergency Lockdown
            </button>
          )}
          <button className="small amber" disabled={busy} onClick={needDev(() => api.securitySweep())}>
            {ai.scanning ? "Sweeping…" : "Run Sweep Now"}
          </button>
          <button className="small" onClick={loadStatus}>Refresh</button>
        </div>
      </div>

      {/* Aegis Guard AI Status */}
      <div className="card">
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
          <strong style={{ fontSize: 12.5 }}>🤖 Aegis Security Guard AI</strong>
          <span className={`badge ${ai.enabled ? "healthy" : "exhausted"}`}>
            {ai.enabled ? (ai.scanning ? "scanning" : "patrol active") : "paused"}
          </span>
        </div>
        <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 4 }}>
          {ai.last_verdict_summary || "Standing by."}
        </div>
        <div className="event-meta">
          Audits: {ai.total_audits || 0} · Flagged: {ai.threats_flagged || 0} · Model: {ai.last_model_used || "auto (Decider → Qwen)"}
        </div>
        <div className="row" style={{ marginTop: 8, gap: 10 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, cursor: "pointer" }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={ai.enabled !== false}
              onChange={(e) => needDev(() => api.updateSecuritySettings({ aegis_enabled: e.target.checked }))()}
            />
            Guard AI Enabled
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, cursor: "pointer" }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={sh.auto_lockdown_on_critical !== false}
              onChange={(e) => needDev(() => api.updateSecuritySettings({ auto_lockdown_on_critical: e.target.checked }))()}
            />
            Auto-Lockdown on Critical
          </label>
        </div>
      </div>

      {/* Docker MCP Gateway (prvx / Playwright — Zero-Trust) */}
      {mcp && (
        <div className="card" style={{ borderColor: mcp.status === "connected" ? "rgba(79,209,197,0.45)" : "var(--border)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong style={{ fontSize: 12.5 }}>🎭 Docker MCP Gateway (profile: {mcp.profile})</strong>
            <span className={`badge ${mcp.status === "connected" ? "healthy" : mcp.status === "error" ? "exhausted" : "rate_limited"}`}>
              {mcp.status}{mcp.tools_count ? ` · ${mcp.tools_count} tools` : ""}
            </span>
          </div>
          <div className="event-meta" style={{ marginBottom: 6 }}>
            {mcp.gateway_flags} · Tier A read / Tier B Aegis / Tier C Approval-only
          </div>
          <div className="event-meta" style={{ marginBottom: 6 }}>
            Calls: {mcp.calls_count || 0} · Blocked: {mcp.blocked_count || 0} · Rate: {mcp.rate_limit_per_min}/min
          </div>
          {mcp.last_error && <div className="error-banner" style={{ marginBottom: 6, fontSize: 11 }}>{mcp.last_error}</div>}
          <div className="row" style={{ gap: 6, marginBottom: 8 }}>
            {mcp.status === "connected" ? (
              <button className="small danger" disabled={busy} onClick={needDev(() => api.stopMcp())}>Stop Gateway</button>
            ) : (
              <button className="small primary" disabled={busy} onClick={needDev(() => api.startMcp())}>
                {mcp.status === "starting" ? "Starting…" : "Start Gateway (prvx)"}
              </button>
            )}
            <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, cursor: "pointer" }}>
              <input
                type="checkbox"
                style={{ width: "auto" }}
                checked={mcp.enabled !== false}
                onChange={(e) => needDev(() => api.updateMcpSettings({ enabled: e.target.checked }))()}
              />
              Enabled
            </label>
          </div>
          <div className="row" style={{ flexWrap: "nowrap", gap: 6 }}>
            <input
              className="mono"
              style={{ fontSize: 11 }}
              value={mcpUrl}
              onChange={(e) => setMcpUrl(e.target.value)}
              placeholder="https://example.com (test SSRF / nav)"
            />
            <button
              className="small"
              disabled={busy || !mcpUrl.trim()}
              onClick={needDev(async () => {
                const r = await api.callMcpTool("browser_navigate", { url: mcpUrl.trim() });
                setMcpOut(r);
              })}
            >
              Navigate
            </button>
          </div>
          {mcpOut && (
            <pre className="artifact-pre" style={{ maxHeight: 120, marginTop: 6 }}>
              {mcpOut.ok ? mcpOut.content : `BLOCKED / ERROR: ${mcpOut.error || mcpOut.reason}`}
            </pre>
          )}
        </div>
      )}

      {/* Test Scanner (Non-AI + Aegis AI) */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <strong style={{ fontSize: 12 }}>Test Threat Scanner {!isDevAuthed && <span className="muted">(Dev Login required)</span>}</strong>
        <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
          <select value={scanKind} onChange={(e) => setScanKind(e.target.value)} style={{ width: 130 }}>
            <option value="command">Command</option>
            <option value="file">Code / File</option>
            <option value="web_content">Web Text</option>
          </select>
          <input
            className="mono"
            style={{ fontSize: 11.5 }}
            value={scanText}
            onChange={(e) => setScanText(e.target.value)}
            placeholder={scanKind === "command" ? "powershell -enc AAA..." : "Paste snippet to test Shield + Aegis AI"}
          />
          <button
            className="small primary"
            disabled={busy || !scanText.trim()}
            onClick={needDev(async () => {
              const res = await api.securityScan({ kind: scanKind, label: `test.${scanKind === "file" ? "py" : "txt"}`, content: scanText });
              setScanOut(res);
            })}
          >
            Scan
          </button>
        </div>
        {scanOut && (
          <pre className="artifact-pre" style={{ maxHeight: 160 }}>
            {scanOut.error
              ? scanOut.error
              : `NON-AI SHIELD: ${JSON.stringify(scanOut.non_ai, null, 2)}\n\nAEGIS AI: ${JSON.stringify(scanOut.aegis_ai, null, 2)}`}
          </pre>
        )}
      </div>

      {/* Quarantine Vault */}
      {quarantine.length > 0 && (
        <div className="card" style={{ borderColor: "rgba(252,129,129,0.45)" }}>
          <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>Quarantine Vault ({quarantine.length})</strong>
          {quarantine.map((q) => (
            <div key={q.id} className="card" style={{ marginBottom: 6, padding: 8, background: "#1a0f14" }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <span className="mono" style={{ fontSize: 11.5 }}>{q.original_rel_path}</span>
                <span className="badge exhausted">{q.source}</span>
              </div>
              <div className="muted" style={{ fontSize: 11, margin: "4px 0" }}>{q.reason}</div>
              <div className="row" style={{ gap: 6 }}>
                <button className="small" onClick={needDev(() => api.restoreQuarantined(q.id))}>Restore</button>
                <button className="small danger" onClick={needDev(() => api.deleteQuarantined(q.id))}>Delete</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Blocked Domain List */}
      <div className="card">
        <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>Blocked Exfiltration Domains ({sh.blocked_domains?.length || 0})</strong>
        <div className="row" style={{ gap: 4, marginBottom: 6 }}>
          {(sh.blocked_domains || []).map((d) => (
            <span key={d} className="pill" style={{ fontSize: 10.5, padding: "1px 6px" }}>
              {d}
              {isDevAuthed && (
                <button className="ghost small" style={{ padding: "0 3px", color: "var(--red)" }} onClick={() => needDev(() => api.updateSecuritySettings({ remove_blocked_domain: d }))()}>
                  ×
                </button>
              )}
            </span>
          ))}
        </div>
        {isDevAuthed && (
          <div className="row" style={{ flexWrap: "nowrap" }}>
            <input value={newDomain} onChange={(e) => setNewDomain(e.target.value)} placeholder="Add domain to block (e.g. evil.example)" />
            <button
              className="small danger"
              disabled={!newDomain.trim()}
              onClick={needDev(async () => {
                await api.updateSecuritySettings({ add_blocked_domain: newDomain.trim() });
                setNewDomain("");
              })}
            >
              Block
            </button>
          </div>
        )}
      </div>

      {/* Security Event Ledger */}
      <div className="card">
        <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>Security Ledger ({events.length})</strong>
        {events.length === 0 ? (
          <div className="muted">No security incidents logged yet.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 240, overflowY: "auto" }}>
            {events.map((ev) => (
              <div key={ev.id} className="event-meta" style={{ borderBottom: "1px solid var(--border)", paddingBottom: 5 }}>
                <span className={`badge ${ev.severity === "critical" || ev.severity === "high" ? "exhausted" : ev.severity === "medium" ? "rate_limited" : "healthy"}`}>
                  {ev.severity}
                </span>{" "}
                <span className="badge">{ev.source}</span>{" "}
                <strong style={{ color: "var(--text)" }}>{ev.summary}</strong>
                {ev.detail && <div className="muted" style={{ fontSize: 10.5, marginTop: 2 }}>{ev.detail}</div>}
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

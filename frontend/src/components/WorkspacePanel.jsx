import React, { useEffect, useState } from "react";
import { api } from "../api.js";

export default function WorkspacePanel({ isDevAuthed, onOpenDev }) {
  const [toolsInfo, setToolsInfo] = useState(null);
  const [sandbox, setSandbox] = useState(null);
  const [bandlab, setBandlab] = useState(null);
  const [blToken, setBlToken] = useState("");
  const [blMode, setBlMode] = useState("refresh");
  const [blOut, setBlOut] = useState(null);
  const [github, setGithub] = useState(null);
  const [ghToken, setGhToken] = useState("");
  const [ghOut, setGhOut] = useState(null);
  const [sharedFiles, setSharedFiles] = useState([]);
  const [sharedDirDraft, setSharedDirDraft] = useState("");
  const [filesData, setFilesData] = useState({ entries: [], projects: [] });
  const [logs, setLogs] = useState([]);
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [cmd, setCmd] = useState("python --version");
  const [webQuery, setWebQuery] = useState("");
  const [runOut, setRunOut] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadAll = async () => {
    try {
      const [t, f, l, sb, sf, bl, gh] = await Promise.all([
        api.getWorkspaceTools(),
        api.getWorkspaceFiles("."),
        api.getWorkspaceLogs(25),
        api.getSandboxStatus(),
        api.getSharedFiles(),
        api.getBandLabStatus(),
        api.getGitHubStatus(),
      ]);
      setToolsInfo(t);
      setFilesData(f);
      setLogs(l.logs || []);
      setSandbox(sb);
      setSharedFiles(sf.entries || []);
      setBandlab(bl);
      setGithub(gh);
      if (sb?.shared_input_dir) setSharedDirDraft(sb.shared_input_dir);
    } catch {
      // ignore transient errors
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const openFile = async (relPath) => {
    try {
      const res = await api.getWorkspaceFile(relPath);
      setSelectedFile(res);
    } catch (err) {
      setRunOut({ ok: false, stderr: err.message });
    }
  };

  const handleQuickRun = async (payload) => {
    if (!isDevAuthed) {
      onOpenDev();
      return;
    }
    setBusy(true);
    try {
      const res = await api.runWorkspaceTool(payload);
      setRunOut(res);
      await loadAll();
    } catch (err) {
      setRunOut({ ok: false, stderr: err.message });
    } finally {
      setBusy(false);
    }
  };

  const handleOpenVSCode = async (relPath = ".") => {
    if (!isDevAuthed) {
      onOpenDev();
      return;
    }
    try {
      await api.openInVSCode(relPath);
      setRunOut({ ok: true, stdout: `Opened ${relPath} in VS Code.` });
    } catch (err) {
      setRunOut({ ok: false, stderr: err.message });
    }
  };

  const avail = (toolsInfo?.tools || []).filter((t) => t.available);
  const missing = (toolsInfo?.tools || []).filter((t) => !t.available);

  return (
    <>
      {/* Sandbox Isolation & One-Way Local File Bridge */}
      {sandbox && (
        <div className="card" style={{ borderColor: sandbox.active_backend === "docker" ? "rgba(79,209,197,0.45)" : "rgba(246,173,85,0.4)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong style={{ fontSize: 13 }}>
              {sandbox.active_backend === "docker" ? "🐳 Docker Kernel Sandbox" : "🧪 Isolated Agent Venv"}
            </strong>
            <span className={`pill ${sandbox.active_backend === "docker" ? "good" : "warn"}`} style={{ fontSize: 11 }}>
              {sandbox.active_backend === "docker" ? "DOCKER (/input:ro)" : "VENV (One-Way Bridge)"}
            </span>
          </div>

          <div className="muted" style={{ fontSize: 11, marginBottom: 6 }}>
            {sandbox.docker?.message}
          </div>

          <div className="grid-2" style={{ gap: 6, marginBottom: 6 }}>
            <div className="field">
              <label>Execution Mode</label>
              <select
                value={sandbox.execution_mode}
                onChange={async (e) => {
                  if (!isDevAuthed) return onOpenDev();
                  await api.updateSandboxSettings({ execution_mode: e.target.value });
                  await loadAll();
                }}
              >
                <option value="auto">auto (Docker if ready, else Venv)</option>
                <option value="docker">docker (strict kernel container)</option>
                <option value="venv">venv (isolated data/agent_venv)</option>
              </select>
            </div>
            <div className="field">
              <label>Agent Python Venv</label>
              <div className="row" style={{ gap: 5 }}>
                <span className={`badge ${sandbox.venv_ready ? "healthy" : "exhausted"}`}>
                  {sandbox.venv_ready ? "ready (-I)" : "missing"}
                </span>
                <button
                  className="small"
                  onClick={async () => {
                    if (!isDevAuthed) return onOpenDev();
                    setBusy(true);
                    try {
                      const r = await api.createAgentVenv(false);
                      setRunOut(r);
                      await loadAll();
                    } finally { setBusy(false); }
                  }}
                >
                  {sandbox.venv_ready ? "Verify" : "Create Venv"}
                </button>
              </div>
            </div>
          </div>

          <div className="row" style={{ gap: 6, marginBottom: 8 }}>
            <button
              className="small primary"
              disabled={busy || !sandbox.docker?.installed}
              onClick={async () => {
                if (!isDevAuthed) return onOpenDev();
                setBusy(true);
                try {
                  const r = await api.buildDockerSandbox();
                  setRunOut(r);
                  await loadAll();
                } finally { setBusy(false); }
              }}
            >
              Build Docker Image
            </button>
            <span className="event-meta">net: {sandbox.docker_network_enabled ? "bridge" : "none (isolated)"}</span>
          </div>

          {/* One-Way Read-Only Local Input Bridge */}
          <div className="card" style={{ background: "#0a1220", padding: 8 }}>
            <strong style={{ fontSize: 11.5, display: "block", marginBottom: 4 }}>
              📥 One-Way Local Files (Host → Agent Read-Only)
            </strong>
            <div className="muted" style={{ fontSize: 10.5, marginBottom: 6 }}>
              Agents can read/copy from this folder into <code>workspace/imports/</code>, never write or delete your originals.
            </div>
            {isDevAuthed && (
              <>
                <div className="row" style={{ flexWrap: "nowrap", marginBottom: 6 }}>
                  <input
                    className="mono"
                    style={{ fontSize: 11 }}
                    value={sharedDirDraft}
                    onChange={(e) => setSharedDirDraft(e.target.value)}
                    placeholder="Path to read-only local folder"
                  />
                  <button
                    className="small"
                    onClick={async () => {
                      try {
                        await api.updateSandboxSettings({ shared_input_dir: sharedDirDraft });
                        setRunOut({ ok: true, stdout: `Mounted one-way read-only folder: ${sharedDirDraft}` });
                        await loadAll();
                      } catch (err) {
                        setRunOut({ ok: false, stderr: err.message });
                      }
                    }}
                  >
                    Mount
                  </button>
                </div>
                <input
                  type="file"
                  style={{ fontSize: 11, marginBottom: 6 }}
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    try {
                      const r = await api.uploadSharedInput(f);
                      setRunOut({ ok: true, stdout: `Copied '${r.path}' into ONE-WAY shared_input (${r.bytes}B).` });
                      await loadAll();
                    } catch (err) {
                      setRunOut({ ok: false, stderr: err.message });
                    }
                  }}
                />
              </>
            )}
            {sharedFiles.length === 0 ? (
              <div className="muted" style={{ fontSize: 11 }}>No shared input files yet.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 110, overflowY: "auto" }}>
                {sharedFiles.map((sf) => (
                  <div key={sf.path} className="row" style={{ justifyContent: "space-between" }}>
                    <span className="mono" style={{ fontSize: 11 }}>🔒 {sf.path} ({sf.size}B)</span>
                    {isDevAuthed && (
                      <button
                        className="small"
                        onClick={async () => {
                          const r = await api.importSharedFile(sf.path);
                          setRunOut({ ok: true, stdout: `One-way copy: ${r.source_read_only} → workspace/${r.workspace_copy}` });
                          await loadAll();
                        }}
                      >
                        Copy In
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      <div className="card">
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
          <strong>🧰 Installed Compilers &amp; Tools ({avail.length})</strong>
          <div className="row" style={{ gap: 6 }}>
            <span className={`badge ${toolsInfo?.tools_enabled ? "healthy" : "exhausted"}`}>
              tools: {toolsInfo?.tools_enabled ? toolsInfo.tool_mode : "off"}
            </span>
            <span className={`badge ${toolsInfo?.internet_enabled ? "healthy" : "exhausted"}`}>
              web: {toolsInfo?.internet_enabled ? "on" : "off"}
            </span>
          </div>
        </div>
        <div className="row" style={{ gap: 5, marginBottom: 8 }}>
          {avail.map((t) => (
            <span key={t.id} className="pill" style={{ fontSize: 11, padding: "2px 8px" }} title={`${t.path}\n${t.version}`}>
              <span className="dot good" /> {t.name}
            </span>
          ))}
        </div>
        {missing.length > 0 && (
          <div className="muted" style={{ fontSize: 11 }}>
            Not found on PATH: {missing.map((m) => m.name).join(", ")}
          </div>
        )}
        <div className="row" style={{ marginTop: 8, gap: 6 }}>
          <button className="small primary" onClick={() => handleOpenVSCode(".")}>
            Open Workspace in VS Code
          </button>
          <button className="small" onClick={loadAll}>Refresh</button>
          {isDevAuthed && (
            <button
              className="small"
              onClick={async () => {
                await api.refreshWorkspaceTools();
                await loadAll();
              }}
            >
              Re-scan Tools
            </button>
          )}
        </div>
      </div>

      {/* BandLab Music Studio MCP */}
      {bandlab && (
        <div className="card" style={{ borderColor: bandlab.status === "connected" ? "rgba(251,211,141,0.5)" : "var(--border)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong style={{ fontSize: 13 }}>🎛 BandLab Music Studio MCP</strong>
            <span className={`badge ${bandlab.status === "connected" ? "healthy" : bandlab.status === "error" ? "exhausted" : "rate_limited"}`}>
              {bandlab.status}{bandlab.tools_count ? ` · ${bandlab.tools_count} tools` : ""}
            </span>
          </div>
          <div className="muted" style={{ fontSize: 10.5, marginBottom: 6 }}>
            Unofficial BandLab API (writes OFF by default; <code>dryRun=false</code> always waits for approval; <code>raw_request</code> blocked). Paste your browser <code>refreshToken</code> cookie (recommended) or <code>Bearer</code> session token.
          </div>
          {bandlab.last_error && <div className="error-banner" style={{ fontSize: 11, marginBottom: 6 }}>{bandlab.last_error}</div>}
          <div className="event-meta" style={{ marginBottom: 6 }}>
            Creds: {bandlab.has_credentials ? `✓ ${bandlab.refresh_token_masked || bandlab.session_key_masked}` : "missing"} · Writes: {bandlab.allow_writes ? "ON (approval-gated)" : "OFF (read-only)"}
          </div>
          {isDevAuthed && (
            <>
              <div className="row" style={{ flexWrap: "nowrap", gap: 6, marginBottom: 6 }}>
                <select value={blMode} onChange={(e) => setBlMode(e.target.value)} style={{ width: 135 }}>
                  <option value="refresh">refreshToken</option>
                  <option value="session">sessionKey</option>
                </select>
                <input
                  type="password"
                  value={blToken}
                  onChange={(e) => setBlToken(e.target.value)}
                  placeholder={blMode === "refresh" ? "Paste BandLab refreshToken cookie" : "Paste Authorization Bearer token"}
                />
                <button
                  className="small"
                  disabled={!blToken.trim()}
                  onClick={async () => {
                    const payload = blMode === "refresh" ? { refresh_token: blToken.trim() } : { session_key: blToken.trim() };
                    const r = await api.saveBandLabCreds(payload);
                    setBandlab(r.bandlab);
                    setBlToken("");
                    setBlOut("Saved masked credentials to gitignored data/bandlab_creds.json.");
                  }}
                >
                  Save
                </button>
              </div>
              <div className="row" style={{ gap: 6, marginBottom: 6 }}>
                {bandlab.status === "connected" ? (
                  <button className="small danger" onClick={async () => { const r = await api.stopBandLab(); setBandlab(r.bandlab); }}>Disconnect</button>
                ) : (
                  <button className="small amber" disabled={!bandlab.installed || !bandlab.has_credentials} onClick={async () => { const r = await api.startBandLab(); setBandlab(r.bandlab); }}>Connect BandLab</button>
                )}
                <button className="small" disabled={bandlab.status !== "connected"} onClick={async () => { const r = await api.callBandLabTool("bandlab_list_songs", { limit: 10 }); setBlOut(r.ok ? r.content : r.error); }}>My Songs</button>
                <button className="small" disabled={bandlab.status !== "connected"} onClick={async () => { const r = await api.callBandLabTool("bandlab_list_effects", {}); setBlOut(r.ok ? r.content : r.error); }}>Effects</button>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={Boolean(bandlab.allow_writes)}
                    onChange={async (e) => {
                      const r = await api.saveBandLabCreds({ allow_writes: e.target.checked });
                      setBandlab(r.bandlab);
                    }}
                  />
                  Allow Writes
                </label>
              </div>
            </>
          )}
          {blOut && <pre className="artifact-pre" style={{ maxHeight: 150 }}>{blOut}</pre>}
        </div>
      )}

      {/* GitHub Studio (Authorized Account / PAT Only) */}
      {github && (
        <div className="card" style={{ borderColor: github.connected ? "rgba(122,162,247,0.45)" : "var(--border)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong style={{ fontSize: 13 }}>🐙 GitHub Studio (Repos &amp; Publishing)</strong>
            <span className={`badge ${github.connected ? "healthy" : "rate_limited"}`}>
              {github.connected ? (github.owner || "connected") : "setup"}
            </span>
          </div>
          <div className="muted" style={{ fontSize: 10.5, marginBottom: 6 }}>
            Uses a fine-grained PAT from your own GitHub account (or a bot account you create manually — never automated signup). Repo creation &amp; pushes default to private, scan all files for secrets, and always wait for human approval.
          </div>
          <div className="event-meta" style={{ marginBottom: 6 }}>
            Token: {github.connected ? `✓ ${github.token_masked}` : "missing"} · Default: {github.default_private ? "private" : "public"}
          </div>
          {isDevAuthed && (
            <>
              <div className="row" style={{ flexWrap: "nowrap", gap: 6, marginBottom: 6 }}>
                <input
                  type="password"
                  value={ghToken}
                  onChange={(e) => setGhToken(e.target.value)}
                  placeholder="Paste GitHub PAT (repo scope)"
                />
                <button
                  className="small primary"
                  disabled={!ghToken.trim()}
                  onClick={async () => {
                    const r = await api.saveGitHubCreds({ token: ghToken.trim() });
                    setGithub(r.github);
                    setGhToken("");
                    setGhOut("Saved masked GitHub PAT to gitignored data/github_creds.json.");
                  }}
                >
                  Save
                </button>
              </div>
              <div className="row" style={{ gap: 6, marginBottom: 6 }}>
                <button className="small" disabled={!github.connected} onClick={async () => { const r = await api.callGitHubTool("github_whoami"); setGhOut(JSON.stringify(r, null, 2)); if (r.github) setGithub(r.github); }}>Who Am I</button>
                <button className="small" disabled={!github.connected} onClick={async () => { const r = await api.callGitHubTool("github_list_repos", { limit: 10 }); setGhOut(r.ok ? r.repos.map((rp) => `${rp.private ? "🔒" : "🌐"} ${rp.full_name} — ${rp.url}`).join("\n") : r.error); }}>My Repos</button>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, cursor: "pointer" }}>
                  <input type="checkbox" style={{ width: "auto" }} checked={github.default_private !== false} onChange={async (e) => { const r = await api.saveGitHubCreds({ default_private: e.target.checked }); setGithub(r.github); }} />
                  Default Private
                </label>
                {github.connected && (
                  <button className="small danger" onClick={async () => { const r = await api.saveGitHubCreds({ clear: true }); setGithub(r.github); setGhOut("Disconnected GitHub token."); }}>Clear</button>
                )}
              </div>
            </>
          )}
          {ghOut && <pre className="artifact-pre" style={{ maxHeight: 130 }}>{ghOut}</pre>}
        </div>
      )}

      {/* Quick Sandbox Tester */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <strong style={{ fontSize: 12 }}>Quick Sandbox Run / Web Search {!isDevAuthed && <span className="muted">(Dev Login required)</span>}</strong>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input
            className="mono"
            style={{ fontSize: 11.5 }}
            value={cmd}
            onChange={(e) => setCmd(e.target.value)}
            placeholder="gcc main.c -o app.exe && .\app.exe"
          />
          <button className="small primary" disabled={busy || !cmd.trim()} onClick={() => handleQuickRun({ tool: "run_command", command: cmd, cwd: "." })}>
            Run
          </button>
        </div>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input
            style={{ fontSize: 11.5 }}
            value={webQuery}
            onChange={(e) => setWebQuery(e.target.value)}
            placeholder="Search the web (docs, algorithms, ideas)…"
          />
          <button className="small amber" disabled={busy || !webQuery.trim()} onClick={() => handleQuickRun({ tool: "web_search", query: webQuery })}>
            Search
          </button>
        </div>
        {runOut && (
          <pre className="artifact-pre" style={{ maxHeight: 160, borderColor: runOut.ok ? "rgba(104,211,145,0.4)" : "rgba(252,129,129,0.45)" }}>
            {runOut.results
              ? runOut.results.map((r) => `• ${r.title} (${r.source})\n  ${r.url}\n  ${r.snippet}`).join("\n\n")
              : `${runOut.exit_code !== undefined ? `[exit ${runOut.exit_code}]\n` : ""}${runOut.stdout || ""}${runOut.stderr ? `\n${runOut.stderr}` : ""}${runOut.error || ""}` || JSON.stringify(runOut, null, 2)}
          </pre>
        )}
      </div>

      {/* Previewable Projects */}
      {filesData.projects?.length > 0 && (
        <div className="card">
          <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>Projects ({filesData.projects.length})</strong>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {filesData.projects.map((p) => (
              <div key={p.name} className="row" style={{ justifyContent: "space-between" }}>
                <span className="mono" style={{ fontSize: 12 }}>📁 {p.name}</span>
                <div className="row" style={{ gap: 5 }}>
                  {p.preview_url && (
                    <button className="small primary" onClick={() => setPreviewUrl(p.preview_url)}>
                      Preview
                    </button>
                  )}
                  <button className="small" onClick={() => handleOpenVSCode(p.name)}>VS Code</button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {previewUrl && (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong style={{ fontSize: 12 }}>Sandboxed App Preview</strong>
            <div className="row" style={{ gap: 6 }}>
              <a href={previewUrl} target="_blank" rel="noreferrer" style={{ color: "var(--teal)", fontSize: 11.5 }}>Open Tab ↗</a>
              <button className="small" onClick={() => setPreviewUrl("")}>Close</button>
            </div>
          </div>
          <iframe
            title="Agent App Preview"
            src={previewUrl}
            sandbox="allow-scripts allow-forms"
            style={{ width: "100%", height: 240, border: "1px solid var(--border)", borderRadius: 8, background: "#fff" }}
          />
        </div>
      )}

      {/* Files */}
      <div className="card">
        <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>
          Workspace Files ({filesData.entries?.length || 0})
        </strong>
        {(!filesData.entries || filesData.entries.length === 0) ? (
          <div className="muted">Empty for now — tell an agent in the chat bar to build a Python, C++, GCC, or Vite app!</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 160, overflowY: "auto" }}>
            {filesData.entries.map((f) => (
              <button
                key={f.path}
                className="ghost small"
                style={{ display: "flex", justifyContent: "space-between", textAlign: "left", padding: "3px 6px" }}
                onClick={() => openFile(f.path)}
              >
                <span className="mono" style={{ fontSize: 11.5 }}>{f.path}</span>
                <span className="event-meta">{f.size}B</span>
              </button>
            ))}
          </div>
        )}
        {selectedFile && (
          <div style={{ marginTop: 8 }}>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span className="mono" style={{ fontSize: 11, color: "var(--teal)" }}>{selectedFile.path}</span>
              <button className="ghost small" onClick={() => setSelectedFile(null)}>✕</button>
            </div>
            <pre className="artifact-pre" style={{ maxHeight: 200 }}>{selectedFile.content}</pre>
          </div>
        )}
      </div>

      {/* Recent Tool Runs */}
      {logs.length > 0 && (
        <div className="card">
          <strong style={{ fontSize: 12, display: "block", marginBottom: 6 }}>Recent Tool Calls ({logs.length})</strong>
          <div style={{ display: "flex", flexDirection: "column", gap: 5, maxHeight: 180, overflowY: "auto" }}>
            {logs.slice(0, 12).map((l, i) => (
              <div key={i} className="event-meta" style={{ borderBottom: "1px solid var(--border)", paddingBottom: 4 }}>
                <span className={`badge ${l.result?.ok ? "healthy" : "exhausted"}`}>{l.tool}</span>{" "}
                <strong style={{ color: "var(--text)" }}>{l.agent}</strong>: {String(l.summary || "").slice(0, 80)}
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  );
}

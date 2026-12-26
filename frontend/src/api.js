const TOKEN_KEY = "hotl_dev_token";

export function getDevToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setDevToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore storage errors
  }
}

async function request(path, options = {}, requiresAuth = false) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData) && options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (requiresAuth) {
    const token = getDevToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
  }
  const resp = await fetch(path, { ...options, headers });
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const err = new Error(data?.detail || data?.error || `HTTP ${resp.status}`);
    err.status = resp.status;
    throw err;
  }
  return data;
}

export const api = {
  getWorld: () => request("/api/world"),
  sendHumanMessage: (payload) =>
    request("/api/human/message", { method: "POST", body: JSON.stringify(payload) }),
  moveHuman: (payload) =>
    request("/api/human/move", { method: "POST", body: JSON.stringify(payload) }),
  inspireWorld: (kind) =>
    request("/api/world/inspire", { method: "POST", body: JSON.stringify({ kind }) }),

  // Dev auth
  getAuthStatus: () => request("/api/dev/auth-status"),
  devSetup: (username, password) =>
    request("/api/dev/setup", { method: "POST", body: JSON.stringify({ username, password }) }),
  devLogin: (username, password) =>
    request("/api/dev/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  devMe: () => request("/api/dev/me", {}, true),
  devChangePassword: (new_password) =>
    request("/api/dev/change-password", { method: "POST", body: JSON.stringify({ new_password }) }, true),

  // Providers & auto-detector
  getProviders: () => request("/api/dev/providers", {}, true),
  detectProvider: (payload) =>
    request("/api/dev/providers/detect", { method: "POST", body: JSON.stringify(payload) }, true),
  scanLocal: () => request("/api/dev/providers/scan-local", {}, true),
  addProvider: (payload) =>
    request("/api/dev/providers", { method: "POST", body: JSON.stringify(payload) }, true),
  updateProvider: (id, payload) =>
    request(`/api/dev/providers/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) }, true),
  deleteProvider: (id) =>
    request(`/api/dev/providers/${encodeURIComponent(id)}`, { method: "DELETE" }, true),
  testProvider: (id) =>
    request(`/api/dev/providers/${encodeURIComponent(id)}/test`, { method: "POST" }, true),
  resetProvider: (id) =>
    request(`/api/dev/providers/${encodeURIComponent(id)}/reset`, { method: "POST" }, true),
  simulateExhaustion: (id) =>
    request(`/api/dev/providers/${encodeURIComponent(id)}/simulate-exhaustion`, { method: "POST" }, true),

  // World & approvals
  toggleWorld: (running) =>
    request("/api/dev/world/toggle", { method: "POST", body: JSON.stringify({ running }) }, true),
  stepWorld: () => request("/api/dev/world/step", { method: "POST" }, true),
  updateWorldSettings: (payload) =>
    request("/api/dev/world/settings", { method: "PATCH", body: JSON.stringify(payload) }, true),
  createAgent: (payload) =>
    request("/api/dev/world/agents", { method: "POST", body: JSON.stringify(payload) }, true),
  updateAgent: (id, payload) =>
    request(`/api/dev/world/agents/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) }, true),
  scatterWorld: () => request("/api/dev/world/scatter", { method: "POST" }, true),
  deleteAgent: (id) =>
    request(`/api/dev/world/agents/${encodeURIComponent(id)}`, { method: "DELETE" }, true),
  getApprovals: () => request("/api/dev/approvals", {}, true),
  resolveApproval: (id, action) =>
    request(`/api/dev/approvals/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify({ action }) }, true),
  resetWorld: () => request("/api/dev/world/reset", { method: "POST" }, true),

  // Workspace tools & web
  getWorkspaceTools: () => request("/api/workspace/tools"),
  getWorkspaceFiles: (path = ".") => request(`/api/workspace/files?path=${encodeURIComponent(path)}`),
  getWorkspaceFile: (path) => request(`/api/workspace/file?path=${encodeURIComponent(path)}`),
  getWorkspaceLogs: (limit = 30) => request(`/api/workspace/logs?limit=${limit}`),
  refreshWorkspaceTools: () => request("/api/dev/workspace/refresh-tools", { method: "POST" }, true),
  openInVSCode: (path = ".") => request(`/api/dev/workspace/open-vscode?path=${encodeURIComponent(path)}`, { method: "POST" }, true),
  runWorkspaceTool: (payload) => request("/api/dev/workspace/run", { method: "POST", body: JSON.stringify(payload) }, true),

  // Security Shield + Aegis Guard AI
  getSecurityStatus: () => request("/api/security/status"),
  securitySweep: () => request("/api/dev/security/sweep", { method: "POST" }, true),
  securityLockdown: (reason) => request("/api/dev/security/lockdown", { method: "POST", body: JSON.stringify({ reason }) }, true),
  securityUnlock: () => request("/api/dev/security/unlock", { method: "POST" }, true),
  securityScan: (payload) => request("/api/dev/security/scan", { method: "POST", body: JSON.stringify(payload) }, true),
  updateSecuritySettings: (payload) => request("/api/dev/security/settings", { method: "PATCH", body: JSON.stringify(payload) }, true),
  restoreQuarantined: (qid) => request(`/api/dev/security/quarantine/${encodeURIComponent(qid)}/restore`, { method: "POST" }, true),
  deleteQuarantined: (qid) => request(`/api/dev/security/quarantine/${encodeURIComponent(qid)}`, { method: "DELETE" }, true),

  // Docker Sandbox, Agent Venv & One-Way Shared Input
  getSandboxStatus: () => request("/api/sandbox/status"),
  getSharedFiles: () => request("/api/sandbox/shared-files"),
  updateSandboxSettings: (payload) => request("/api/dev/sandbox/settings", { method: "PATCH", body: JSON.stringify(payload) }, true),
  createAgentVenv: (recreate = false) => request(`/api/dev/sandbox/create-venv?recreate=${recreate}`, { method: "POST" }, true),
  buildDockerSandbox: () => request("/api/dev/sandbox/build-docker", { method: "POST" }, true),
  uploadSharedInput: (file) => {
    const fd = new FormData();
    fd.append("file", file);
    return request("/api/dev/sandbox/upload-input", { method: "POST", body: fd }, true);
  },
  importSharedFile: (path) => request("/api/dev/sandbox/import-file", { method: "POST", body: JSON.stringify({ path }) }, true),

  // Docker MCP Gateway (prvx / Playwright — Zero-Trust)
  getMcpStatus: () => request("/api/mcp/status"),
  startMcp: () => request("/api/dev/mcp/start", { method: "POST" }, true),
  stopMcp: () => request("/api/dev/mcp/stop", { method: "POST" }, true),
  updateMcpSettings: (payload) => request("/api/dev/mcp/settings", { method: "PATCH", body: JSON.stringify(payload) }, true),
  callMcpTool: (tool_name, argumentsObj = {}) =>
    request("/api/dev/mcp/call", { method: "POST", body: JSON.stringify({ tool_name, arguments: argumentsObj }) }, true),

  // BandLab Music Studio MCP (Zero-Trust)
  getBandLabStatus: () => request("/api/bandlab/status"),
  saveBandLabCreds: (payload) =>
    request("/api/dev/bandlab/credentials", { method: "POST", body: JSON.stringify(payload) }, true),
  startBandLab: () => request("/api/dev/bandlab/start", { method: "POST" }, true),
  stopBandLab: () => request("/api/dev/bandlab/stop", { method: "POST" }, true),
  callBandLabTool: (tool_name, argumentsObj = {}) =>
    request("/api/dev/bandlab/call", { method: "POST", body: JSON.stringify({ tool_name, arguments: argumentsObj }) }, true),

  // Open Knowledge Discovery & GitHub Studio
  getKnowledgeFeed: () => request("/api/knowledge/feed"),
  exploreKnowledge: (source, query = "") =>
    request("/api/knowledge/explore", { method: "POST", body: JSON.stringify({ source, query }) }),
  getGitHubStatus: () => request("/api/github/status"),
  saveGitHubCreds: (payload) =>
    request("/api/dev/github/credentials", { method: "POST", body: JSON.stringify(payload) }, true),
  callGitHubTool: (tool_name, argumentsObj = {}) =>
    request("/api/dev/github/call", { method: "POST", body: JSON.stringify({ tool_name, arguments: argumentsObj }) }, true),

  // Google Drive
  getGDriveStatus: () => request("/api/dev/gdrive/status", {}, true),
  uploadGDriveCredentials: (file) => {
    const fd = new FormData();
    fd.append("file", file);
    return request("/api/dev/gdrive/credentials", { method: "POST", body: fd }, true);
  },
  connectGDrive: () => request("/api/dev/gdrive/connect", { method: "POST" }, true),
  disconnectGDrive: () => request("/api/dev/gdrive/disconnect", { method: "POST" }, true),
  syncGDrive: (create_snapshot = false) =>
    request("/api/dev/gdrive/sync", { method: "POST", body: JSON.stringify({ create_snapshot }) }, true),
  restoreGDrive: () => request("/api/dev/gdrive/restore", { method: "POST" }, true),
};

export function connectWebSocket(onMessage) {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const url = `${proto}//${window.location.host}/ws`;
  const ws = new WebSocket(url);
  ws.onmessage = (e) => {
    try {
      onMessage(JSON.parse(e.data));
    } catch {
      // ignore malformed messages
    }
  };
  return ws;
}

import React, { useEffect, useState } from "react";
import { api } from "../api.js";

const ART_FILTERS = [
  { id: "all", label: "All" },
  { id: "music", label: "♪ Music" },
  { id: "painting", label: "🎨 Paintings" },
  { id: "text", label: "Writing" },
];

export default function ArtifactsPanel({ artifacts = [], echoState = null }) {
  const [expandedId, setExpandedId] = useState(null);
  const [filter, setFilter] = useState("all");
  const [feed, setFeed] = useState({ counts: { discoveries: 0, skills: 0 }, discoveries: [], skills: [] });
  const [exploring, setExploring] = useState("");

  const loadFeed = async () => {
    try {
      setFeed(await api.getKnowledgeFeed());
    } catch {
      // ignore transient errors
    }
  };

  useEffect(() => {
    loadFeed();
  }, [artifacts.length]);

  const handleExplore = async (source) => {
    setExploring(source);
    try {
      await api.exploreKnowledge(source, "");
      await loadFeed();
    } finally {
      setExploring("");
    }
  };

  const filtered = artifacts.filter((a) => {
    if (filter === "music") return a.kind === "music";
    if (filter === "painting") return a.kind === "painting";
    if (filter === "text") return !["music", "painting"].includes(a.kind);
    return true;
  });

  return (
    <>
      {echoState && (
        <div className="card" style={{ borderColor: "rgba(154, 230, 180, 0.35)", background: "rgba(22, 42, 36, 0.45)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
            <strong style={{ fontSize: 12, color: "#9ae6b4" }}>✦ Echo — Collective Poetry Sprite</strong>
            <span className="event-meta">
              {echoState.vocab_size || 0} vocab · {echoState.corpus_words || 0} words
            </span>
          </div>
          <div style={{ fontStyle: "italic", color: "#d6f5e3", fontSize: 12.5 }}>
            “{echoState.last_verse}”
          </div>
        </div>
      )}

      {/* Open Knowledge Discovery & Shared Skills Feed */}
      <div className="card" style={{ borderColor: "rgba(79, 209, 197, 0.32)" }}>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
          <strong style={{ fontSize: 12 }}>🌌 Open Knowledge &amp; Reels Feed</strong>
          <span className="event-meta">
            {feed.counts?.discoveries || 0} discoveries · {feed.counts?.skills || 0} skills
          </span>
        </div>
        <div className="row" style={{ gap: 5, marginBottom: 6 }}>
          {[
            ["wikipedia_random", "Wiki Random"],
            ["arxiv", "arXiv"],
            ["hackernews", "Hacker News"],
            ["openalex", "OpenAlex"],
            ["nasa", "NASA Space"],
          ].map(([src, label]) => (
            <button key={src} className="small" disabled={Boolean(exploring)} onClick={() => handleExplore(src)}>
              {exploring === src ? "…" : label}
            </button>
          ))}
        </div>
        {feed.discoveries?.length > 0 && (
          <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 110, overflowY: "auto" }}>
            {feed.discoveries.slice(0, 4).map((d, i) => (
              <div key={i} className="event-meta" style={{ borderTop: "1px solid var(--border)", paddingTop: 4 }}>
                <span className="badge">{d.source}</span>{" "}
                <strong style={{ color: "var(--text)" }}>{d.title}</strong>
                {d.url && (
                  <>
                    {" "}
                    <a href={d.url} target="_blank" rel="noreferrer" style={{ color: "var(--teal)" }}>↗</a>
                  </>
                )}
              </div>
            ))}
          </div>
        )}
        {feed.skills?.length > 0 && (
          <div className="event-meta" style={{ marginTop: 6, color: "#fbd38d" }}>
            Latest skill: <strong>{feed.skills[0].title}</strong> [{feed.skills[0].domain}] — {feed.skills[0].insight}
          </div>
        )}
      </div>

      <div className="filter-row">
        {ART_FILTERS.map((f) => (
          <button
            key={f.id}
            className={`small ${filter === f.id ? "primary" : ""}`}
            onClick={() => setFilter(f.id)}
          >
            {f.label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <div className="card muted" style={{ textAlign: "center", padding: 22 }}>
          No {filter === "all" ? "artifacts" : filter} yet. Use <strong>♪ Compose Song</strong> or{" "}
          <strong>🎨 Paint Picture</strong> below the map (or let agents roam!) to generate playable{" "}
          <code>.wav</code> music and <code>.svg</code> paintings synced to Drive.
        </div>
      ) : (
        filtered.map((art) => {
          const isOpen = expandedId === art.id || filtered.length <= 2;
          const isMusic = art.kind === "music" && art.media_url;
          const isPainting = art.kind === "painting" && art.media_url;
          return (
            <div key={art.id} className="card">
              <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
                <div>
                  <div style={{ fontWeight: 700 }}>{art.title}</div>
                  <div className="event-meta">
                    by {art.author_name} · T{art.tick}
                    {art.duration_sec ? ` · ${art.duration_sec}s WAV` : ""}
                    {art.provider_used ? ` · ${art.provider_used}` : ""}
                  </div>
                </div>
                <div className="row" style={{ gap: 6 }}>
                  <span className={`badge ${isMusic ? "local_fallback" : isPainting ? "decision" : ""}`}>
                    {art.kind}
                  </span>
                  {art.media_url && (
                    <a
                      href={art.media_url}
                      download={art.media_filename || true}
                      className="badge"
                      style={{ textDecoration: "none", color: "var(--teal)" }}
                    >
                      ↓ Save
                    </a>
                  )}
                  <button
                    className="small"
                    onClick={() => setExpandedId(expandedId === art.id ? null : art.id)}
                  >
                    {isOpen ? (isMusic || isPainting ? "ABC/SVG" : "Hide") : (isMusic || isPainting ? "Source" : "Read")}
                  </button>
                </div>
              </div>

              {isMusic && (
                <div style={{ marginTop: 8 }}>
                  <audio controls preload="metadata" src={art.media_url} style={{ width: "100%", height: 34 }} />
                </div>
              )}

              {isPainting && (
                <div style={{ marginTop: 8, borderRadius: 10, overflow: "hidden", border: "1px solid var(--border-strong)", background: "#060b14" }}>
                  <img
                    src={art.media_url}
                    alt={art.title}
                    style={{ display: "block", width: "100%", height: "auto" }}
                  />
                </div>
              )}

              {((!isMusic && !isPainting && isOpen) || (expandedId === art.id)) && (
                <pre className="artifact-pre">{art.content}</pre>
              )}
            </div>
          );
        })
      )}
    </>
  );
}

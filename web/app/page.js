"use client";

import { useCallback, useEffect, useState } from "react";
import { API, api, errorProblems, errorText } from "./api";
import TimetableGrid from "../components/TimetableGrid";

const SAMPLE_ACCOUNTS = [
  ["admin", "admin123", "Admin: upload, check, generate, publish"],
  ["ahmed", "teacher123", "Teacher: Dr. Ahmed (own timetable)"],
  ["karim", "teacher123", "Teacher: Dr. Karim (own timetable)"],
  ["student1", "student123", "Student: CS-1"],
  ["student2", "student123", "Student: CS-2"],
  ["sara", "student123", "Student: CS-2 repeater (extra Algorithms)"],
  ["omar", "student123", "Student: CS-1 repeater (extra Data Structures)"],
];

function Msg({ info }) {
  if (!info) return null;
  return (
    <div className={"msg " + info.type}>
      <div>{info.text}</div>
      {info.problems && info.problems.length > 0 && (
        <ul>
          {info.problems.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function Home() {
  const [token, setToken] = useState(null);
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(true);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loginErr, setLoginErr] = useState("");

  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState("");
  const [uploadMsg, setUploadMsg] = useState(null);
  const [checkMsg, setCheckMsg] = useState(null);
  const [genMsg, setGenMsg] = useState(null);
  const [runs, setRuns] = useState([]);
  const [runsMsg, setRunsMsg] = useState(null);
  const [preview, setPreview] = useState(null);
  const [timeLimit, setTimeLimit] = useState(60);

  const [myView, setMyView] = useState(null);
  const [viewMsg, setViewMsg] = useState(null);

  const [chatOpen, setChatOpen] = useState(false);
  const [chatStatus, setChatStatus] = useState(null);
  const [chatInput, setChatInput] = useState("");
  const [chatLog, setChatLog] = useState([]);
  const [chatBusy, setChatBusy] = useState(false);
  const [pendingSeed, setPendingSeed] = useState(null);
  const [seedMsg, setSeedMsg] = useState(null);

  const logout = useCallback(() => {
    localStorage.removeItem("tt_token");
    setToken(null);
    setUser(null);
    setRuns([]);
    setPreview(null);
    setMyView(null);
    setUploadMsg(null);
    setCheckMsg(null);
    setGenMsg(null);
    setRunsMsg(null);
    setViewMsg(null);
    setChatLog([]);
    setPendingSeed(null);
    setSeedMsg(null);
    setChatOpen(false);
  }, []);

  useEffect(() => {
    const saved = localStorage.getItem("tt_token");
    if (!saved) {
      setBooting(false);
      return;
    }
    api("/api/me", {}, saved)
      .then((me) => {
        setToken(saved);
        setUser(me);
      })
      .catch(() => localStorage.removeItem("tt_token"))
      .finally(() => setBooting(false));
  }, []);

  const loadRuns = useCallback(async (tok) => {
    try {
      const res = await api("/api/runs", {}, tok);
      setRuns(res.runs);
    } catch (err) {
      setRunsMsg({ type: "error", text: errorText(err) });
    }
  }, []);

  const loadMyTimetable = useCallback(async (tok) => {
    setViewMsg(null);
    try {
      const view = await api("/api/timetable", {}, tok);
      setMyView(view);
    } catch (err) {
      setMyView(null);
      if (err.status === 404) {
        setViewMsg({ type: "info", text: "No timetable is published yet. Please check again later." });
      } else {
        setViewMsg({ type: "error", text: errorText(err) });
      }
    }
  }, []);

  useEffect(() => {
    if (!token || !user) return;
    if (user.role === "admin") loadRuns(token);
    else loadMyTimetable(token);
  }, [token, user, loadRuns, loadMyTimetable]);

  useEffect(() => {
    if (!token || !user || user.role !== "admin") return;
    api("/api/chat/status", {}, token)
      .then((s) => setChatStatus(s))
      .catch(() => setChatStatus({ available: false, reason: "Cannot check Ollama." }));
    api("/api/chat/seed", {}, token)
      .then((res) => setPendingSeed(res.pending_seed))
      .catch(() => {});
  }, [token, user]);

  async function doChat(e) {
    if (e) e.preventDefault();
    const text = chatInput.trim();
    if (!text || chatBusy) return;
    const history = chatLog.filter((m) => m.role === "user" || m.role === "assistant").map((m) => ({
      role: m.role,
      content: m.content,
    }));
    setChatLog((log) => [...log, { role: "user", content: text }]);
    setChatInput("");
    setChatBusy(true);
    try {
      const res = await api("/api/chat", { method: "POST", json: { message: text, history } }, token);
      setChatLog((log) => [
        ...log,
        {
          role: "assistant",
          content: res.reply || "(no reply)",
          offline: res.ollama === false,
          timetable: res.timetable || null,
          generation: res.generation || null,
        },
      ]);
      if (res.pending_seed !== undefined) setPendingSeed(res.pending_seed);
      if (res.ollama === false) setChatStatus({ available: false, model: chatStatus?.model, reason: "Ollama is offline." });
    } catch (err) {
      setChatLog((log) => [...log, { role: "assistant", content: errorText(err), offline: true }]);
    } finally {
      setChatBusy(false);
    }
  }

  async function doConfirmSeed() {
    setBusy("seed-confirm");
    setSeedMsg(null);
    try {
      const res = await api("/api/chat/seed/confirm", { method: "POST" }, token);
      const counts = Object.entries(res.counts).map(([k, v]) => `${k}: ${v}`).join(", ");
      setSeedMsg({
        type: res.solvable ? "ok" : "info",
        text:
          `Seed draft loaded (${counts}). ` +
          (res.solvable ? "The data can be solved." : "The data is saved, but no timetable is possible:"),
        problems: res.reasons,
      });
      setPendingSeed(null);
      setPreview(null);
      setGenMsg(null);
      loadRuns(token);
    } catch (err) {
      setSeedMsg({ type: "error", text: errorText(err) });
    } finally {
      setBusy("");
    }
  }

  async function doDiscardSeed() {
    setBusy("seed-discard");
    setSeedMsg(null);
    try {
      await api("/api/chat/seed/discard", { method: "POST" }, token);
      setPendingSeed(null);
      setSeedMsg({ type: "info", text: "Seed draft discarded. Nothing was changed." });
    } catch (err) {
      setSeedMsg({ type: "error", text: errorText(err) });
    } finally {
      setBusy("");
    }
  }

  async function doLogin(e) {
    e.preventDefault();
    setLoginErr("");
    try {
      const res = await api("/api/login", { method: "POST", json: { username, password } });
      localStorage.setItem("tt_token", res.token);
      setToken(res.token);
      setUser(res.user);
      setPassword("");
    } catch (err) {
      setLoginErr(errorText(err));
    }
  }

  async function doUpload() {
    if (!file) {
      setUploadMsg({ type: "error", text: "Choose a seed JSON file first." });
      return;
    }
    setBusy("upload");
    setUploadMsg(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api("/api/upload", { method: "POST", body: form }, token);
      const counts = Object.entries(res.counts)
        .map(([k, v]) => `${k}: ${v}`)
        .join(", ");
      setUploadMsg({
        type: res.solvable ? "ok" : "info",
        text:
          `Uploaded ${res.filename}. Saved (${counts}). ` +
          (res.solvable
            ? "The data can be solved."
            : "The data is saved, but no timetable is possible:"),
        problems: res.reasons,
      });
      setPreview(null);
      setGenMsg(null);
      loadRuns(token);
    } catch (err) {
      const problems = errorProblems(err);
      setUploadMsg({
        type: "error",
        text: errorText({ detail: { message: err.detail && err.detail.message ? err.detail.message : errorText(err), problems } }),
        problems,
      });
    } finally {
      setBusy("");
    }
  }

  async function doCheck() {
    setBusy("check");
    setCheckMsg(null);
    try {
      const res = await api("/api/check", {}, token);
      const counts = Object.entries(res.counts)
        .map(([k, v]) => `${k}: ${v}`)
        .join(", ");
      if (res.valid) {
        setCheckMsg({ type: "ok", text: `Data is valid and a timetable is possible. (${counts})` });
      } else {
        setCheckMsg({
          type: "error",
          text: "Problems found in the data:",
          problems: [...res.problems, ...res.reasons],
        });
      }
    } catch (err) {
      setCheckMsg({ type: "error", text: errorText(err) });
    } finally {
      setBusy("");
    }
  }

  async function doGenerate() {
    setBusy("generate");
    setGenMsg(null);
    try {
      const res = await api(
        "/api/generate",
        { method: "POST", json: { time_limit_seconds: Number(timeLimit) || 60 } },
        token
      );
      if (res.status === "infeasible") {
        const lines = (res.message || "").split("\n");
        setGenMsg({
          type: "error",
          text: `Run #${res.run_id}: no timetable is possible.`,
          problems: lines.filter((l) => l.trim().startsWith("-")).map((l) => l.replace(/^\s*-\s*/, "")),
        });
      } else {
        setGenMsg({
          type: "ok",
          text: `Run #${res.run_id} saved as a draft. Status: ${res.status}, total gaps: ${res.gaps} hour(s).`,
        });
        loadRuns(token);
      }
    } catch (err) {
      setGenMsg({ type: "error", text: errorText(err) });
    } finally {
      setBusy("");
    }
  }

  async function doPreview(runId) {
    setRunsMsg(null);
    try {
      const view = await api(`/api/runs/${runId}`, {}, token);
      setPreview(view);
    } catch (err) {
      setRunsMsg({ type: "error", text: errorText(err) });
    }
  }

  async function doPublish(runId) {
    setBusy("publish-" + runId);
    setRunsMsg(null);
    try {
      const res = await api(`/api/runs/${runId}/publish`, { method: "POST" }, token);
      setRunsMsg({ type: "ok", text: res.message });
      loadRuns(token);
    } catch (err) {
      setRunsMsg({
        type: "error",
        text: errorText({ detail: { message: err.detail && err.detail.message ? err.detail.message : errorText(err), problems: errorProblems(err) } }),
        problems: errorProblems(err),
      });
    } finally {
      setBusy("");
    }
  }

  async function doExport(runId, filename) {
    try {
      const res = await fetch(`${API}/api/runs/${runId}/export.csv`, {
        headers: { Authorization: "Bearer " + token },
      });
      if (!res.ok) {
        let body = null;
        try {
          body = await res.json();
        } catch {}
        throw { status: res.status, detail: body ? body.detail : res.statusText };
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename || `timetable-run-${runId}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setRunsMsg({ type: "error", text: errorText(err) });
    }
  }

  if (booting) return <div className="page">Loading…</div>;

  if (!user) {
    return (
      <div className="page">
        <div className="login-wrap">
          <h1>Smart Timetable</h1>
          <p className="sub">Sign in to continue</p>
          <div className="card">
            <form onSubmit={doLogin}>
              <input
                type="text"
                placeholder="Username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
                required
              />
              <input
                type="password"
                placeholder="Password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
              <button type="submit">Log in</button>
            </form>
            {loginErr && <Msg info={{ type: "error", text: loginErr }} />}
          </div>
          <div className="card">
            <h2>Sample accounts</h2>
            <p className="hint">
              {SAMPLE_ACCOUNTS.map(([u, p, note]) => (
                <span key={u}>
                  <code>{u}</code> / <code>{p}</code> — {note}
                  <br />
                </span>
              ))}
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page">
      <header className="top">
        <h1>Smart Timetable</h1>
        <div className="row">
          <span className="who">
            {user.username} ({user.role}
            {user.cohort ? `, ${user.cohort}` : ""}
            {user.repeater ? ", repeater" : ""})
          </span>
          <button className="secondary" onClick={logout}>
            Log out
          </button>
        </div>
      </header>

      {user.role === "admin" && (
        <>
          <div className="card">
            <h2>Admin assistant</h2>
            <p className="hint">
              Uses Ollama with Llama 3.1 and tool calling. It can check data, generate a draft,
              show a timetable, explain failures and turn a pasted course list into a seed draft.
              It never assigns classes, invents data, runs SQL or publishes. The rest of the app
              still works when Ollama is off.
            </p>
            <p className="hint">
              Assistant status:{" "}
              {chatStatus === null
                ? "checking…"
                : chatStatus.available
                ? `online (${chatStatus.model})`
                : `offline — ${chatStatus.reason || "Ollama is not reachable."}`}
            </p>
            <div className="row">
              <button className="secondary" onClick={() => setChatOpen((v) => !v)}>
                {chatOpen ? "Hide assistant" : "Open assistant"}
              </button>
              {chatLog.length > 0 && (
                <button className="secondary" onClick={() => setChatLog([])}>
                  Clear chat
                </button>
              )}
            </div>
            {chatOpen && (
              <div className="chat">
                <div className="chat-log">
                  {chatLog.length === 0 && (
                    <p className="hint">
                      Try: &quot;check the data&quot;, &quot;generate a draft&quot;, &quot;show the timetable&quot;,
                      &quot;why did generation fail?&quot;, or paste a course list like
                      {" "}
                      <code>Course: Algorithms, CS-1, Dr. Ahmed, 2, 1</code> with Room, Cohort and
                      Teacher lines.
                    </p>
                  )}
                  {chatLog.map((m, i) => (
                    <div key={i} className={"chat-msg " + m.role + (m.offline ? " offline" : "")}>
                      <div className="chat-role">{m.role === "user" ? "Admin" : "Assistant"}</div>
                      <div className="chat-text">{m.content}</div>
                      {m.generation && (
                        <div className="hint" style={{ marginTop: 6 }}>
                          Generation result: run #{m.generation.run_id} · {m.generation.status}
                          {m.generation.gaps !== undefined && m.generation.gaps !== null
                            ? ` · ${m.generation.gaps} gap hour(s)`
                            : ""}
                          {" · not published"}
                        </div>
                      )}
                      {m.timetable && m.timetable.text && (
                        <pre className="seed-json chat-table">{m.timetable.text}</pre>
                      )}
                    </div>
                  ))}
                  {chatBusy && <p className="hint">Assistant is thinking…</p>}
                </div>
                <form className="row" onSubmit={doChat}>
                  <textarea
                    rows={3}
                    placeholder="Ask the assistant or paste a course list…"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) doChat(e);
                    }}
                    style={{ flex: 1, minWidth: 240, fontFamily: "inherit", fontSize: 14 }}
                  />
                  <button type="submit" disabled={chatBusy || !chatInput.trim()}>
                    {chatBusy ? "Sending…" : "Send"}
                  </button>
                </form>
              </div>
            )}
            {pendingSeed && (
              <div className="seed-review">
                <h3>Seed draft for review</h3>
                <p className="hint">
                  This draft is not loaded yet. Review it, then press Load to replace the stored
                  data and remove old runs. Load only works when the draft is valid.
                </p>
                {pendingSeed.missing && pendingSeed.missing.length > 0 && (
                  <div className="msg info">
                    <div>Missing information — ask the assistant or paste a corrected list:</div>
                    <ul>
                      {pendingSeed.missing.map((p, i) => (
                        <li key={i}>{p}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {pendingSeed.problems && pendingSeed.problems.length > 0 && (
                  <div className="msg error">
                    <div>Validation problems (not loaded):</div>
                    <ul>
                      {pendingSeed.problems.map((p, i) => (
                        <li key={i}>{p}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {pendingSeed.valid && (
                  <div className="msg ok">The draft is valid and ready to load.</div>
                )}
                <pre className="seed-json">{JSON.stringify(pendingSeed.seed, null, 2)}</pre>
                <div className="row">
                  <button
                    className="success"
                    onClick={doConfirmSeed}
                    disabled={!pendingSeed.valid || busy === "seed-confirm"}
                  >
                    {busy === "seed-confirm" ? "Loading…" : "Load this seed"}
                  </button>
                  <button
                    className="secondary"
                    onClick={doDiscardSeed}
                    disabled={busy === "seed-discard"}
                  >
                    Discard
                  </button>
                </div>
              </div>
            )}
            <Msg info={seedMsg} />
          </div>

          <div className="card">
            <h2>1. Upload seed file</h2>
            <p className="hint">
              The whole timetable data comes from one JSON file. Upload replaces the stored data and
              removes old runs.
            </p>
            <div className="row">
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => setFile(e.target.files[0] || null)}
              />
              <button onClick={doUpload} disabled={busy === "upload"}>
                {busy === "upload" ? "Uploading…" : "Upload"}
              </button>
            </div>
            <Msg info={uploadMsg} />
          </div>

          <div className="card">
            <h2>2. Check data</h2>
            <p className="hint">
              Checks the data stored in the database: structure, room capacity, working days and
              teacher availability.
            </p>
            <div className="row">
              <button className="secondary" onClick={doCheck} disabled={busy === "check"}>
                {busy === "check" ? "Checking…" : "Check data"}
              </button>
            </div>
            <Msg info={checkMsg} />
          </div>

          <div className="card">
            <h2>3. Generate timetable</h2>
            <p className="hint">
              Builds a draft from the data in the database. It does not reload any seed file. The
              clash checker must accept the draft before it can be published.
            </p>
            <div className="row">
              <label className="hint">
                Time limit (seconds):{" "}
                <input
                  type="number"
                  min="1"
                  max="600"
                  value={timeLimit}
                  onChange={(e) => setTimeLimit(e.target.value)}
                  style={{ width: 80 }}
                />
              </label>
              <button onClick={doGenerate} disabled={busy === "generate"}>
                {busy === "generate" ? "Generating…" : "Generate"}
              </button>
            </div>
            <Msg info={genMsg} />
          </div>

          <div className="card">
            <h2>4. Drafts and publishing</h2>
            {runs.length === 0 ? (
              <p className="hint">No timetable runs yet. Generate a draft first.</p>
            ) : (
              <table className="runs">
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Status</th>
                    <th>Gaps</th>
                    <th>Sessions</th>
                    <th>State</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id}>
                      <td>#{r.id}</td>
                      <td>
                        <span className={"pill " + r.status}>{r.status}</span>
                      </td>
                      <td>{r.gaps === null ? "—" : r.gaps}</td>
                      <td>{r.sessions}</td>
                      <td>
                        <span className={"pill " + (r.published ? "published" : "draft")}>
                          {r.published ? "published" : "draft"}
                        </span>
                      </td>
                      <td>
                        <div className="row">
                          <button className="secondary" onClick={() => doPreview(r.id)}>
                            Preview
                          </button>
                          <button
                            className="success"
                            onClick={() => doPublish(r.id)}
                            disabled={
                              r.published ||
                              !(r.status === "optimal" || r.status === "feasible") ||
                              busy === "publish-" + r.id
                            }
                          >
                            {r.published ? "Published" : "Publish"}
                          </button>
                          <button className="secondary" onClick={() => doExport(r.id)}>
                            Export CSV
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {runs.some((r) => r.status === "infeasible" && r.message) && (
              <div className="msg error" style={{ marginTop: 14 }}>
                {runs
                  .filter((r) => r.status === "infeasible" && r.message)
                  .map((r) => (
                    <div key={r.id} style={{ whiteSpace: "pre-line", marginBottom: 6 }}>
                      Run #{r.id}: {r.message}
                    </div>
                  ))}
              </div>
            )}
            <Msg info={runsMsg} />
          </div>

          {preview && (
            <>
              <div className="row" style={{ marginBottom: 10 }}>
                <button className="secondary" onClick={() => setPreview(null)}>
                  Close preview
                </button>
                <button className="secondary" onClick={() => doExport(preview.run.id)}>
                  Export CSV
                </button>
              </div>
              <TimetableGrid view={preview} />
            </>
          )}
        </>
      )}

      {user.role !== "admin" && (
        <>
          <div className="row" style={{ marginBottom: 16 }}>
            <button className="secondary" onClick={() => loadMyTimetable(token)}>
              Refresh
            </button>
            {myView && (
              <button className="secondary" onClick={() => doExport(myView.run.id)}>
                Export CSV
              </button>
            )}
          </div>
          <Msg info={viewMsg} />
          {myView && <TimetableGrid view={myView} />}
        </>
      )}
    </div>
  );
}

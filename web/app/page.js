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

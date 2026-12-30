export const API = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export async function api(path, options = {}, token = null) {
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = "Bearer " + token;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    options = { ...options, body: JSON.stringify(options.json) };
    delete options.json;
  }
  let res;
  try {
    res = await fetch(API + path, { ...options, headers, cache: "no-store" });
  } catch (err) {
    throw { status: 0, detail: "Cannot reach the server at " + API + ". Is the API running?" };
  }
  const text = await res.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    throw { status: res.status, detail: body && body.detail ? body.detail : body || res.statusText };
  }
  return body;
}

export function errorText(err) {
  const detail = err && err.detail !== undefined ? err.detail : err;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const lines = [];
    if (detail.message) lines.push(detail.message);
    if (Array.isArray(detail.problems) && detail.problems.length) {
      lines.push(detail.problems.map((p) => "• " + p).join("\n"));
    }
    if (lines.length) return lines.join("\n");
  }
  if (Array.isArray(detail)) return detail.map((p) => "• " + (p.msg || JSON.stringify(p))).join("\n");
  return String(detail || "Unknown error");
}

export function errorProblems(err) {
  if (err && err.detail && typeof err.detail === "object" && Array.isArray(err.detail.problems)) {
    return err.detail.problems;
  }
  return [];
}

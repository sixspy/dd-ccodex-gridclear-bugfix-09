export function createApi(tokenRef) {
  async function request(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (tokenRef.value) {
      headers.Authorization = "Bearer " + tokenRef.value;
    }
    if (options.body && !(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    const resp = await fetch(path, { ...options, headers });
    let data = null;
    const text = await resp.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { raw: text };
      }
    }
  if (!resp.ok) {
      const msg = (data && (data.detail || data.message)) || resp.statusText;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  return {
    get: (p) => request(p),
    post: (p, body) => request(p, { method: "POST", body }),
    health: () => request("/api/health"),
    login: (username, password) =>
      request("/api/login", { method: "POST", body: { username, password } }),
    periods: () => request("/api/market/periods"),
    days: () => request("/api/market/days"),
    units: () => request("/api/market/units"),
    participants: () => request("/api/market/participants"),
    bids: (periodId) => request(`/api/market/bids/${periodId}`),
    dashboard: (periodId) => request(`/api/market/dashboard/${periodId}`),
    gates: () => request("/api/gates"),
    closeGate: (pid) => request(`/api/gates/${pid}/close`, { method: "POST" }),
    runClearing: (payload) => request("/api/clearings/run", { method: "POST", body: payload }),
    snapshots: () => request("/api/snapshots"),
    sealSnapshot: (id) => request(`/api/snapshots/${id}/seal`, { method: "POST" }),
    ledger: () => request("/api/settlements/ledger"),
    postFormal: (periodId) =>
      request("/api/settlements/post_formal", { method: "POST", body: { period_id: periodId } }),
    voidSettlement: (payload) =>
      request("/api/settlements/void", { method: "POST", body: payload }),
    voidSettlements: () => request("/api/settlements/voids"),
    supplements: (settlementKey, includeVoided = true) => {
      const q = new URLSearchParams();
      if (settlementKey) q.set("settlement_key", settlementKey);
      q.set("include_voided", includeVoided ? "true" : "false");
      const qs = q.toString();
      return request("/api/audit/supplements" + (qs ? "?" + qs : ""));
    },
    addSupplement: (payload) =>
      request("/api/audit/supplements", { method: "POST", body: payload }),
    congestion: () => request("/api/congestion/status"),
    lockCongestion: (pid, remark) =>
      request(`/api/congestion/${pid}/lock`, { method: "POST", body: { remark } }),
    imbalance: () => request("/api/imbalance/list"),
    audits: () => request("/api/audit/logs"),
    runs: () => request("/api/clearings/runs"),
  };
}
"""Self-contained, zero-CDN Steward Governance Web Console served at GET /ui."""

from __future__ import annotations

from driftbridge import __version__

_STEWARD_CONSOLE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>DriftBridge — Steward Governance Console</title>
<style>
  :root {
    --bg: #0b101b;
    --panel: #131b2e;
    --panel-2: #1a253d;
    --border: #263454;
    --text: #e6edf7;
    --muted: #93a4c3;
    --ok: #22c55e;
    --warn: #f59e0b;
    --danger: #ef4444;
    --accent: #38bdf8;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: var(--sans);
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 16px 24px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .logo {
    width: 36px; height: 36px; border-radius: 8px;
    background: linear-gradient(135deg, #0ea5e9, #6366f1);
    display: grid; place-items: center; font-weight: 800; font-size: 18px;
  }
  h1 { margin: 0; font-size: 18px; }
  .subtitle { color: var(--muted); font-size: 12px; }
  .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  input[type="password"], input[type="text"] {
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 7px 10px;
    font-size: 13px;
    min-width: 210px;
  }
  button {
    background: var(--panel-2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 7px 12px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  button:hover { border-color: var(--accent); }
  button.primary { background: #0284c7; border-color: #0ea5e9; }
  button.approve { background: #15803d; border-color: #22c55e; }
  button.reject { background: #991b1b; border-color: #ef4444; }
  main { max-width: 1260px; margin: 0 auto; padding: 20px 24px 48px; }
  .kpis {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 12px;
    margin-bottom: 22px;
  }
  .kpi {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }
  .kpi-label { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  .kpi-val { font-size: 24px; font-weight: 700; margin-top: 4px; }
  .kpi-val.warn { color: var(--warn); }
  .kpi-val.danger { color: var(--danger); }
  .kpi-val.ok { color: var(--ok); }
  section {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px;
    margin-bottom: 20px;
  }
  section h2 { margin: 0 0 12px; font-size: 15px; display: flex; justify-content: space-between; align-items: center; }
  .banner {
    padding: 10px 14px;
    border-radius: 8px;
    margin-bottom: 16px;
    font-size: 13px;
    display: none;
  }
  .banner.show { display: block; }
  .banner.err { background: rgba(239,68,68,.15); border: 1px solid var(--danger); color: #fecaca; }
  .banner.ok { background: rgba(34,197,94,.15); border: 1px solid var(--ok); color: #bbf7d0; }
  .card {
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    margin-bottom: 12px;
  }
  .card-head { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; margin-bottom: 10px; }
  .mono { font-family: var(--mono); font-size: 12px; }
  .badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: .03em;
  }
  .badge.ACTIVE { background: rgba(34,197,94,.18); color: #86efac; }
  .badge.QUARANTINED { background: rgba(239,68,68,.2); color: #fca5a5; }
  .badge.PENDING_APPROVAL { background: rgba(245,158,11,.2); color: #fde68a; }
  .badge.SUSPECT { background: rgba(56,189,248,.2); color: #bae6fd; }
  .diff-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    gap: 10px;
    margin: 10px 0;
  }
  .diff-box {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px;
    font-size: 12px;
  }
  .diff-box h4 { margin: 0 0 6px; font-size: 11px; color: var(--muted); text-transform: uppercase; }
  .gate-row { display: flex; flex-wrap: wrap; gap: 10px; margin: 8px 0; font-size: 12px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 12px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .04em; }
  pre {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 12px;
    overflow-x: auto;
    font-family: var(--mono);
    font-size: 12px;
    max-height: 280px;
  }
  .muted { color: var(--muted); font-size: 13px; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <div class="logo">⊥</div>
    <div>
      <h1>DriftBridge — Steward Governance Console</h1>
      <div class="subtitle">LCIM Level 5 Runtime Semantic-Drift Governance · v__VERSION__</div>
    </div>
  </div>
  <div class="controls">
    <input id="apiToken" type="password" placeholder="API Token (if RBAC enabled)" autocomplete="off" />
    <input id="stewardName" type="text" placeholder="Steward ID (when auth off)" value="steward" style="min-width:160px;" />
    <button class="primary" id="refreshBtn">Refresh</button>
    <button id="metricsBtn">Prometheus /metrics</button>
  </div>
</header>

<main>
  <div id="banner" class="banner"></div>

  <div class="kpis">
    <div class="kpi"><div class="kpi-label">Registered Mappings</div><div class="kpi-val" id="kpiTotal">—</div></div>
    <div class="kpi"><div class="kpi-label">Quarantined (⊥)</div><div class="kpi-val danger" id="kpiQuarantined">—</div></div>
    <div class="kpi"><div class="kpi-label">Pending Steward Approval</div><div class="kpi-val warn" id="kpiPending">—</div></div>
    <div class="kpi"><div class="kpi-label">A2A Disclosure Units</div><div class="kpi-val" id="kpiDisclosure">—</div></div>
    <div class="kpi"><div class="kpi-label">Auth / RBAC Mode</div><div class="kpi-val ok" id="kpiAuth">—</div></div>
  </div>

  <section>
    <h2>
      <span>Pending Steward Approval Queue</span>
      <span class="muted" id="pendingHint">Escalated high-impact or non-unit semantic shifts</span>
    </h2>
    <div id="pendingList"><p class="muted">Loading pending repairs...</p></div>
  </section>

  <section>
    <h2>
      <span>Registered Semantic Mappings</span>
      <span class="muted">Latest version per mapping_id</span>
    </h2>
    <div style="overflow-x:auto;">
      <table>
        <thead>
          <tr>
            <th>Mapping ID</th>
            <th>Ver</th>
            <th>Status</th>
            <th>Units</th>
            <th>Transform</th>
            <th>Impact</th>
            <th>Provenance</th>
          </tr>
        </thead>
        <tbody id="mappingsBody"><tr><td colspan="7" class="muted">Loading...</td></tr></tbody>
      </table>
    </div>
  </section>

  <section id="drawerSection" style="display:none;">
    <h2>
      <span id="drawerTitle">Details</span>
      <button id="closeDrawerBtn">Close</button>
    </h2>
    <pre id="drawerContent"></pre>
  </section>
</main>

<script>
(function() {
  const tokenInput = document.getElementById("apiToken");
  const stewardInput = document.getElementById("stewardName");
  const banner = document.getElementById("banner");

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showBanner(msg, isError) {
    banner.textContent = msg;
    banner.className = "banner show " + (isError ? "err" : "ok");
  }

  function clearBanner() {
    banner.className = "banner";
    banner.textContent = "";
  }

  function authHeaders() {
    const h = { "Content-Type": "application/json" };
    const tok = tokenInput.value.trim();
    if (tok) {
      h["X-API-Key"] = tok;
    }
    return h;
  }

  async function apiFetch(path, opts) {
    const resp = await fetch(path, Object.assign({ headers: authHeaders() }, opts || {}));
    if (!resp.ok) {
      let detail = resp.statusText;
      try {
        const j = await resp.json();
        detail = j.detail || JSON.stringify(j);
      } catch (_) {}
      throw new Error("HTTP " + resp.status + ": " + detail);
    }
    const ct = resp.headers.get("content-type") || "";
    return ct.includes("application/json") ? resp.json() : resp.text();
  }

  function renderPending(items) {
    const container = document.getElementById("pendingList");
    if (!items.length) {
      container.innerHTML = '<p class="muted">No repair candidates currently awaiting steward approval.</p>';
      return;
    }
    container.innerHTML = items.map(function(item) {
      const mid = item.mapping_id;
      const cur = item.current_record || {};
      const dec = item.decision || {};
      const prop = dec.prospective_record || {};
      const ev = dec.evidence || {};
      const reasons = (dec.reasons || []).map(escapeHtml).join(" · ");
      return (
        '<div class="card">' +
          '<div class="card-head">' +
            '<div class="mono"><strong>' + escapeHtml(mid) + '</strong></div>' +
            '<span class="badge PENDING_APPROVAL">' + escapeHtml(dec.verdict || "ESCALATE_HUMAN") + '</span>' +
          '</div>' +
          '<div class="gate-row">' +
            '<span>Valid_sem: <strong>' + escapeHtml(String(dec.valid_sem)) + '</strong></span>' +
            '<span>Safe_op: <strong>' + escapeHtml(String(dec.safe_op)) + '</strong></span>' +
            '<span>Evidence: <strong>' + escapeHtml(Number(ev.composite_score || 0).toFixed(3)) + '</strong></span>' +
            '<span>Attestation: <span class="mono">' + escapeHtml(ev.attestation_id || "none") + '</span></span>' +
          '</div>' +
          '<div class="diff-grid">' +
            '<div class="diff-box"><h4>Current (v' + escapeHtml(cur.version) + ')</h4>' +
              '<div class="mono">expr: ' + escapeHtml(cur.transform_expr) + '</div>' +
              '<div class="mono">unit: ' + escapeHtml(cur.source_unit) + ' -> ' + escapeHtml(cur.target_unit) + '</div>' +
              '<div class="mono">boundary: ' + escapeHtml(cur.boundary_definition) + '</div>' +
              '<div class="mono">agg: ' + escapeHtml(cur.aggregation_window) + '</div>' +
            '</div>' +
            '<div class="diff-box"><h4>Proposed (v' + escapeHtml(prop.version) + ')</h4>' +
              '<div class="mono">expr: ' + escapeHtml(prop.transform_expr) + '</div>' +
              '<div class="mono">unit: ' + escapeHtml(prop.source_unit) + ' -> ' + escapeHtml(prop.target_unit) + '</div>' +
              '<div class="mono">boundary: ' + escapeHtml(prop.boundary_definition) + '</div>' +
              '<div class="mono">agg: ' + escapeHtml(prop.aggregation_window) + '</div>' +
            '</div>' +
          '</div>' +
          '<div class="muted">' + reasons + '</div>' +
          '<div class="actions">' +
            '<button class="approve" data-approve="' + escapeHtml(mid) + '">Approve &amp; Promote</button>' +
            '<input type="text" placeholder="Rejection reason" data-reason="' + escapeHtml(mid) + '" style="min-width:220px;" />' +
            '<button class="reject" data-reject="' + escapeHtml(mid) + '">Reject &amp; Keep ⊥</button>' +
          '</div>' +
        '</div>'
      );
    }).join("");

    container.querySelectorAll("[data-approve]").forEach(function(btn) {
      btn.addEventListener("click", async function() {
        const mid = btn.getAttribute("data-approve");
        try {
          await apiFetch("/repairs/" + encodeURIComponent(mid) + "/approve", {
            method: "POST",
            body: JSON.stringify({ steward: stewardInput.value.trim() || "steward" })
          });
          showBanner("Approved and promoted " + mid, false);
          await refreshAll();
        } catch (err) {
          showBanner(err.message, true);
        }
      });
    });

    container.querySelectorAll("[data-reject]").forEach(function(btn) {
      btn.addEventListener("click", async function() {
        const mid = btn.getAttribute("data-reject");
        const reasonEl = container.querySelector('[data-reason="' + CSS.escape(mid) + '"]');
        const reason = reasonEl && reasonEl.value.trim() ? reasonEl.value.trim() : "Rejected via Steward Console";
        try {
          await apiFetch("/repairs/" + encodeURIComponent(mid) + "/reject", {
            method: "POST",
            body: JSON.stringify({ steward: stewardInput.value.trim() || "steward", reason: reason })
          });
          showBanner("Rejected " + mid + " (held at ⊥)", false);
          await refreshAll();
        } catch (err) {
          showBanner(err.message, true);
        }
      });
    });
  }

  function renderMappings(records) {
    const tbody = document.getElementById("mappingsBody");
    if (!records.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="muted">No mappings registered yet.</td></tr>';
      return;
    }
    tbody.innerHTML = records.map(function(m) {
      return (
        '<tr>' +
          '<td class="mono">' + escapeHtml(m.mapping_id) + '</td>' +
          '<td>v' + escapeHtml(m.version) + '</td>' +
          '<td><span class="badge ' + escapeHtml(m.status) + '">' + escapeHtml(m.status) + '</span></td>' +
          '<td class="mono">' + escapeHtml(m.source_unit) + ' -> ' + escapeHtml(m.target_unit) + '</td>' +
          '<td class="mono">' + escapeHtml(m.transform_expr) + '</td>' +
          '<td>' + escapeHtml(m.impact_level) + '</td>' +
          '<td><button data-prov="' + escapeHtml(m.mapping_id) + '">PROV-O</button></td>' +
        '</tr>'
      );
    }).join("");

    tbody.querySelectorAll("[data-prov]").forEach(function(btn) {
      btn.addEventListener("click", async function() {
        const mid = btn.getAttribute("data-prov");
        try {
          const events = await apiFetch("/provenance/" + encodeURIComponent(mid));
          openDrawer("PROV-O Lineage: " + mid, JSON.stringify(events, null, 2));
        } catch (err) {
          showBanner(err.message, true);
        }
      });
    });
  }

  function openDrawer(title, text) {
    document.getElementById("drawerTitle").textContent = title;
    document.getElementById("drawerContent").textContent = text;
    document.getElementById("drawerSection").style.display = "block";
  }

  async function refreshAll() {
    clearBanner();
    try {
      const health = await apiFetch("/health");
      document.getElementById("kpiTotal").textContent = String(health.mappings_total ?? 0);
      document.getElementById("kpiQuarantined").textContent = String(health.quarantined_count ?? 0);
      document.getElementById("kpiPending").textContent = String(health.pending_approvals ?? 0);
      document.getElementById("kpiDisclosure").textContent = String((health.metrics || {}).disclosure_units_total ?? 0) + "u";
      document.getElementById("kpiAuth").textContent = health.auth_enabled ? "RBAC ON" : "OFF (Local)";

      const [pending, mappings] = await Promise.all([
        apiFetch("/repairs/pending"),
        apiFetch("/mappings")
      ]);
      renderPending(pending);
      renderMappings(mappings);
    } catch (err) {
      showBanner(err.message, true);
    }
  }

  document.getElementById("refreshBtn").addEventListener("click", refreshAll);
  document.getElementById("metricsBtn").addEventListener("click", async function() {
    try {
      const text = await apiFetch("/metrics");
      openDrawer("Prometheus Metrics (/metrics)", text);
    } catch (err) {
      showBanner(err.message, true);
    }
  });
  document.getElementById("closeDrawerBtn").addEventListener("click", function() {
    document.getElementById("drawerSection").style.display = "none";
  });

  refreshAll();
})();
</script>
</body>
</html>
"""


def render_steward_console_html() -> str:
    """Return the self-contained HTML for the DriftBridge Steward Governance Console."""
    return _STEWARD_CONSOLE_TEMPLATE.replace("__VERSION__", __version__)

/* FieldBrief interactive demo — browser-only simulation on synthetic repo outputs. */
(function () {
  "use strict";

  var D = window.FB_DATA;
  if (!D || !D.samples || !D.samples.length) return;

  function $(sel, root) {
    return (root || document).querySelector(sel);
  }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }

  var state = {
    sampleId: D.samples[0].id,
    provider: "mock",
    running: false,
    step: -1,
    draft: null,
    decisions: {},
    gateResults: null,
    compare: { retrieval: "section", prompt: "v2" },
    storyTimer: null,
  };

  // Plot order matches the Client story strip: situation → break → system → result → proof
  var STEPS = [
    {
      id: "situation",
      label: "Situation: messy SCADA + SOP binders",
      detail: "Control room gets constant alarms; crews wait on a cited next step",
    },
    {
      id: "breaks",
      label: "What breaks: alarm without a next step",
      detail: "Operators juggle trends, CMMS, and manuals; false or late triage costs crews",
    },
    {
      id: "system-detect",
      label: "System: provenance ingest + detection",
      detail: "Clean exports, quarantine bad rows, surface incident groups",
    },
    {
      id: "system-agent",
      label: "System: SOP RAG + guarded diagnosis",
      detail: "Section-aware TF-IDF retrieval; rules or llama3.2:3b; citation allowlist",
    },
    {
      id: "result",
      label: "Result: cited draft behind ApprovalGate",
      detail: "WO update queued; submit_work_order_update blocked until a human approves",
    },
    {
      id: "proof",
      label: "Proof: golden-set regression gate",
      detail: "20-case eval vs committed baseline_*.json in CI",
    },
  ];

  function sample() {
    for (var i = 0; i < D.samples.length; i++) {
      if (D.samples[i].id === state.sampleId) return D.samples[i];
    }
    return D.samples[0];
  }

  function pct(n) {
    return (100 * n).toFixed(0) + "%";
  }

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function esc(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setStatus(text, tone) {
    var el = $("#run-status");
    if (!el) return;
    el.textContent = text;
    el.dataset.tone = tone || "muted";
  }

  function renderSamplePicker() {
    var root = $("#sample-picker");
    if (!root) return;
    root.innerHTML = D.samples
      .map(function (s) {
        var active = s.id === state.sampleId ? " is-active" : "";
        return (
          '<button type="button" class="sample-chip' +
          active +
          '" data-sample="' +
          esc(s.id) +
          '" aria-pressed="' +
          (s.id === state.sampleId) +
          '">' +
          '<span class="sample-chip__asset">' +
          esc(s.asset) +
          " · " +
          esc(s.id) +
          "</span>" +
          '<span class="sample-chip__dx">' +
          esc(s.diagnosis) +
          "</span>" +
          '<span class="sample-chip__meta">' +
          esc(s.sensor) +
          " · " +
          esc(s.priority) +
          "</span>" +
          "</button>"
        );
      })
      .join("");
  }

  function renderPipeline() {
    var root = $("#pipeline");
    if (!root) return;
    var s = sample();
    var r = D.results;
    root.innerHTML = STEPS.map(function (st, i) {
      var cls = "pipe-step";
      if (i < state.step) cls += " is-done";
      else if (i === state.step) cls += " is-active";
      var extra = st.detail;
      if (i === 0 && state.step >= 0) {
        extra = "Synthetic Riverbend Water · seed " + r.seed + " · control room + field crews";
      } else if (i === 1 && state.step >= 1) {
        extra =
          r.detection.alerts +
          " alerts / " +
          r.detection.incident_groups +
          " groups still need a cited triage path";
      } else if (i === 2 && state.step >= 2) {
        extra =
          r.ingest.sensor_rows_loaded.toLocaleString() +
          " rows · " +
          r.ingest.quarantined +
          " quarantined · planted " +
          r.detection.detected +
          "/" +
          r.detection.planted_incidents;
      } else if (i === 3 && state.step >= 3) {
        extra =
          s.diagnosis +
          " · conf " +
          s.confidence +
          " · " +
          s.citations.join(", ") +
          " · recall@1 " +
          r.retrieval.section_aware["recall@1"].toFixed(3);
      } else if (i === 4 && state.step >= 4) {
        extra = s.work_order + " pending ApprovalGate · write tool blocked";
      } else if (i === 5 && state.step >= 5 && state.gateResults) {
        extra = state.gateResults.passed ? "GATE PASSED vs baseline" : "GATE FAILED / human risk";
      }
      return (
        '<div class="' +
        cls +
        '">' +
        '<div class="pipe-step__idx">' +
        (i + 1) +
        "</div>" +
        '<div class="pipe-step__body">' +
        '<div class="pipe-step__label">' +
        esc(st.label) +
        "</div>" +
        '<div class="pipe-step__detail">' +
        esc(extra) +
        "</div></div></div>"
      );
    }).join("");
  }

  function renderChart() {
    var svg = $("#telemetry-chart");
    if (!svg) return;
    var series = sample().series;
    var W = 640;
    var H = 230;
    var pad = { t: 22, r: 44, b: 30, l: 44 };
    var iw = W - pad.l - pad.r;
    var ih = H - pad.t - pad.b;
    var n = series.t.length;
    // Dual axis: PRESS (and VIB) on left, FLOW on right — avoid mixed-unit scale
    var leftKeys = [];
    if (series.PRESS) leftKeys.push("PRESS");
    if (series.VIB) leftKeys.push("VIB");
    var rightKeys = series.FLOW ? ["FLOW"] : [];
    function extent(keys) {
      var vals = [];
      keys.forEach(function (k) {
        series[k].forEach(function (v) {
          vals.push(v);
        });
      });
      var lo = Math.min.apply(null, vals);
      var hi = Math.max.apply(null, vals);
      var sp = hi - lo || 1;
      return { lo: lo - sp * 0.08, hi: hi + sp * 0.08 };
    }
    var L = extent(leftKeys.length ? leftKeys : rightKeys);
    var R = rightKeys.length ? extent(rightKeys) : L;
    function x(i) {
      return pad.l + (i / (n - 1)) * iw;
    }
    function yL(v) {
      return pad.t + ih - ((v - L.lo) / (L.hi - L.lo)) * ih;
    }
    function yR(v) {
      return pad.t + ih - ((v - R.lo) / (R.hi - R.lo)) * ih;
    }
    var colors = { PRESS: "#6d9bff", FLOW: "#6cc59a", VIB: "#d9a24b" };
    var reveal = state.step < 0 ? 1 : Math.min(1, 0.45 + state.step * 0.11);
    var showN = Math.max(2, Math.floor(n * reveal));
    function pathFor(keys, yfn) {
      return keys
        .map(function (k) {
          var pts = series[k]
            .slice(0, showN)
            .map(function (v, i) {
              return (i ? "L" : "M") + x(i).toFixed(1) + "," + yfn(v).toFixed(1);
            })
            .join(" ");
          return (
            '<path d="' +
            pts +
            '" fill="none" stroke="' +
            (colors[k] || "#98a3ba") +
            '" stroke-width="2"/>'
          );
        })
        .join("");
    }
    var es = series.event_start;
    var ee = series.event_end;
    var band =
      '<rect x="' +
      x(es).toFixed(1) +
      '" y="' +
      pad.t +
      '" width="' +
      Math.max(2, x(ee) - x(es)).toFixed(1) +
      '" height="' +
      ih +
      '" fill="rgba(224,112,122,0.12)"/>' +
      '<text x="' +
      (x(es) + 4).toFixed(1) +
      '" y="' +
      (pad.t + 12) +
      '" fill="#e0707a" font-size="10" font-family="IBM Plex Mono,monospace">planted window</text>';
    var grid = [0, 0.5, 1]
      .map(function (f) {
        var yy = pad.t + ih * (1 - f);
        var lv = L.lo + (L.hi - L.lo) * f;
        var rv = R.lo + (R.hi - R.lo) * f;
        return (
          '<line x1="' +
          pad.l +
          '" y1="' +
          yy +
          '" x2="' +
          (W - pad.r) +
          '" y2="' +
          yy +
          '" stroke="#1a2236"/>' +
          '<text x="' +
          (pad.l - 6) +
          '" y="' +
          (yy + 3) +
          '" text-anchor="end" fill="#6d9bff" font-size="10" font-family="IBM Plex Mono,monospace">' +
          lv.toFixed(0) +
          "</text>" +
          (rightKeys.length
            ? '<text x="' +
              (W - pad.r + 6) +
              '" y="' +
              (yy + 3) +
              '" fill="#6cc59a" font-size="10" font-family="IBM Plex Mono,monospace">' +
              rv.toFixed(0) +
              "</text>"
            : "")
        );
      })
      .join("");
    var allKeys = leftKeys.concat(rightKeys);
    var legend = allKeys
      .map(function (k, i) {
        var lx = pad.l + i * 100;
        var unit = k === "FLOW" ? " (right)" : k === "PRESS" ? " psi" : k === "VIB" ? " mm/s" : "";
        return (
          '<rect x="' +
          lx +
          '" y="' +
          (H - 14) +
          '" width="10" height="3" fill="' +
          (colors[k] || "#98a3ba") +
          '"/>' +
          '<text x="' +
          (lx + 14) +
          '" y="' +
          (H - 10) +
          '" fill="#98a3ba" font-size="10" font-family="IBM Plex Mono,monospace">' +
          k +
          unit +
          "</text>"
        );
      })
      .join("");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML =
      grid +
      band +
      pathFor(leftKeys, yL) +
      pathFor(rightKeys, yR) +
      legend +
      '<text x="' +
      pad.l +
      '" y="14" fill="#98a3ba" font-size="11" font-family="IBM Plex Mono,monospace">' +
      esc(sample().sensor) +
      " · dual-axis · synthetic 15-min · seed " +
      D.results.seed +
      "</text>";
    var cap = $("#chart-caption");
    if (cap) {
      cap.textContent =
        sample().diagnosis +
        " signature on " +
        sample().sensor +
        " (synthetic). Left axis: PRESS" +
        (series.VIB ? "/VIB" : "") +
        "; right axis: FLOW. Red band = planted incident window.";
    }
  }

  function metricCard(name, value, plain) {
    return (
      '<div class="metric">' +
      '<div class="metric__name">' +
      esc(name) +
      "</div>" +
      '<div class="metric__v">' +
      esc(value) +
      "</div>" +
      '<div class="metric__plain">' +
      esc(plain) +
      "</div>" +
      '<div class="metric__s">Synthetic</div></div>'
    );
  }

  function barRow(label, value, vmax, active, asPct) {
    var pctW = Math.max(2, (100 * value) / vmax);
    var display = asPct ? pct(value) : value.toFixed(3);
    return (
      '<button type="button" class="bar-row' +
      (active ? " is-active" : "") +
      '" data-bar="' +
      esc(label) +
      '">' +
      '<span class="bar-row__label">' +
      esc(label) +
      "</span>" +
      '<span class="bar-row__track"><span class="bar-row__fill" style="width:' +
      pctW.toFixed(1) +
      '%"></span></span>' +
      '<span class="bar-row__val">' +
      esc(display) +
      "</span></button>"
    );
  }

  function renderMetrics() {
    var root = $("#live-metrics");
    if (!root) return;
    var r = D.results;
    var m = state.provider === "mock" ? D.baselines.mock : D.baselines.ollama;
    var recall =
      state.compare.retrieval === "section"
        ? r.retrieval.section_aware["recall@1"]
        : r.retrieval.fixed["recall@1"];
    root.innerHTML =
      metricCard(
        "detection recall",
        r.detection.detected + "/" + r.detection.planted_incidents,
        "Planted incidents the detector found on seed " + r.seed + "."
      ) +
      metricCard(
        "diagnosis accuracy",
        pct(m.diagnosis_accuracy),
        state.provider === "mock"
          ? "Mock rules vs golden labels (100% by construction on this generator)."
          : "llama3.2:3b prompt v2 vs 20 golden labels."
      ) +
      metricCard(
        "escalation coverage",
        r.llm_guardrails.wrong_v2_escalated + "/" + r.llm_guardrails.wrong_v2_diagnoses,
        "Wrong model diagnoses sent to a human; 0 of 12 correct ones escalated."
      ) +
      metricCard(
        "recall@1",
        recall.toFixed(3),
        state.compare.retrieval === "section"
          ? "Top SOP chunk is the labeled section with the answer phrase."
          : "Fixed 280-char windows on the same 14 labeled queries."
      );

    var ret = $("#compare-retrieval");
    if (ret) {
      ret.innerHTML =
        barRow("fixed windows", r.retrieval.fixed["recall@1"], 1, state.compare.retrieval === "fixed", false) +
        barRow("section-aware", r.retrieval.section_aware["recall@1"], 1, state.compare.retrieval === "section", false) +
        '<p class="compare-plain">recall@1 — fraction of queries where rank-1 chunk is the labeled SOP section.</p>';
    }
    var prm = $("#compare-prompt");
    if (prm) {
      prm.innerHTML =
        barRow("prompt v1", 0.45, 1, state.compare.prompt === "v1", true) +
        barRow("prompt v2", D.baselines.ollama.diagnosis_accuracy, 1, state.compare.prompt === "v2", true) +
        '<p class="compare-plain">diagnosis accuracy — correct label / 20 golden cases (one variable: the prompt).</p>';
    }
  }

  function renderDraft() {
    var root = $("#draft-panel");
    if (!root) return;
    var s = sample();
    if (state.step < 4 || !state.draft) {
      root.innerHTML =
        '<div class="draft draft--empty"><p class="mono">approval queue empty</p><p>Run the demo to execute ingest → detect → retrieve → diagnose → draft on the selected golden case. <code>submit_work_order_update</code> stays blocked until Approve.</p></div>';
      return;
    }
    var d = state.draft;
    var decision = state.decisions[s.id];
    root.innerHTML =
      '<div class="draft">' +
      '<div class="draft__head"><span class="draft__wo">' +
      esc(d.work_order) +
      '</span><span class="draft__pri">' +
      esc(d.priority) +
      '</span><span class="pill">Synthetic draft</span></div>' +
      '<h3 class="draft__title">' +
      esc(d.title) +
      "</h3>" +
      '<p class="draft__summary">' +
      esc(d.summary) +
      "</p>" +
      '<ul class="draft__actions">' +
      d.actions
        .map(function (a) {
          return "<li>" + esc(a) + "</li>";
        })
        .join("") +
      "</ul>" +
      '<div class="draft__cites"><span class="mono">citations</span> ' +
      d.citations
        .map(function (c) {
          return "<code>" + esc(c) + "</code>";
        })
        .join(" ") +
      "</div>" +
      (d.escalate ? '<div class="draft__escalate" role="status">' + esc(d.escalate) + "</div>" : "") +
      '<div class="draft__claims" role="group" aria-label="Claims">' +
      d.claims
        .map(function (c, i) {
          return (
            '<label class="claim"><input type="checkbox" data-claim="' +
            i +
            '" ' +
            (c.default_checked ? "checked" : "") +
            (decision ? " disabled" : "") +
            "/><span><strong>" +
            esc(c.label) +
            "</strong> — " +
            esc(c.text) +
            "</span></label>"
          );
        })
        .join("") +
      "</div>" +
      '<div class="draft__btns">' +
      '<button type="button" class="btn p" id="btn-approve" ' +
      (decision ? "disabled" : "") +
      ">Approve write</button>" +
      '<button type="button" class="btn" id="btn-reject" ' +
      (decision ? "disabled" : "") +
      ">Reject</button>" +
      (decision
        ? '<span class="decision-badge decision-badge--' +
          decision +
          '">' +
          (decision === "approve" ? "Approved (simulated)" : "Rejected (simulated)") +
          "</span>"
        : '<span class="sub" style="margin:0">ApprovalGate — named human required for write</span>') +
      "</div></div>";

    var approve = $("#btn-approve");
    var reject = $("#btn-reject");
    if (approve) approve.onclick = function () {
      decide("approve");
    };
    if (reject) reject.onclick = function () {
      decide("reject");
    };
  }

  function decide(kind) {
    var s = sample();
    var checks = $$("#draft-panel [data-claim]");
    var accepted = checks
      .filter(function (c) {
        return c.checked;
      })
      .map(function (c) {
        return Number(c.getAttribute("data-claim"));
      });
    var falseAccepted = accepted.some(function (i) {
      return s.claims[i] && s.claims[i].correct === false;
    });
    var dxClaim = -1;
    for (var i = 0; i < s.claims.length; i++) {
      if (s.claims[i].kind === "diagnosis") dxClaim = i;
    }
    var dxAccepted = accepted.indexOf(dxClaim) !== -1;
    var ok = !falseAccepted && dxAccepted && kind === "approve";
    state.decisions[s.id] = kind;
    state.gateResults = {
      passed: kind === "reject" ? true : ok,
      reason:
        kind === "reject"
          ? "Draft left pending — write tool not invoked (matches non-interactive auto-deny)."
          : ok
            ? "Approved claims match golden label " + s.diagnosis + " for " + s.id + "."
            : "Approved claim disagrees with golden label — gate would fail.",
    };
    state.step = 5;
    renderPipeline();
    renderDraft();
    renderGateBanner();
    setStatus(state.gateResults.reason, state.gateResults.passed ? "ok" : "bad");
  }

  function renderGateBanner() {
    var el = $("#gate-banner");
    if (!el) return;
    if (!state.gateResults) {
      el.innerHTML =
        '<div class="gate gate--idle"><span class="mono">golden-set gate</span> — run the demo or the 20-case eval against <code>evals/baseline_' +
        state.provider +
        ".json</code>.</div>";
      return;
    }
    if (state.gateResults.batch) {
      var b = state.gateResults;
      el.innerHTML =
        '<div class="gate ' +
        (b.passed ? "gate--pass" : "gate--fail") +
        '"><div class="gate__title">' +
        (b.passed ? "GATE PASSED" : "GATE FAILED") +
        " vs baseline_" +
        state.provider +
        '.json</div><div class="gate__meta">diagnosis_accuracy ' +
        pct(b.accuracy) +
        " · citation_support_rate " +
        pct(b.citation) +
        " · escalation_rate " +
        pct(b.escalation) +
        " · n=" +
        b.n +
        " · synthetic</div>" +
        '<p class="gate__plain">' +
        esc(b.plain) +
        "</p></div>";
      return;
    }
    el.innerHTML =
      '<div class="gate ' +
      (state.gateResults.passed ? "gate--pass" : "gate--fail") +
      '"><div class="gate__title">' +
      (state.gateResults.passed ? "Decision recorded" : "Gate risk") +
      '</div><div class="gate__meta">' +
      esc(state.gateResults.reason) +
      "</div></div>";
  }

  function drawGateChart(svg, done, n, acc, target) {
    var W = 640;
    var H = 120;
    var pad = { t: 22, r: 12, b: 16, l: 40 };
    var iw = W - pad.l - pad.r;
    var ih = H - pad.t - pad.b;
    var bars = [];
    var correctBudget = Math.round(target * done);
    for (var i = 0; i < done; i++) {
      var x = pad.l + (i / n) * iw;
      var w = Math.max(2, iw / n - 1);
      var ok = i < correctBudget;
      var h = ih * (ok ? 1 : 0.35);
      var y = pad.t + ih - h;
      bars.push(
        '<rect x="' +
          x.toFixed(1) +
          '" y="' +
          y.toFixed(1) +
          '" width="' +
          w.toFixed(1) +
          '" height="' +
          h.toFixed(1) +
          '" fill="' +
          (ok ? "#6cc59a" : "#e0707a") +
          '" opacity="0.85"/>'
      );
    }
    var ty = pad.t + ih * (1 - target);
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML =
      '<text x="' +
      pad.l +
      '" y="14" fill="#98a3ba" font-size="11" font-family="IBM Plex Mono,monospace">running diagnosis_accuracy ' +
      pct(acc) +
      " · baseline " +
      pct(target) +
      "</text>" +
      '<line x1="' +
      pad.l +
      '" y1="' +
      ty +
      '" x2="' +
      (W - pad.r) +
      '" y2="' +
      ty +
      '" stroke="#6d9bff" stroke-dasharray="4 3"/>' +
      bars.join("");
  }

  async function runTriage(opts) {
    opts = opts || {};
    if (state.running) return;
    state.running = true;
    state.draft = null;
    state.gateResults = null;
    var btnRun = $("#btn-run");
    var btnDemo = $("#btn-demo");
    var btnGate = $("#btn-gate");
    if (btnRun) btnRun.disabled = true;
    if (btnDemo) btnDemo.disabled = true;
    if (btnGate) btnGate.disabled = true;
    setStatus("Simulating pipeline on synthetic Riverbend exports…", "accent");

    for (var i = 0; i < STEPS.length - 1; i++) {
      state.step = i;
      renderPipeline();
      renderChart();
      renderMetrics();
      if (i === 4) {
        var s = sample();
        state.draft = {
          work_order: s.work_order,
          priority: s.priority,
          title: s.title,
          summary: s.summary,
          actions: s.actions,
          citations: s.citations,
          escalate: s.escalate,
          claims: s.claims,
        };
        renderDraft();
      }
      setStatus("Stage " + (i + 1) + "/5 · " + STEPS[i].label, "accent");
      await sleep(opts.fast ? 220 : 360);
    }
    state.step = 4;
    renderPipeline();
    renderChart();
    setStatus("Draft in approval queue — review claims, then Approve or Reject.", "ok");
    state.running = false;
    if (btnRun) btnRun.disabled = false;
    if (btnDemo) btnDemo.disabled = false;
    if (btnGate) btnGate.disabled = false;
    renderGateBanner();
  }

  async function runGoldenGate(opts) {
    opts = opts || {};
    if (state.running) return;
    state.running = true;
    var btnRun = $("#btn-run");
    var btnDemo = $("#btn-demo");
    var btnGate = $("#btn-gate");
    if (btnRun) btnRun.disabled = true;
    if (btnDemo) btnDemo.disabled = true;
    if (btnGate) btnGate.disabled = true;
    var metrics = state.provider === "mock" ? D.baselines.mock : D.baselines.ollama;
    var n = metrics.n_cases;
    var chart = $("#gate-chart");
    state.step = 5;
    renderPipeline();
    for (var i = 1; i <= n; i++) {
      var target = metrics.diagnosis_accuracy;
      var correct = Math.round(target * i);
      var acc = correct / i;
      setStatus("Golden case " + i + "/" + n + " · provider=" + state.provider, "accent");
      if (chart) drawGateChart(chart, i, n, acc, target);
      await sleep(opts.fast ? 35 : 50);
    }
    state.gateResults = {
      batch: true,
      passed: true,
      accuracy: metrics.diagnosis_accuracy,
      citation: metrics.citation_support_rate,
      escalation: metrics.escalation_rate,
      n: n,
      plain:
        state.provider === "mock"
          ? "Mock rules hit 100% by construction on this generator — validates the harness, not model quality."
          : "llama3.2:3b hit 60% diagnosis accuracy; all 8 wrong answers escalated (0 false escalations on 12 correct).",
    };
    renderGateBanner();
    renderMetrics();
    setStatus(state.gateResults.plain, "ok");
    state.running = false;
    if (btnRun) btnRun.disabled = false;
    if (btnDemo) btnDemo.disabled = false;
    if (btnGate) btnGate.disabled = false;
  }

  async function runDemoStory() {
    if (state.running) return;
    state.sampleId = "G10";
    state.provider = "mock";
    state.decisions = {};
    state.draft = null;
    state.gateResults = null;
    state.step = -1;
    $$("[data-provider]").forEach(function (b) {
      var on = b.getAttribute("data-provider") === "mock";
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    renderSamplePicker();
    renderPipeline();
    renderChart();
    renderMetrics();
    renderDraft();
    renderGateBanner();
    var g = $("#gate-chart");
    if (g) g.innerHTML = "";
    setStatus("Client story replay: situation → break → system → result → proof (G10 main_break).", "accent");
    await runTriage({ fast: true });
    // Auto-approve correct claims only
    decide("approve");
    await sleep(400);
    state.provider = "ollama";
    $$("[data-provider]").forEach(function (b) {
      var on = b.getAttribute("data-provider") === "ollama";
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    await runGoldenGate({ fast: true });
    setStatus(
      "Plot complete: problem shown, system ran, cited draft approved, golden-set gate passed (synthetic).",
      "ok"
    );
  }

  function bindControls() {
    var btnDemo = $("#btn-demo");
    var btnRun = $("#btn-run");
    var btnGate = $("#btn-gate");
    if (btnDemo) btnDemo.onclick = function () {
      runDemoStory();
    };
    if (btnRun) btnRun.onclick = function () {
      runTriage();
    };
    if (btnGate) btnGate.onclick = function () {
      runGoldenGate();
    };

    var picker = $("#sample-picker");
    if (picker) {
      picker.onclick = function (e) {
        var btn = e.target.closest("[data-sample]");
        if (!btn || state.running) return;
        state.sampleId = btn.getAttribute("data-sample");
        state.draft = null;
        state.step = -1;
        state.gateResults = null;
        renderSamplePicker();
        renderPipeline();
        renderChart();
        renderDraft();
        renderMetrics();
        renderGateBanner();
        setStatus("Loaded " + state.sampleId + ". Run triage or Run the demo.", "muted");
      };
    }

    $$("[data-provider]").forEach(function (btn) {
      btn.onclick = function () {
        if (state.running) return;
        state.provider = btn.getAttribute("data-provider");
        $$("[data-provider]").forEach(function (b) {
          var on = b === btn;
          b.classList.toggle("is-active", on);
          b.setAttribute("aria-pressed", on ? "true" : "false");
        });
        state.gateResults = null;
        renderMetrics();
        renderGateBanner();
        var g = $("#gate-chart");
        if (g) g.innerHTML = "";
        setStatus(
          "Provider=" +
            (state.provider === "mock" ? "mock rules engine" : "cached llama3.2:3b baseline"),
          "muted"
        );
      };
    });

    var ret = $("#compare-retrieval");
    if (ret) {
      ret.onclick = function (e) {
        var btn = e.target.closest(".bar-row");
        if (!btn) return;
        state.compare.retrieval = btn.getAttribute("data-bar").indexOf("section") === 0 ? "section" : "fixed";
        renderMetrics();
      };
    }
    var prm = $("#compare-prompt");
    if (prm) {
      prm.onclick = function (e) {
        var btn = e.target.closest(".bar-row");
        if (!btn) return;
        state.compare.prompt = btn.getAttribute("data-bar").indexOf("v1") !== -1 ? "v1" : "v2";
        renderMetrics();
      };
    }
  }

  function init() {
    try {
      renderSamplePicker();
      renderPipeline();
      renderChart();
      renderMetrics();
      renderDraft();
      renderGateBanner();
      bindControls();
      setStatus("Select a golden case, or press Run the demo for the guided story (~15s).", "muted");
      document.documentElement.dataset.demoReady = "1";
      if (/[?&]autoplay=1\b/.test(location.search) || location.hash === "#autoplay") {
        setTimeout(function () {
          runDemoStory();
        }, 200);
      }
    } catch (err) {
      setStatus("Demo init error: " + err.message, "bad");
      if (typeof console !== "undefined") console.error(err);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

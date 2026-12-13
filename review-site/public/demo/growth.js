const get = id => document.getElementById(id);
const start = get("begin");
const availability = get("availability");
const feedback = get("feedback");
const route = "/api/s1-control?scenario=growth";
const legacyTargets = [2, 5, 10, 20, 2];
let current;
let sending = false;

function metric(value, suffix = "", digits = 0) {
  return Number.isFinite(value) ? value.toFixed(digits) + suffix : "—";
}

const evidencePanel = get("growth-evidence");
const evidenceStatus = get("evidence-status");
const evidenceDownload = get("evidence-download");
const evidenceExample = get("evidence-example");
let displayedRun;
let loadedEvidence;

function kst(value) {
  return new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }) + " KST";
}

async function showEvidence() {
  const trial = current;
  if (loadedEvidence === trial?.id || !trial?.has_evidence) return;
  loadedEvidence = trial.id;
  evidenceStatus.textContent = "이 회차의 서버 증빙을 불러오는 중입니다.";
  const evidenceUrl = route + "&evidence=" + encodeURIComponent(trial.id);
  try {
    const response = await fetch(evidenceUrl, { cache: "no-store", signal: AbortSignal.timeout(6500) });
    if (!response.ok) throw new Error();
    const report = await response.json();
    if (trial.id !== current?.id) return;
    if (report.run_id !== trial.id) throw new Error();
    const peak = report.stages.reduce((best, next) => (next.actual ?? 0) > (best.actual ?? 0) ? next : best);
    evidenceStatus.textContent = peak.window_s + "초간 " + peak.sent + "건 요청 · HTTP 200으로 완료 "
      + peak.ok + "건 · 서버 로그와 대조한 성공 " + peak.matched + "건"
      + " · 실제 " + metric(peak.actual, "회/초", 2);
    const sample = peak.samples.find(row => row.status === 200 && row.error === null && row.vm_log);
    if (sample) {
      get("sample-response-id").textContent = sample.request_id;
      get("sample-log-id").textContent = sample.vm_log.request_id;
      get("sample-response").textContent = "HTTP " + sample.status + " · " + metric(sample.client_ms, " ms", 3)
        + " · 요청 시작 " + kst(sample.started_at_utc);
      get("sample-log").textContent = "HTTP " + sample.vm_log.status_code + " · " + metric(sample.vm_log.duration_ms, " ms", 3)
        + " · " + kst(sample.vm_log.timestamp);
      evidenceExample.hidden = false;
    }
    evidenceDownload.href = evidenceUrl + "&download=1";
    evidenceDownload.hidden = false;
  } catch {
    if (trial.id !== current?.id) return;
    loadedEvidence = undefined;
    evidenceStatus.textContent = "서버 증빙을 불러오지 못했습니다. 이 항목을 닫았다가 다시 열어주세요.";
  }
}

evidencePanel.addEventListener("toggle", () => {
  if (evidencePanel.open) void showEvidence();
});

function renderEvidence(trial, rows) {
  const metadata = get("run-metadata");
  metadata.hidden = !trial?.started_at;
  if (trial?.started_at) {
    metadata.textContent = "회차 " + trial.id + " · 시험 접수 " + kst(trial.started_at);
  }
  evidencePanel.hidden = !rows.length;
  if (displayedRun !== trial?.id) {
    displayedRun = trial?.id;
    loadedEvidence = undefined;
    evidencePanel.open = false;
    evidenceExample.open = false;
    evidenceExample.hidden = true;
    evidenceDownload.hidden = true;
    evidenceDownload.removeAttribute("href");
  }
  if (!trial?.has_evidence) {
    evidenceStatus.textContent = "이 회차에는 공개 요청별 증빙이 없습니다. 새 시험에서 증빙을 수집합니다.";
  } else if (evidencePanel.open) {
    void showEvidence();
  }
}

function compareRows(trial, rows) {
  const [a, b] = [0, 4].map(size => rows.find(r => r.target === 20 && r.pool_size === size));
  get("pair").hidden = !(a && b);
  if (!a || !b) return;
  for (const [id, key, unit, digits] of [["app-pair", "vm_p95", " ms", 3], ["db-pair", "db_sessions", "건", 0]]) {
    const top = Math.max(a[key], b[key], 0.001);
    get(id).replaceChildren(...[a,b].map((row, i) => {
      const group = document.createElement("div");
      const label = document.createElement("dt");
      const value = document.createElement("dd");
      const bar = document.createElement("span");
      const fill = document.createElement("i");
      label.textContent = i ? "재사용" : "매번 연결";
      value.textContent = metric(row[key], unit, digits);
      bar.className = "comparison-bar" + (i ? " is-after" : "");
      bar.setAttribute("aria-hidden", "true");
      fill.style.setProperty("--fill", (100 * (row[key] ?? 0) / top) + "%");
      bar.append(fill);
      group.append(label, value, bar);
      return group;
    }));
  }
  const valid = [a,b].every(r => !r.stop && r.visitors === 100 && r.actual >= 19 &&
    r.sent && r.ok / r.sent >= 0.99 && r.matched === r.ok && r.db_sessions != null && r.vm_p95 != null);
  const improved = b.vm_p95 < a.vm_p95 && b.db_sessions / b.ok < a.db_sessions / a.ok;
  const result = trial.phase !== "complete" || !valid ? "비교 조건 미충족" :
    improved ? "앱 p95와 성공당 신규 세션 모두 감소" : "두 지표의 동시 개선은 확인되지 않았습니다.";
  get("pair-result").textContent = "조회 성공 " + a.ok + "/" + a.sent + " → " + b.ok + "/" + b.sent + "건 · " + result;
}

function renderLoad(rows, trial, targets) {
  const hasData = rows.length > 0;
  const values = new Map(rows.map(row => [row.index, row]));
  const peak = rows.reduce((highest, row) => Math.max(highest, row.actual ?? 0), 0);
  const sent = rows.reduce((total, row) => total + row.sent, 0);
  const ok = rows.reduce((total, row) => total + row.ok, 0);
  get("growth-headline").hidden = !hasData;
  get("peak-value").textContent = metric(peak, "회/초", Number.isInteger(peak) ? 0 : 2);
  get("success-value").textContent = ok + "/" + sent + "건";
  get("success-metric").classList.toggle("all-success", trial?.phase === "complete" && sent > 0 && sent === ok);
  const last = targets.length - 1;
  const returnRate = values.get(last)?.actual;
  get("return-value").textContent = metric(returnRate, "회/초", Number.isInteger(returnRate) ? 0 : 2);

  const isMeasuring = trial?.phase === "measuring";
  get("load-chart").hidden = !hasData && !isMeasuring;
  get("load-chart-caption").textContent = hasData ? "구간별 실제 요청률" : "시험 구간별 목표 요청률";
  const scale = Math.max(...targets, peak);
  const bars = targets.map((target, index) => {
    const value = hasData ? values.get(index)?.actual : target;
    const item = document.createElement("li");
    if (isMeasuring && index === trial.index) item.setAttribute("aria-current", "step");
    const name = document.createElement("span");
    name.textContent = trial?.profile === "festival-pair" ? ((index < 5 ? "전" : "후") + " · " + target) : index === 0 ? "평시" : index === last ? "복귀"
      : target >= 20 ? target / targets[0] + "배" : "증가";
    const number = document.createElement("strong");
    number.textContent = metric(value, "", Number.isInteger(value) ? 0 : 2);
    const bar = document.createElement("span");
    bar.className = "load-track";
    bar.setAttribute("aria-hidden", "true");
    const fill = document.createElement("i");
    fill.style.setProperty("--fill", (Number.isFinite(value) ? value / scale * 100 : 0) + "%");
    bar.append(fill);
    item.append(name, number, bar);
    return item;
  });
  get("load-bars").replaceChildren(...bars);
  get("load-bars").classList.toggle("paired", trial?.profile === "festival-pair");
  get("load-bars").classList.toggle("six-stages", targets.length === 6);
}

function render(data) {
  current = data.trial;
  const targets = current?.targets ?? legacyTargets;
  start.disabled = sending || data.status !== "ready";
  const status = {
    ready: "남은 공개 시험 " + data.remaining + "회",
    busy: "시험이 진행 중입니다. 화면을 열어 두면 관측이 갱신됩니다.",
    offline: "시험 실행기가 대기 중일 때 시작할 수 있습니다.",
    used: "준비한 공개 시험을 모두 사용했습니다.",
    cooldown: "잠시 뒤 다시 시작할 수 있습니다.",
  };
  availability.textContent = status[data.status] ?? status.offline;
  const labels = {
    preparing: "격리 시험 환경 준비 중",
    measuring: (current?.profile === "festival-pair" ? (current.index < 5 ? "매번 연결" : "연결 재사용") + " · " + (current.index + 1) + "/11" : "측정 중") + " · 목표 초당 " + targets[current?.index] + "회",
    complete: "요청량 증가와 평시 복귀 측정 완료",
    partial: current?.policy?.triggered === false ? "자동 적용 기준 미충족 · 기준 측정 종료" : "중단 기준 도달 · 수집한 표본 표시",
    failed: "시험 종료 · 완료 조건 미확인",
    expired: "시험 실행기를 확인할 수 없습니다.",
  };
  const phase = get("phase");
  phase.textContent = labels[current?.phase] ?? "대기 중";
  phase.dataset.phase = current?.phase ?? "";
  const decision = get("decision");
  decision.hidden = !current?.notice_count;
  if (!decision.hidden) {
    const row = current.policy?.observed;
    const mode = current.switched_at ? "자동 전환 완료 · 연결 풀 최대 4개"
      : current.policy?.triggered ? (current.phase === "measuring" ? "부하 감지 · 후보 API 확인 중" : "부하 감지 · 전환 미확인")
      : row ? "조건 미충족 · 자동 전환 보류" : current.visitor_route ? "실측 중 · 요청마다 DB 연결" : "자동 대응 판정 전";
    const ratio = row?.ok && row.db_sessions != null ? (100 * row.db_sessions / row.ok).toFixed(1) : "—";
    decision.textContent = mode + " · 공개 공지 " + current.notice_count + "건" +
      (current.visitor_route ? " · 축제 공지 연결 중" : "") +
      (current.reconnects ? " · 시험 중계 교체 " + current.reconnects + "회" : "") +
      (row ? " | 판단 근거 · 초당 " + metric(row.actual, "회", 2) + " · 성공 " + row.ok + "/" + row.sent +
        "건 · 로그 대조 " + row.matched + "건 · 성공 100건당 신규 세션 " + ratio + "개" : "");
  }
  const rows = current?.stages ?? [];
  compareRows(current, rows);
  renderLoad(rows, current, targets);
  renderEvidence(current, rows);
  get("growth-results").hidden = !rows.length;
  const cells = rows.map(row => {
    const tr = document.createElement("tr");
    const header = document.createElement("th");
    header.scope = "row";
    header.textContent = row.pool_size != null ? (row.pool_size ? "후" : "전") + " · " + row.target + "회/초" : row.index === targets.length - 1 ? "복귀 · 2회/초" : row.target + "회/초";
    tr.append(header);
    const success = row.sent ? row.ok + "/" + row.sent + "건 (" + (100 * row.ok / row.sent).toFixed(1) + "%)" : "—";
    for (const value of [metric(row.visitors, "명"), metric(row.actual, "", 2), success, metric(row.pc_p95, " ms", 2),
      metric(row.vm_p95, " ms", 2), metric(row.db_sessions, "건"), metric(row.cpu_peak, "%", 1)]) {
      const td = document.createElement("td");
      td.textContent = value;
      tr.append(td);
    }
    return tr;
  });
  get("measurements").replaceChildren(...cells);
  const matched = rows.reduce((total, row) => total + row.matched, 0);
  get("summary").textContent = rows.length
    ? "요청 ID로 대조한 성공 표본 " + matched + "건" + (current.cleaned ? " · 격리 시험 자원 정리 완료" : "")
    : "측정이 끝나면 구간별 결과가 표시됩니다.";
}

async function refresh() {
  try {
    const response = await fetch(route, { cache: "no-store", signal: AbortSignal.timeout(6500) });
    if (!response.ok) throw new Error();
    render(await response.json());
  } catch {
    start.disabled = true;
    availability.textContent = "시험 상태를 확인할 수 없습니다. 잠시 뒤 다시 확인합니다.";
  }
}
start.addEventListener("click", async () => {
  if (sending) return;
  sending = true;
  start.disabled = true;
  feedback.textContent = "";
  try {
    const response = await fetch(route, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "public-growth-start" }), signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) feedback.textContent = "지금은 시험을 시작할 수 없습니다. 준비 상태를 확인해 주세요.";
  } catch {
    feedback.textContent = "요청 결과를 확인할 수 없습니다. 화면의 진행 상태를 먼저 확인해 주세요.";
  } finally {
    sending = false;
    await refresh();
  }
});
async function poll() {
  if (!document.hidden && !sending) await refresh();
  setTimeout(poll, !document.hidden && ["preparing", "measuring"].includes(current?.phase) ? 2400 : 6000);
}
void poll();

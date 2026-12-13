const get = id => document.getElementById(id);
const start = get("begin");
const approve = get("approve");
const availability = get("availability");
const feedback = get("feedback");
const route = "/api/s1-control?scenario=approval";
const phaseLabels = {
  preparing: "격리 시험 환경 준비 중",
  observing: "DB 중단 후 장애 감지 중",
  awaiting: "복구 제안 · 승인 대기",
  rejected: "관리자 거절 · 복구 승인 종료",
  approved: "승인 접수 · LangGraph 복구 중",
  complete: "공지 조회 회복 확인",
  failed: "시험 종료 · 완료 조건 미확인",
  expired: "시험 종료 · 승인 시간 만료",
};
const formatTime = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
let current;
let sending = false;
let revision = 0;

function render(data) {
  current = data.trial;
  start.disabled = sending || data.status !== "ready";
  approve.hidden = current?.can_approve !== true;
  approve.disabled = sending;
  const availabilityLabels = {
    ready: "남은 공개 시험 " + data.remaining + "회",
    busy: "시험이 진행 중입니다. 시작한 브라우저 또는 관리자 Slack에서 승인할 수 있습니다.",
    offline: "시험 실행기가 대기 중일 때 시작할 수 있습니다.",
    used: "준비한 공개 시험을 모두 사용했습니다.",
    cooldown: "잠시 뒤 다시 시작할 수 있습니다.",
  };
  availability.textContent = availabilityLabels[data.status] ?? availabilityLabels.offline;
  if (current?.visitor_route) availability.textContent += " 축제 공지 조회가 시험 API에 연결됐습니다.";
  const phase = get("phase");
  phase.textContent = phaseLabels[current?.phase] ?? "대기 중";
  phase.dataset.phase = current?.phase === "awaiting" ? "outage" : (current?.phase ?? "");
  const evidence = current?.evidence;
  const result = current?.result;
  get("outcome").hidden = !evidence;
  if (evidence) {
    const recovered = current.phase === "complete" && result?.list === 200 && result?.detail === 200;
    const ended = ["failed","expired","rejected"].includes(current.phase);
    get("outcome-note").textContent = recovered ? "승인 복구를 완료한 실측 회차" : "이번 회차의 실측";
    get("outcome-time").textContent = formatTime.format(new Date(evidence.at)) + " KST · 장애 감지";
    get("outage-code").textContent = "HTTP " + evidence.routes.list[0];
    get("outage-detail").textContent = "PostgreSQL 종료 · 준비 상태와 공지 목록에서 각각 연속 "
      + evidence.routes.list.length + "회 실패";
    get("recovery-card").classList.toggle("result-success", recovered);
    get("recovery-code").textContent = recovered ? "HTTP " + result.list
      : current.phase === "rejected" ? "승인 거절" : ended ? "회복 미확인" : current.phase === "approved" ? "복구 중" : "승인 대기";
    get("recovery-detail").textContent = recovered ? "운영자 승인 후 DB 시작 " + result.starts + "회 · 기존 공지 상세 조회 성공"
      : ended ? "이 회차에서 승인 경로의 회복 완료를 확인하지 못했습니다."
      : current.phase === "approved" ? "LangGraph가 DB를 시작하고 조회 응답을 확인합니다."
      : "복구 승인을 누르면 LangGraph가 같은 제안을 재개합니다.";
  }
  for (const name of ["live", "ready", "list"]) {
    const finalCode = result?.[name];
    const measured = evidence?.routes[name];
    get(name + "-status").textContent = finalCode ? "HTTP " + finalCode
      : measured ? "HTTP " + measured[0] + (measured.length > 1 ? " × " + measured.length : "") : "—";
  }
  get("db-status").textContent = current?.phase === "complete" ? "실행 중 · 회복 확인"
    : evidence ? "장애 당시 종료됨" : "—";
  const history = [];
  function add(label, timestamp) {
    const item = document.createElement("li");
    item.textContent = label;
    if (timestamp) {
      const clock = document.createElement("time");
      clock.dateTime = timestamp;
      clock.textContent = formatTime.format(new Date(timestamp)) + " KST";
      item.append(clock);
    }
    history.push(item);
  }
  if (current) add("격리 시험 요청 접수", current.started_at);
  if (evidence) add("연속 503과 PostgreSQL 중단 확인 · 요청 로그 " + evidence.matched.length + "개 경로 대조", evidence.at);
  if (current?.approved_at) add(current.decision_channel === "slack" ? "Slack 관리자 승인" : "웹 평가자 승인", current.approved_at);
  if (current?.rejected_at) add("Slack 관리자 거절", current.rejected_at);
  if (current?.phase === "complete") {
    add("LangGraph 재개 · DB 시작 " + result.starts + "회");
    add("공지 목록 연속 정상 · 기존 공지 상세 HTTP " + result.detail);
  }
  get("events").replaceChildren(...history);
  get("summary").textContent = current?.phase === "complete"
    ? (result.cleaned ? "격리 시험 자원 정리 완료" : "격리 시험 자원 정리 확인 중")
      + (result.visitor_verified === true ? " · 공개 주소 목록·상세 HTTP 200 확인"
        : result.visitor_verified === false ? " · 공개 주소 회복 미확인" : "")
    : current?.phase === "awaiting" ? "제안 " + evidence.proposal_id.slice(0,8) + " · 웹과 관리자 Slack 공통 기한 " + formatTime.format(new Date(current.approve_until)) + " KST"
    : current?.phase === "rejected" ? "관리자가 Slack에서 거절했습니다. 추가 승인은 차단됩니다."
    : current?.phase === "expired" ? "승인 없이 시험이 종료됐습니다."
    : "시험 환경의 관측 결과가 여기에 표시됩니다.";
}

async function refresh() {
  const seq = ++revision;
  try {
    const response = await fetch(route, { cache: "no-store", signal: AbortSignal.timeout(6500) });
    if (!response.ok) throw new Error();
    const next = await response.json();
    if (seq === revision) render(next);
  } catch {
    start.disabled = true;
    approve.disabled = true;
    availability.textContent = "시험 상태를 확인할 수 없습니다. 잠시 뒤 다시 확인합니다.";
  }
}

async function perform(body) {
  if (sending) return;
  revision++;
  sending = true;
  start.disabled = true;
  approve.disabled = true;
  feedback.textContent = "";
  try {
    const response = await fetch(route, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) feedback.textContent = response.status === 403
      ? "이 시험을 시작한 브라우저에서 승인해 주세요."
      : "시험이나 승인 상태가 바뀌었습니다. 화면을 확인해 주세요.";
  } catch {
    feedback.textContent = "요청 결과를 확인할 수 없습니다. 화면의 진행 상태를 먼저 확인해 주세요.";
  } finally {
    sending = false;
    await refresh();
  }
}
start.addEventListener("click", () => perform({ op: "public-approval-start" }));
approve.addEventListener("click", () => {
  if (current?.can_approve) perform({ op: "review-approve", id: current.id, proposal_id: current.evidence.proposal_id });
});
async function poll() {
  if (!document.hidden && !sending) await refresh();
  setTimeout(poll, document.hidden ? 5000 : (current && ["preparing", "observing", "awaiting", "approved"].includes(current.phase) ? 2200 : 6000));
}
void poll();

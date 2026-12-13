const byId = id => document.getElementById(id);
const write = (id, value) => { byId(id).textContent = value; };
const play = byId("play");
const list = byId("step-list");
const route = "/api/s1-control?scenario=approval";
const labels = ["이상 감지", "복구 제안", "운영자 승인", "DB 시작", "조회 회복"];
const timezone = "Asia/Seoul";
const date = new Intl.DateTimeFormat("ko-KR", { timeZone: timezone, dateStyle: "long" });
const time = new Intl.DateTimeFormat("ko-KR", {
  timeZone: timezone, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", fractionalSecondDigits: 3,
});
const format = (value, formatter = time) => value && Number.isFinite(Date.parse(value)) ? formatter.format(new Date(value)) : "미기록";
const phases = {
  preparing: "격리 시험 준비 중",
  observing: "장애 관측 중",
  awaiting: "복구 승인 대기",
  approved: "승인 후 복구 확인 중",
  rejected: "Slack 관리자 거절",
  complete: "조회 회복 확인",
  expired: "시험 종료 · 승인 또는 관측 시간이 지남",
  failed: "시험 종료 · 완료 조건 미확인",
};
let trial;
let stages = [];
let current = 0;
let following = true;
let mode = "idle";
let timer;
let refreshing;

const buttons = labels.map((label, index) => {
  const row = document.createElement("li");
  const button = document.createElement("button");
  const number = document.createElement("span");
  button.type = "button";
  button.disabled = true;
  button.className = "step-button";
  number.className = "step-number";
  number.setAttribute("aria-hidden", "true");
  number.textContent = index + 1;
  button.append(number, label);
  button.addEventListener("click", () => {
    clearTimeout(timer);
    following = false;
    mode = "idle";
    current = index;
    render();
  });
  row.append(button);
  list.append(row);
  return button;
});

function buildStages(run) {
  const evidence = run?.evidence;
  if (!evidence) return [];
  const count = evidence.routes.list.length;
  const ended = ["expired","failed","rejected"].includes(run.phase);
  const rows = [
    { at: evidence.at, title: "DB 의존 경로 장애 감지",
      description: "앱은 살아 있지만 준비 상태와 공지 목록이 실패했습니다.",
      facts: [["준비 상태·목록", "각각 HTTP 503 연속 " + count + "회"],
        ["첫 503 관측", format(evidence.first_503_at)], ["요청 로그 대조", evidence.matched.length + "개 경로"]] },
    { at: evidence.proposal_at ?? evidence.at, title: "PostgreSQL 시작 제안",
      description: "종료된 PostgreSQL 컨테이너를 확인해 복구를 제안했습니다.",
      facts: [["DB 상태", "종료 확인"], ["제안 ID", evidence.proposal_id],
        ["승인 상태", run.approved_at ? "승인 완료" : ended ? "시험 종료" : "승인 대기"]] },
  ];
  if (run.rejected_at) rows.push({at:run.rejected_at,title:"관리자가 Slack에서 거절",description:"이 제안으로는 DB를 시작할 수 없습니다.",facts:[["제안 ID",evidence.proposal_id]]});
  if (run.approved_at) rows.push({
    at: run.approved_at, title: run.decision_channel === "slack" ? "관리자가 Slack에서 승인" : "평가자가 복구를 승인", description: "먼저 접수된 결정으로 이 제안의 추가 승인을 차단했습니다.",
    facts: [["승인 대상", evidence.proposal_id]],
  });
  if (run.approved_at && (run.db_started_at || run.result?.starts === 1)) rows.push({
    at: run.db_started_at, title: "LangGraph 재개와 DB 시작", description: "승인된 복구 절차에서 격리 PostgreSQL을 시작했습니다.",
    facts: [["실행 결과", run.result?.starts === 1 ? "DB 시작 1회" : "시작 명령 완료"],
      ...(run.result?.execution_id ? [["실행 ID", run.result.execution_id]] : [])],
  });
  if (rows.length === 4 && run.result?.list === 200 && run.result?.detail === 200) rows.push({
    at: run.result.verified_at, title: "준비 상태와 공지 조회 회복",
    description: "준비 상태와 목록이 각각 연속 세 번 HTTP 200을 반환했고 기존 공지 상세도 열렸습니다.",
    facts: [["목록·상세", "HTTP 200 · 기존 공지 일치"], ["임시 시험 자원", run.result.cleaned ? "정리 완료" : "정리 확인 중"]],
    recovered: true,
  });
  return rows;
}

function displayFacts(facts) {
  byId("phase-facts").replaceChildren(...facts.map(([name, value]) => {
    const row = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = value;
    row.append(dt, dd);
    return row;
  }));
}

function render() {
  const stage = stages[current];
  const recovered = stage?.recovered === true;
  const evidence = stage ? trial.evidence : null;
  for (const [index, button] of buttons.entries()) {
    button.disabled = index >= stages.length;
    if (stage && current === index) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  }
  play.disabled = !stages.length;
  play.classList.toggle("is-playing", mode === "playing");
  write("play-label", { idle: "최신 회차 재생", playing: "재생 일시정지", paused: "이어서 재생", ended: "처음부터 재생" }[mode]);
  write("step-count", (stage ? current + 1 : "—") + " / " + labels.length);
  write("phase-clock", stage?.at ? (current === 2 ? "Vercel 승인 기록" : "Solid Cloud 관측") : "");
  write("phase-time", stage?.at ? format(stage.at) + " KST" : stage ? "정확한 시각 미기록" : "");
  byId("phase-time").dateTime = stage?.at ?? "";
  write("detail-heading", stage?.title ?? (trial ? phases[trial.phase] : "공개 시험 기록 확인 중") ?? "공개 시험 대기");
  write("detail-text", stage?.description ?? (trial ? "관측 기록이 들어오면 해당 단계가 표시됩니다." : "공개 S1 실행 내역을 불러옵니다."));
  displayFacts(stage?.facts ?? []);

  for (const name of ["live", "ready", "list"]) {
    const code = recovered ? trial.result[name] : evidence?.routes[name]?.at(-1);
    write(name + "-code", code ?? "—");
    byId(name + "-code").classList.toggle("ok", code === 200);
    byId(name + "-code").classList.toggle("warn", Boolean(code && code !== 200));
  }
  write("service-state", recovered ? "조회 회복 확인" : evidence ? "장애 당시 관측값" : "관측 대기");
  byId("service-state").classList.toggle("recovered", recovered);
  write("status-caption", recovered ? "회복 확인 때 수집한 응답" : "장애를 확인할 때 수집한 응답");
  write("notice-result", recovered ? "기존 검증 공지 상세 조회 성공 · HTTP 200"
    : evidence ? "준비 상태와 공지 목록이 각각 연속 503" : "");
  byId("notice-result").classList.toggle("recovered", recovered);

  const outcome = trial?.result;
  const start = trial?.evidence?.first_503_at;
  const end = outcome?.verified_at;
  const elapsed = start && end ? Date.parse(end) - Date.parse(start) : NaN;
  write("recovery-duration", Number.isFinite(elapsed) && elapsed >= 0 ? (elapsed / 1000).toFixed(3) : "—");
  write("measure-range", Number.isFinite(elapsed) && elapsed >= 0 ? format(start) + " ~ " + format(end) + " KST" : "시작과 종료가 모두 기록된 회차에 표시");
  write("approved-starts", outcome?.starts ?? "—");
  write("duplicate-starts", outcome?.duplicate_starts ?? "—");
  write("fallback-result", outcome?.starts === 1 ? "같은 격리 DB 컨테이너를 시작했습니다." : "승인 실행 결과가 확인되면 표시합니다.");
}

function accept(run) {
  const same = trial?.id === run?.id;
  if (!same) {
    clearTimeout(timer);
    following = true;
    mode = "idle";
  }
  trial = run;
  stages = buildStages(run);
  if (following || !same) current = Math.max(0, stages.length - 1);
  current = Math.min(current, Math.max(0, stages.length - 1));
  write("run-date", run ? format(run.started_at, date) : "시험 기록 없음");
  write("run-state", run ? phases[run.phase] ?? "시험 상태 확인 중" : "공개 S1을 시작하면 연결됩니다.");
  write("replay-hint", "최신 회차가 바뀌면 자동으로 반영됩니다.");
  render();
}

function refresh() {
  if (refreshing) return refreshing;
  refreshing = (async () => {
    try {
      const response = await fetch(route, { cache: "no-store", signal: AbortSignal.timeout(6500) });
      if (!response.ok) throw new Error("Timeline unavailable");
      const data = await response.json();
      byId("load-error").hidden = true;
      accept(data.trial);
      return true;
    } catch {
      write("load-error", trial ? "최신 상태에 연결하지 못했습니다. 마지막으로 확인한 공개 결과를 표시합니다."
        : "최신 공개 S1 기록을 불러오지 못했습니다. 다시 시도하거나 보관 기록을 열 수 있습니다.");
      byId("load-error").hidden = false;
      if (!trial) write("detail-heading", "최신 기록 연결 대기");
      return false;
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

function nextStep() {
  timer = window.setTimeout(() => {
    if (current < stages.length - 1) current++;
    if (current >= stages.length - 1) mode = "ended";
    else nextStep();
    render();
  }, 1450);
}

play.addEventListener("click", async () => {
  if (mode === "playing") {
    clearTimeout(timer);
    mode = "paused";
    render();
    return;
  }
  if (!await refresh() || !stages.length) return;
  if (mode !== "paused" || current >= stages.length - 1) current = 0;
  following = false;
  mode = stages.length > 1 ? "playing" : "ended";
  render();
  if (mode === "playing") nextStep();
});

list.addEventListener("keydown", event => {
  const index = buttons.indexOf(event.target);
  const moves = { ArrowDown: index + 1, ArrowRight: index + 1, ArrowUp: index - 1,
    ArrowLeft: index - 1, Home: 0, End: stages.length - 1 };
  if (index < 0 || !Object.hasOwn(moves, event.key)) return;
  event.preventDefault();
  const button = buttons[Math.max(0, Math.min(stages.length - 1, moves[event.key]))];
  button.click();
  button.focus();
});

async function poll() {
  if (!document.hidden) await refresh();
  const active = trial && ["preparing", "observing", "awaiting", "approved"].includes(trial.phase);
  window.setTimeout(poll, active ? 2500 : 5500);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) void refresh(); });
void poll();

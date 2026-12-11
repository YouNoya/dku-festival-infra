const get = (id) => document.getElementById(id);
const playButton = get("play");
const stepList = get("step-list");
const STEP_DELAY_MS = 1550;

let recording;
let buttons = [];
let current = 0;
let playback = "idle";
let timer = null;

function write(id, value) {
  get(id).textContent = value;
}

function cancelTimer() {
  window.clearTimeout(timer);
  timer = null;
}

function setPlayback(next) {
  playback = next;
  const labels = {
    idle: "S1 실험 재생",
    playing: "재생 일시정지",
    paused: "이어서 재생",
    finished: "처음부터 재생",
  };
  write("play-label", labels[next]);
  playButton.classList.toggle("is-playing", next === "playing");
  write("replay-hint", next === "playing"
    ? "저장된 기록을 단계별로 재생 중"
    : "단계를 선택해 해당 시점의 근거를 확인하세요.");
}

function showFacts(facts) {
  const rows = facts.map(([label, value]) => {
    const row = document.createElement("div");
    const name = document.createElement("dt");
    const description = document.createElement("dd");
    name.textContent = label;
    description.textContent = value;
    row.append(name, description);
    return row;
  });
  get("phase-facts").replaceChildren(...rows);
}

function showStatus(stage) {
  const recovered = stage.state === "recovered";
  const evidence = recovered ? recording.status.recovery : recording.status.detection;
  const outcome = recording.outcome;
  for (const route of ["live", "ready", "list"]) {
    const code = get(route + "-code");
    code.textContent = evidence[route];
    code.classList.toggle("ok", evidence[route] === 200);
    code.classList.toggle("warn", evidence[route] !== 200);
  }

  const state = get("service-state");
  state.textContent = recovered ? "조회 회복 확인" : stage.state === "pending" ? "회복 확인 대기" : "DB 의존 경로 장애";
  state.classList.toggle("recovered", recovered);
  write("status-caption", recovered ? "회복 후 확인한 응답" : "장애 감지에 사용한 관측 표본");
  const notice = get("notice-result");
  notice.textContent = recovered && outcome.noticePreserved
    ? "기존 검증 공지 상세 조회 성공 · HTTP " + outcome.noticeStatus
    : "준비 상태와 목록에서 연속 503 확인";
  notice.classList.toggle("recovered", recovered);
}

function selectStage(index) {
  current = index;
  const stage = recording.stages[index];
  for (const [i, button] of buttons.entries()) {
    if (i === current) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  }
  write("step-count", (index + 1) + " / " + recording.stages.length);
  write("phase-clock", stage.clock);
  write("phase-time", stage.time + " KST");
  get("phase-time").dateTime = stage.dateTime;
  write("detail-heading", stage.heading);
  write("detail-text", stage.description);
  showFacts(stage.facts);
  showStatus(stage);
}

function selectManually(index) {
  cancelTimer();
  selectStage(index);
  setPlayback(index === recording.stages.length - 1 ? "finished" : "idle");
}

function scheduleNext() {
  timer = window.setTimeout(() => {
    timer = null;
    const next = current + 1;
    selectStage(next);
    if (next === recording.stages.length - 1) setPlayback("finished");
    else scheduleNext();
  }, STEP_DELAY_MS);
}

playButton.addEventListener("click", () => {
  if (!recording) return;
  if (playback === "playing") {
    cancelTimer();
    setPlayback("paused");
    return;
  }
  if (playback !== "paused") selectStage(0);
  setPlayback("playing");
  scheduleNext();
});

stepList.addEventListener("keydown", (event) => {
  const button = event.target.closest("button[data-step]");
  if (!button) return;
  const start = Number(button.dataset.step);
  const last = buttons.length - 1;
  const destinations = {
    ArrowDown: Math.min(last, start + 1),
    ArrowRight: Math.min(last, start + 1),
    ArrowUp: Math.max(0, start - 1),
    ArrowLeft: Math.max(0, start - 1),
    Home: 0,
    End: last,
  };
  const next = destinations[event.key];
  if (!Number.isInteger(next)) return;
  event.preventDefault();
  selectManually(next);
  buttons[next].focus();
});

function buildTimeline(stages) {
  buttons = stages.map((stage, index) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const number = document.createElement("span");
    const label = document.createElement("span");
    button.type = "button";
    button.className = "step-button";
    button.dataset.step = index;
    number.className = "step-number";
    number.setAttribute("aria-hidden", "true");
    number.textContent = index + 1;
    label.textContent = stage.label;
    button.append(number, label);
    button.addEventListener("click", () => selectManually(index));
    item.append(button);
    stepList.append(item);
    return button;
  });
}

async function loadRecording() {
  try {
    const response = await fetch("./data/s1.json");
    if (!response.ok) throw new Error("Recording unavailable");
    const data = await response.json();
    if (data.stages.length !== 5) throw new Error("Incomplete recording");
    recording = data;
    buildTimeline(data.stages);
    write("run-date", data.runDate);
    write("recovery-duration", (data.outcome.recoveryMs / 1000).toFixed(3));
    write("measure-range", data.outcome.startTime + " ~ " + data.outcome.endTime + " KST");
    write("approved-starts", data.outcome.approvedStarts);
    write("duplicate-starts", data.outcome.duplicateStarts);
    write("fallback-result", "보조 타이머의 DB 시작 " + data.outcome.fallbackStarts + "건");
    selectStage(0);
    playButton.disabled = false;
  } catch {
    recording = null;
    const message = "실측 기록을 열지 못했습니다. README의 로컬 서버 명령으로 다시 열어 주세요.";
    write("load-error", message);
    get("load-error").hidden = false;
    write("detail-heading", "실측 기록을 열 수 없음");
  }
}

loadRecording();

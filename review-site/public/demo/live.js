const labels = {
  idle: "진행 중인 시험 없음",
  preparing: "격리된 시험 환경 준비 중",
  ready: "시험 공지 정상 조회",
  stopping: "시험 노드 중단 요청",
  outage: "시험 공지 조회 실패",
  recovering: "대기 노드에서 첫 정상 응답",
  recovered: "연속 정상 응답으로 조회 회복 확인",
  rejoining: "기존 노드 재합류 확인 중",
  complete: "최근 시험 결과 · 완료",
  failed: "시험 종료 · 일부 확인 실패",
  aborted: "시험 준비 실패 · 장애 미실행",
  stale: "최근 관측 갱신 중단",
};

const get = (id) => document.getElementById(id);
const start = get("start-s1");
const startStatus = get("start-status");
const availability = {
  checking: "시험 준비 상태를 확인하고 있습니다.",
  ready: "시험 준비 완료. 시험 중에는 축제 공지 화면에서 실제 조회 실패와 회복을 볼 수 있습니다.",
  busy: "다른 요청으로 시험이 진행 중입니다.",
  used: "준비한 공개 시험을 모두 사용했습니다. 담당자가 다음 회차를 열면 버튼이 다시 활성화됩니다.",
  offline: "시험 실행기가 대기 중일 때 시작할 수 있습니다.",
  cooldown: "시험 준비를 잠시 쉬고 있습니다. 잠시 후 다시 시작할 수 있습니다.",
};
const hosted = location.origin === "https://dku-festival-review-2026.vercel.app";
const trial = get("trial-open");
const error = get("error");
const kst = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", fractionalSecondDigits: 3,
});
let operator;
let ticket;
let waiting;
let timer;
let requestInFlight = false;
let starting = false;
let observedBusy = false;
let publicStatus = "checking";
let publicRemaining = 0;
let availabilityCheckedAt = 0;
let lastHistory = "";
let lastTrialView = "";

async function json(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  if (!response.ok) {
    const failure = new Error(String(response.status));
    if (path === "/api/s1-control") failure.reason = (await response.json().catch(() => null))?.error;
    throw failure;
  }
  return response.json();
}

function updateControls() {
  const publicMode = hosted && !ticket;
  const busy = starting || Boolean(waiting) || observedBusy || (publicMode && publicStatus === "busy");
  start.hidden = !operator && !hosted;
  start.disabled = busy || (publicMode && publicStatus !== "ready");
  const label = busy ? "시험 진행 중" : "시험 시작하기";
  if (start.textContent !== label) start.textContent = label;
  startStatus.hidden = !publicMode;
  let message = busy ? "시험 진행 중입니다. 새 관측이 들어오면 아래 기록에 반영됩니다." : availability[publicStatus];
  if (publicMode && !busy && publicStatus === "ready") message += " 남은 시험 " + publicRemaining + "회.";
  if (startStatus.textContent !== message) startStatus.textContent = message;
}

async function refreshAvailability() {
  availabilityCheckedAt = Date.now();
  try {
    const result = await json("/api/s1-control", { signal: AbortSignal.timeout(6500) });
    publicStatus = Object.hasOwn(availability, result.status) ? result.status : "offline";
    publicRemaining = Number.isSafeInteger(result.remaining) && result.remaining >= 0 ? result.remaining : 0;
  } catch {
    publicStatus = "offline";
  }
  updateControls();
}

function show(state) {
  if (waiting && state.run_id === waiting.id) waiting = undefined;
  const queued = Boolean(waiting);
  const entries = queued ? [] : state.events;
  const response = entries.findLast((item) => Number.isInteger(item.http));
  const recovery = entries.findLast((item) => item.phase === "recovered");
  const running = state.running === true;
  observedBusy = running || state.busy === true;
  const stage = get("stage");
  stage.textContent = queued ? "실험 시작 요청 접수" : (labels[state.phase] ?? "관측 상태 확인 중");
  stage.dataset.phase = queued ? "preparing" : state.phase;
  get("http").textContent = response ? "HTTP " + response.http : "—";
  get("backend").textContent = response?.backend ? "시험 API " + response.backend.toUpperCase() : "—";
  get("elapsed").textContent = Number.isFinite(recovery?.elapsed_s) ? recovery.elapsed_s.toFixed(3) + "초" : "—";
  if (state.phase === "aborted" && !queued) {
    const explanation = entries.at(-1)?.reason === "read-route"
      ? "시험 공지의 외부 조회 연결을 준비하지 못했습니다."
      : "시험 환경의 사전 검사를 통과하지 못했습니다.";
    get("observed").textContent = explanation + " 이번 시도는 실행 횟수에 포함하지 않습니다.";
  } else {
    get("observed").textContent = response
      ? "Solid Cloud 시험 주소의 마지막 조회 관측 · " + kst.format(new Date(response.at)) + " KST"
      : "시험 주소에서 조회 응답이 오면 여기에 표시됩니다.";
  }
  get("history-note").textContent = state.phase === "idle"
    ? "시험을 시작하면 관측 시각과 실제 응답이 표시됩니다."
    : (running || queued ? "이번 시험의 관측 시각 · KST" : "최근 시험의 관측 시각 · KST");
  updateControls();
  const hostedPreview = get("hosted-preview");
  const hostedResult = get("hosted-result");
  hostedPreview.hidden = Boolean(operator) || !response;
  if (response && !operator) {
    hostedResult.dataset.phase = response.phase;
    hostedResult.textContent = response.http === 200 ? "공지 상세 조회 성공" : "공지를 불러오지 못했습니다";
    get("hosted-explanation").textContent = "Solid Cloud 시험 주소에서 관측한 상세 조회 응답 · HTTP " + response.http;
  }
  const preview = get("trial-preview");
  if (operator && running && Number.isSafeInteger(state.notice_id)) {
    trial.href = "/festival?notice=" + state.notice_id;
    trial.hidden = false;
    preview.hidden = false;
    const view = state.run_id + ":" + response?.phase;
    if (view !== lastTrialView) {
      get("trial-frame").src = trial.href;
      lastTrialView = view;
    }
  } else {
    trial.hidden = true;
    preview.hidden = true;
    if (lastTrialView) {
      get("trial-frame").removeAttribute("src");
      lastTrialView = "";
    }
  }
  if (hosted && running) {
    const ready = entries.findLast((item) => item.phase === "ready");
    if (Number.isSafeInteger(ready?.notice_id)) {
      trial.href = "/festival?observe=1&notice=" + ready.notice_id + "#board";
      trial.hidden = false;
    }
  }
  const history = JSON.stringify(entries);
  if (history !== lastHistory) {
    const rows = entries.map((item) => {
      const row = document.createElement("li");
      const stamp = document.createElement("time");
      row.textContent = labels[item.phase] + (item.http ? " · HTTP " + item.http : "");
      stamp.dateTime = item.at;
      stamp.textContent = kst.format(new Date(item.at));
      row.append(stamp);
      return row;
    });
    get("events").replaceChildren(...rows);
    lastHistory = history;
  }
}

function setError(message) {
  error.textContent = message;
  error.hidden = !message;
}

function setConnectionError(message) {
  const notice = get("connection-error");
  notice.textContent = message;
  notice.hidden = !message;
}

async function refresh() {
  clearTimeout(timer);
  if (document.hidden || requestInFlight) return;
  requestInFlight = true;
  let delay = operator ? 1000 : 6500;
  try {
    const state = await json("/api/s1-live", { signal: AbortSignal.timeout(6500) });
    const wasBusy = observedBusy;
    show(state);
    if (hosted && !ticket && !waiting && !observedBusy
        && (wasBusy || Date.now() - availabilityCheckedAt > 30_000)) {
      await refreshAvailability();
    }
    if (!operator && (state.running || waiting)) delay = 2500;
    if (waiting && Date.now() > waiting.until) {
      waiting = undefined;
      setError("Solid Cloud 시험기가 시작 요청을 확인하지 못했습니다.");
      updateControls();
    }
    setConnectionError(state.relay_error ? "로컬 관측은 계속됩니다. 공개 화면의 기록 갱신이 지연되고 있습니다." : "");
  } catch {
    setConnectionError("관측 기록 연결이 끊겼습니다. 잠시 뒤 다시 확인합니다.");
  } finally {
    requestInFlight = false;
    if (!document.hidden) timer = setTimeout(refresh, delay);
  }
}

start.addEventListener("click", async () => {
  if (start.disabled || (!operator && !hosted)) return;
  const direct = hosted && !ticket;
  setError("");
  starting = true;
  start.disabled = true;
  try {
    if (operator) {
      show(await json("/api/start", {
        method: "POST",
        headers: { "X-S1-Nonce": operator.nonce },
      }));
    } else {
      const accepted = await json("/api/s1-control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(direct ? { op: "public-start" } : { op: "start", ticket }),
      });
      waiting = { id: accepted.id, until: Date.now() + 55_000 };
      if (direct) publicStatus = "used";
      else {
        ticket = undefined;
        history.replaceState(null, "", location.pathname);
      }
      get("stage").textContent = "실험 시작 요청 접수";
      get("stage").dataset.phase = "preparing";
    }
  } catch (failure) {
    const messages = {
      401: "실행 링크가 만료됐습니다. 새 링크로 열어 주세요.",
      409: "이미 사용한 실행 링크이거나 시험이 진행 중입니다.",
      503: "Solid Cloud 시험기가 대기 중일 때 시작할 수 있습니다.",
    };
    if (!operator && (failure.message === "401" || failure.reason === "used")) {
      ticket = undefined;
      history.replaceState(null, "", location.pathname);
    }
    if (hosted && !ticket) availabilityCheckedAt = 0;
    const message = direct ? availability[failure.reason] : messages[failure.message];
    setError(message ?? "시험을 시작하지 못했습니다.");
  } finally {
    starting = false;
    updateControls();
    void refresh();
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(timer);
  else {
    availabilityCheckedAt = 0;
    void refresh();
  }
});

async function init() {
  if (location.hostname === "127.0.0.1") {
    try {
      operator = await json("/api/operator");
      const url = new URL(operator.url);
      get("public-open").href = url.href;
      get("public-open").hidden = false;
      get("home-link").href = url.origin;
      get("archive-link").href = url.origin + "/demo/index.html";
      get("intro").textContent = "버튼을 누르면 격리된 Solid Cloud 시험을 진행합니다. 준비가 끝나면 같은 시험 공지를 직접 열 수 있습니다.";
      start.hidden = false;
    } catch {
      operator = undefined;
    }
  }
  if (hosted) {
    ticket = new URLSearchParams(location.hash.slice(1)).get("start");
    if (ticket) {
      get("intro").textContent = "버튼을 누르면 Solid Cloud의 격리된 시험이 실행되고, 공지 조회의 실패와 자동 회복이 여기에서 갱신됩니다.";
    }
  }
  updateControls();
  await refresh();
}

void init();

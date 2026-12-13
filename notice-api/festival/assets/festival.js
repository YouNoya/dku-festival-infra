const get = (id) => document.getElementById(id);
const board = get("board");
const listView = get("list-view");
const detailView = get("detail-view");
const feedback = get("feedback");
const publicationStatus = get("publication-status");
const formatTime = new Intl.DateTimeFormat("ko-KR", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "Asia/Seoul",
});
const pageSize = 20;
const urgentPrefix = /^\[긴급\]\s*/;
let activeRequest;
const observationMode = new URLSearchParams(location.search).get("observe") === "1";
const sourceLabel = document.querySelector(".review-return span");
let s1Active = false;
let s2Active = false;
let failureRun = null;
let refreshing = false;
const sourceLabels = {
  "solid-cloud-publication": "Solid Cloud 게시 공지 · 조회 전용",
  "solid-cloud-live": "Solid Cloud 공지 API · 직접 조회",
  "solid-cloud-db-standby": "Solid Cloud 대기 PostgreSQL · 읽기 전용",
  "solid-cloud-publication-fallback": "Solid Cloud 게시 공지 · 저장본",
  "solid-cloud-trial": "Solid Cloud 시험 API · 직접 조회",
  "trial-transport-error": "시험 API 연결 경로 오류",
};

function boardUrl(page = 1, id = null) {
  const search = new URLSearchParams();
  if (observationMode) search.set("observe", "1");
  if (id !== null) search.set("notice", id);
  if (page > 1) search.set("page", page);
  return "/festival" + (search.size ? "?" + search : "");
}

function setTime(node, value) {
  const date = new Date(value);
  node.dateTime = date.toISOString();
  node.textContent = formatTime.format(date);
}

function titleOf(notice) {
  return notice.title.replace(urgentPrefix, "") || notice.title;
}

function showFeedback(state, title, message = "") {
  listView.hidden = true;
  detailView.hidden = true;
  feedback.hidden = false;
  feedback.dataset.state = state;
  get("feedback-title").textContent = title;
  get("feedback-message").textContent = message;
  get("retry").hidden = state !== "error";
}

function category(title) {
  if (/교통|셔틀|버스|귀가|막차|승차/.test(title)) return "교통·셔틀";
  if (/공연|무대|입장|대기줄/.test(title)) return "공연·입장";
  return "현장 안내";
}

function noticeLink(notice, page) {
  const item = document.createElement("li");
  const link = document.createElement("a");
  link.className = "notice-link";
  link.href = boardUrl(page, notice.id);
  link.dataset.nav = "";
  const copy = document.createElement("div");
  if (urgentPrefix.test(notice.title)) {
    const tag = document.createElement("span");
    tag.className = "urgent-tag";
    tag.textContent = "긴급 공지";
    copy.append(tag);
  }
  const title = document.createElement("span");
  title.className = "notice-row-title";
  title.textContent = titleOf(notice);
  const time = document.createElement("time");
  setTime(time, notice.created_at);
  const action = document.createElement("span");
  action.className = "read-action";
  action.textContent = "상세 보기";
  action.setAttribute("aria-hidden", "true");
  const subject = document.createElement("span");
  subject.className = "subject";
  subject.textContent = category(notice.title);
  copy.append(subject, title, time);
  link.append(copy, action);
  item.append(link);
  return item;
}

const filterButtons = Array.from(document.querySelectorAll("[data-filter]"));
const searchInput = get("notice-search");
let activeFilter = "all";
let currentList;
// Preview only data that this tab just received from the primary API.
// Never use a preview to answer a request or to judge a failover.
const previewLifetimeMs = 15000;
function recentPreview(page, id) {
  if (observationMode || s1Active || s2Active || currentList?.liveAt == null || page !== currentList.page ||
      performance.now() - currentList.liveAt >= previewLifetimeMs) return null;
  return id === null ? currentList.result :
    currentList.result.items.find(item => String(item.id) === id);
}

function matchesFilter(notice) {
  const title = notice.title;
  const text = (title + " " + notice.body).toLocaleLowerCase("ko-KR");
  const query = searchInput.value.trim().toLocaleLowerCase("ko-KR");
  if (!text.includes(query)) return false;
  if (activeFilter === "urgent") return urgentPrefix.test(title);
  if (activeFilter === "all") return true;
  const subject = { stage: "공연·입장", transit: "교통·셔틀", desk: "현장 안내" };
  return category(title) === subject[activeFilter];
}

function displayMatches() {
  if (!currentList) return;
  const { result, page } = currentList;
  const matches = result.items.filter(matchesFilter);
  const urgent = page === 1 ? matches.find((notice) => urgentPrefix.test(notice.title)) : null;
  const featured = get("featured");
  featured.hidden = !urgent;
  if (urgent) {
    featured.href = boardUrl(page, urgent.id);
    get("featured-title").textContent = titleOf(urgent);
    get("featured-excerpt").textContent = urgent.body;
    setTime(get("featured-time"), urgent.created_at);
  }
  get("notice-list").replaceChildren(...matches.filter((notice) => notice !== urgent)
    .map((notice) => noticeLink(notice, page)));
  get("no-results").hidden = matches.length > 0;
  get("filter-status").textContent = "이 페이지 " + matches.length + "건 · 최신순";
  for (const button of filterButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.filter === activeFilter));
  }
}

for (const button of filterButtons) {
  button.addEventListener("click", () => {
    activeFilter = button.dataset.filter;
    displayMatches();
  });
}
searchInput.addEventListener("input", displayMatches);
get("clear-filter").addEventListener("click", () => {
  activeFilter = "all";
  searchInput.value = "";
  displayMatches();
  filterButtons[0].focus();
});

function showList(result, page, liveAt = null) {
  currentList = { result, page, liveAt };
  detailView.hidden = true;
  displayMatches();
  const previous = get("previous-page");
  const next = get("next-page");
  const hasNext = result.has_next && page < 1000000;
  previous.hidden = page === 1;
  next.hidden = !hasNext;
  previous.href = boardUrl(Math.max(1, page - 1));
  next.href = boardUrl(page + 1);
  get("page-indicator").textContent = page + " 페이지";
  get("pagination").hidden = page === 1 && !hasNext;
  listView.hidden = false;
  feedback.hidden = true;
  const meta = get("board-meta");
  meta.textContent = "공연과 교통 안내를 주제별로 찾아보세요.";
  meta.hidden = false;
}

function showDetail(notice) {
  listView.hidden = true;
  get("notice-title").textContent = titleOf(notice);
  const content = document.createDocumentFragment();
  for (const line of notice.body.split(/\r?\n/)) {
    const match = line.match(/^\[([^\]]{1,50})\]$/);
    const node = document.createElement(match ? "h4" : "p");
    node.textContent = match ? match[1] : line;
    if (line.startsWith("※")) node.className = "disclaimer";
    content.append(node);
  }
  get("notice-body").replaceChildren(content);
  get("return-list").href = get("back-link").href;
  document.title = titleOf(notice) + " | 단국대학교 축제 공지";
  get("detail-urgent").hidden = !urgentPrefix.test(notice.title);
  setTime(get("notice-time"), notice.created_at);
  detailView.hidden = false;
  feedback.hidden = true;
}

function moveFocus(target) {
  board.scrollIntoView({ block: "start" });
  get(target).focus({ preventScroll: true });
}

async function render({ focus = false, silent = false, preview = false } = {}) {
  activeRequest?.abort();
  const controller = new AbortController();
  activeRequest = controller;
  const search = new URLSearchParams(window.location.search);
  const id = search.get("notice");
  const candidate = Number(search.get("page") || 1);
  const page = Number.isInteger(candidate) && candidate >= 1 && candidate <= 1000000 ? candidate : 1;
  document.body.classList.toggle("reading-notice", id !== null);
  const boardTitle = get("board-title");
  boardTitle.textContent = id === null ? "최신 공지" : "공지 상세";
  if (!silent) {
    get("board-meta").hidden = true;
    get("copy-status").textContent = "";
    document.title = "단국대학교 축제 공지";
  }
  const back = get("back-link");
  back.hidden = id === null && page === 1;
  back.href = boardUrl(id === null ? 1 : page);
  const prior = preview && !silent ? recentPreview(page, id) : null;
  if (prior) {
    publicationStatus.hidden = true;
    if (id === null) showList(prior, page, currentList.liveAt);
    else showDetail(prior);
    const hint = document.createElement("small");
    hint.className = "notice-checking";
    hint.setAttribute("role", "status");
    hint.textContent = "최신 확인 중";
    boardTitle.append(hint);
    if (focus) moveFocus(id === null ? "board-title" : "notice-title");
  } else if (!silent) {
    publicationStatus.hidden = true;
    showFeedback("loading", "공지를 불러오는 중");
  }
  if (id !== null && !/^[1-9][0-9]{0,18}$/.test(id)) {
    activeRequest = null;
    showFeedback("missing", "공지 상세를 찾을 수 없습니다", "목록으로 돌아가 다른 공지를 선택해 주세요.");
    if (focus) moveFocus("board-title");
    return;
  }

  const route = id === null ? "/notices?page=" + page + "&page_size=" + pageSize : "/notices/" + id;
  let focusTarget = "board-title";
  try {
    const started = performance.now();
    const response = await fetch(route, { cache: "no-store", signal: controller.signal, headers: { Accept: "application/json" } });
    if (controller.signal.aborted) return;
    const source = response.headers.get("X-Notice-Source");
    const trialId = response.headers.get("X-Notice-S1");
    s1Active = Boolean(trialId);
    const growthId = response.headers.get("X-Notice-S2");
    s2Active = Boolean(growthId);
    const trial = s1Active && source === "solid-cloud-trial";
    const live = source === "solid-cloud-live" && !s2Active;
    if (!response.ok || !live) currentList = null;
    const label = sourceLabels[source];
    if (sourceLabel && label && sourceLabel.textContent !== label) sourceLabel.textContent = label;
    const fallback = source === "solid-cloud-publication-fallback";
    const standby = source === "solid-cloud-db-standby";
    publicationStatus.hidden = !fallback && !standby && !s1Active && !s2Active;
    if (s2Active) {
      const pool = response.headers.get("X-Notice-Pool");
      const target = response.headers.get("X-Notice-Target");
      const vm = response.headers.get("X-Notice-VM-Ms");
      const mode = pool === "4" ? "자동 전환 완료 · 연결 최대 4개 재사용"
        : pool === "0" ? "요청마다 DB 연결" : "시험 연결 확인 중";
      publicationStatus.textContent = [
        "S2 부하 시험 " + growthId.slice(0, 8),
        target ? "시험 목표 초당 " + target + "회" : "전환 준비",
        mode, "HTTP " + response.status,
        vm ? "VM 내부 조회 " + vm + " ms" : "",
      ].filter(Boolean).join(" · ");
    }
    if (s1Active) {
      if (trial && response.status === 503) failureRun = trialId;
      const recovered = response.status === 200 && failureRun === trialId;
      publicationStatus.textContent = "S1 격리 시험 · " + trialId.slice(0, 8) + " · HTTP " + response.status +
        (recovered ? " · 공지 조회 회복" : trial ? " · 자동으로 다시 확인합니다." : " · 시험 API 연결 오류");
    } else {
      failureRun = null;
    }
    if (standby) publicationStatus.textContent = "대기 데이터베이스에서 공지를 조회하고 있습니다. 방금 등록한 공지는 복제 지연으로 보이지 않을 수 있습니다.";
    if (fallback) {
      const publishedAt = Date.parse(response.headers.get("X-Notice-Published-At"));
      const copy = "실시간 연결이 끊겨 마지막으로 저장된 공개 공지를 표시합니다. 최신 변경은 반영되지 않았을 수 있습니다.";
      const message = Number.isFinite(publishedAt) ? copy + " 저장 시각 " + formatTime.format(publishedAt) + " (KST)" : copy;
      if (publicationStatus.textContent !== message) publicationStatus.textContent = message;
    }
    if (s2Active && response.headers.get("X-Notice-S2-Route") === "fallback") {
      const via = !response.ok ? "대체 경로 조회 실패" : standby || fallback
        ? publicationStatus.textContent : "기본 서비스에서 공지를 조회했습니다.";
      publicationStatus.textContent = "S2 " + growthId.slice(0, 8) + " · 시험 중계 재연결 중 · " +
        via + " · HTTP " + response.status + " · 부하 측정에서 제외";
    } else if (s2Active && !response.ok) {
      publicationStatus.textContent += " · 시험 API 응답 오류";
    }
    if (id !== null && [404, 422].includes(response.status)) {
      showFeedback("missing", "공지 상세를 찾을 수 없습니다", "목록으로 돌아가 다른 공지를 선택해 주세요.");
    } else {
      if (!response.ok) {
        const message = (fallback || standby) && id !== null
          ? "보조 조회 경로에서 이 공지를 확인할 수 없습니다. 잠시 후 다시 시도해 주세요."
          : "잠시 후 다시 시도해 주세요.";
        get("board-meta").hidden = true;
        if (trial && response.status === 503) {
          showFeedback("error", "축제 공지 조회 일시 중단 · HTTP 503",
            "S1 시험 중 공지 조회에 실패했습니다. 복구 후 이 화면에서 자동으로 다시 불러옵니다.");
        } else {
          showFeedback("error", "공지를 불러오지 못했습니다", message);
        }
        if (focus) moveFocus(focusTarget);
        return;
      }
      const payload = await response.json();
      if (controller.signal.aborted) return;
      if (s2Active) publicationStatus.textContent += " · 브라우저 수신 " + Math.round(performance.now() - started) + " ms";
      const unchanged = prior && live && (id === null
        ? JSON.stringify(prior) === JSON.stringify(payload)
        : prior.id === payload.id && prior.created_at === payload.created_at &&
          prior.title === payload.title && prior.body === payload.body);
      if (id !== null) {
        if (!unchanged) {
          currentList = null;
          showDetail(payload);
        }
        focusTarget = "notice-title";
      } else if (!payload.items.length) {
        currentList = null;
        const message = page === 1 ? "공지가 등록되면 여기에 표시됩니다." : "목록으로 돌아가 최근 공지를 확인해 주세요.";
        showFeedback("empty", "아직 이 페이지에 공지가 없습니다", message);
      } else {
        const liveAt = live ? performance.now() : null;
        if (unchanged) currentList.liveAt = liveAt;
        else showList(payload, page, liveAt);
      }
    }
  } catch {
    if (controller.signal.aborted) return;
    currentList = null;
    publicationStatus.hidden = true;
    showFeedback("error", "공지를 불러오지 못했습니다", "잠시 후 다시 시도해 주세요.");
  } finally {
    if (controller === activeRequest) activeRequest = null;
    if (!controller.signal.aborted) boardTitle.querySelector(".notice-checking")?.remove();
  }
  if (focus && !prior && !controller.signal.aborted) moveFocus(focusTarget);
}

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-nav]");
  if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  event.preventDefault();
  window.history.pushState(null, "", link.href);
  render({ focus: true, preview: true });
});
window.addEventListener("popstate", () => render({ focus: true, preview: true }));
get("retry").addEventListener("click", () => render({ focus: true }));

// A control signal can prompt a read, never decide whether a notice failed.
async function refreshVisible() {
  if (document.hidden || refreshing || activeRequest) return;
  refreshing = true;
  try {
    if (!observationMode && !s1Active && !s2Active) {
      const status = await fetch("/api/s1-control?scenario=visitor", {
        cache: "no-store", signal: AbortSignal.timeout(4500),
      });
      if (!status.ok) return;
      const route = await status.json();
      if (!route.s1 && !route.s2) return;
    }
    if (!activeRequest && !document.hidden) await render({ silent: true });
  } catch {
    // Failure of the status endpoint alone does not imply a notice failure.
  } finally {
    refreshing = false;
  }
}

function watchNotice() {
  setTimeout(async () => {
    await refreshVisible();
    watchNotice();
  }, s1Active || s2Active || observationMode ? 2400 : 6500);
}

void render().then(() => {
  if (observationMode || sourceLabel) {
    document.addEventListener("visibilitychange", refreshVisible);
    window.addEventListener("pageshow", (event) => { if (event.persisted) refreshVisible(); });
    watchNotice();
  }
});
get("copy-link").addEventListener("click", async () => {
  const url = new URL(location.href);
  url.searchParams.delete("observe");
  url.hash = "";
  try {
    await navigator.clipboard.writeText(url.href);
    get("copy-status").textContent = "링크를 복사했습니다.";
  } catch {
    get("copy-status").textContent = url.href;
  }
});

const get = (id) => document.getElementById(id);
const board = get("board");
const listView = get("list-view");
const detailView = get("detail-view");
const feedback = get("feedback");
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
const sourceLabels = {
  "solid-cloud-publication": "Solid Cloud 게시 공지 · 조회 전용",
  "solid-cloud-live": "Solid Cloud 공지 API · 직접 조회",
  "live-transport-error": "Solid Cloud 공지 API 연결 오류",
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
  copy.append(title, time);
  link.append(copy, action);
  item.append(link);
  return item;
}

function showList(result, page) {
  const urgent = page === 1 ? result.items.find((notice) => urgentPrefix.test(notice.title)) : null;
  const featured = get("featured");
  featured.hidden = !urgent;
  if (urgent) {
    featured.href = boardUrl(page, urgent.id);
    get("featured-title").textContent = titleOf(urgent);
    get("featured-excerpt").textContent = urgent.body;
    setTime(get("featured-time"), urgent.created_at);
  }
  const otherNotices = result.items.filter((notice) => notice !== urgent);
  get("notice-list").replaceChildren(...otherNotices.map((notice) => noticeLink(notice, page)));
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
  meta.textContent = "등록 시각이 새로운 공지부터 표시합니다.";
  meta.hidden = false;
}

function showDetail(notice) {
  get("notice-title").textContent = titleOf(notice);
  get("notice-body").textContent = notice.body;
  get("detail-urgent").hidden = !urgentPrefix.test(notice.title);
  setTime(get("notice-time"), notice.created_at);
  detailView.hidden = false;
  feedback.hidden = true;
}

function moveFocus(target) {
  board.scrollIntoView({ block: "start" });
  get(target).focus({ preventScroll: true });
}

async function render({ focus = false, silent = false } = {}) {
  activeRequest?.abort();
  const controller = new AbortController();
  activeRequest = controller;
  const search = new URLSearchParams(window.location.search);
  const id = search.get("notice");
  const candidate = Number(search.get("page") || 1);
  const page = Number.isInteger(candidate) && candidate >= 1 && candidate <= 1000000 ? candidate : 1;
  const boardTitle = get("board-title");
  boardTitle.textContent = id === null ? "최신 공지" : "공지 상세";
  if (!silent) get("board-meta").hidden = true;
  const back = get("back-link");
  back.hidden = id === null && page === 1;
  back.href = boardUrl(id === null ? 1 : page);
  if (!silent) showFeedback("loading", "공지를 불러오는 중");
  if (id !== null && !/^[1-9][0-9]{0,18}$/.test(id)) {
    showFeedback("missing", "공지 상세를 찾을 수 없습니다", "목록으로 돌아가 다른 공지를 선택해 주세요.");
    if (focus) moveFocus("board-title");
    return;
  }

  const route = id === null ? "/notices?page=" + page + "&page_size=" + pageSize : "/notices/" + id;
  let focusTarget = "board-title";
  try {
    const response = await fetch(route, { signal: controller.signal, headers: { Accept: "application/json" } });
    if (controller.signal.aborted) return;
    const source = sourceLabels[response.headers.get("X-Notice-Source")];
    if (sourceLabel && source && sourceLabel.textContent !== source) sourceLabel.textContent = source;
    if (id !== null && [404, 422].includes(response.status)) {
      showFeedback("missing", "공지 상세를 찾을 수 없습니다", "목록으로 돌아가 다른 공지를 선택해 주세요.");
    } else {
      if (!response.ok) throw new Error("Notice API unavailable");
      const payload = await response.json();
      if (controller.signal.aborted) return;
      if (id !== null) {
        showDetail(payload);
        focusTarget = "notice-title";
      } else if (!payload.items.length) {
        const message = page === 1 ? "공지가 등록되면 여기에 표시됩니다." : "목록으로 돌아가 최근 공지를 확인해 주세요.";
        showFeedback("empty", "아직 이 페이지에 공지가 없습니다", message);
      } else {
        showList(payload, page);
      }
    }
  } catch {
    if (controller.signal.aborted) return;
    showFeedback("error", "공지를 불러오지 못했습니다", "잠시 후 다시 시도해 주세요.");
  }
  if (focus && !controller.signal.aborted) moveFocus(focusTarget);
}

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-nav]");
  if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  event.preventDefault();
  window.history.pushState(null, "", link.href);
  render({ focus: true });
});
window.addEventListener("popstate", () => render({ focus: true }));
get("retry").addEventListener("click", () => render({ focus: true }));

function watchNotice() {
  setTimeout(async () => {
    if (!document.hidden) await render({ silent: true });
    watchNotice();
  }, 2700);
}

void render().then(() => {
  if (observationMode) watchNotice();
});

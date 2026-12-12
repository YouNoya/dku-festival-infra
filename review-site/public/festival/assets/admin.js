const form = document.querySelector("#notice-form");
const loginForm = document.querySelector("#login-form");
const logout = document.querySelector("#logout");
const heading = document.querySelector("h1");
const feedback = document.querySelector("#feedback");
const published = document.querySelector("#published");
const submit = form.querySelector("button");
const loginButton = loginForm.querySelector("button");
let lastDraft;

function showSession(signedIn) {
  loginForm.hidden = signedIn;
  form.hidden = !signedIn;
  logout.hidden = !signedIn;
  heading.textContent = signedIn ? "공지 작성" : "관리자 로그인";
  if (!signedIn) published.hidden = true;
}

if (location.hash) history.replaceState(null, "", location.pathname + location.search);
window.addEventListener("pageshow", async () => {
  try {
    const response = await fetch("/api/festival-session", { cache: "no-store" });
    showSession(response.ok && (await response.json()).signedIn === true);
  } catch {
    showSession(false);
  }
});

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (loginButton.disabled) return;
  loginButton.disabled = true;
  feedback.textContent = "";
  try {
    const response = await fetch("/api/festival-session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: loginForm.elements.password.value.trim() }),
    });
    loginForm.reset();
    if (response.ok && (await response.json()).signedIn === true) {
      showSession(true);
      form.elements.title.focus();
    } else {
      feedback.textContent = response.status === 401
        ? "관리자 비밀번호를 확인해 주세요."
        : "로그인에 실패했습니다. 잠시 후 다시 시도해 주세요.";
      loginForm.elements.password.focus();
    }
  } catch {
    feedback.textContent = "로그인 서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.";
  } finally {
    loginButton.disabled = false;
  }
});

logout.addEventListener("click", async () => {
  logout.disabled = true;
  try {
    const response = await fetch("/api/festival-session", { method: "DELETE" });
    if (!response.ok) throw new Error("Logout failed");
    form.reset();
    lastDraft = undefined;
    showSession(false);
    feedback.textContent = "로그아웃했습니다.";
  } catch {
    feedback.textContent = "로그아웃에 실패했습니다. 잠시 후 다시 시도해 주세요.";
  } finally {
    logout.disabled = false;
  }
});

const messages = {
  access: "관리자 세션이 만료됐습니다. 다시 로그인해 주세요.",
  input: "제목과 본문을 확인해 주세요.",
  trial_running: "실시간 장애 전환을 시연 중입니다. 종료된 뒤 다시 등록해 주세요.",
  unavailable: "공지 등록 서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.",
  check_list: "등록 결과를 확인할 수 없습니다. 공지 목록에서 먼저 확인해 주세요.",
};

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled || form.hidden) return;
  const draft = {
    title: form.elements.title.value.trim(),
    body: form.elements.body.value.trim(),
    urgent: form.elements.urgent.checked,
  };
  if (!draft.title || !draft.body) {
    feedback.textContent = messages.input;
    return;
  }
  const content = JSON.stringify(draft);
  if (content !== lastDraft?.content) lastDraft = { content, id: crypto.randomUUID() };
  submit.disabled = true;
  published.hidden = true;
  feedback.textContent = "등록 중입니다…";
  try {
    const response = await fetch("/api/festival-admin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...draft, submission_id: lastDraft.id }),
    });
    const result = await response.json();
    if (response.status === 201 && Number.isSafeInteger(result.id)) {
      published.href = "/festival?notice=" + result.id;
      published.hidden = false;
      feedback.textContent = "공지가 등록되었습니다.";
      form.reset();
      lastDraft = undefined;
    } else {
      feedback.textContent = Object.hasOwn(messages, result.error) ? messages[result.error] : messages.check_list;
      if (response.status === 401) showSession(false);
    }
  } catch {
    feedback.textContent = messages.check_list;
  } finally {
    submit.disabled = false;
  }
});
function previewDraft() {
  const { title, body, urgent } = form.elements;
  document.getElementById("title-count").textContent = title.value.length + " / " + title.maxLength;
  document.getElementById("body-count").textContent = body.value.length + " / " + body.maxLength;
  const name = document.getElementById("preview-title");
  name.textContent = (urgent.checked ? "[긴급] " : "") + (title.value.trim() || "제목을 입력하세요.");
  name.classList.toggle("urgent", urgent.checked);
  const lines = (body.value.trim() || "본문을 입력하세요.").split(/\r?\n/);
  document.getElementById("preview-body").replaceChildren(...lines.map(line => {
    const match = line.match(/^\[([^\]]{1,50})\]$/);
    const row = document.createElement(match ? "h3" : "div");
    row.textContent = match ? match[1] : line;
    return row;
  }));
}
form.addEventListener("input", previewDraft);
form.addEventListener("reset", () => queueMicrotask(previewDraft));
previewDraft();

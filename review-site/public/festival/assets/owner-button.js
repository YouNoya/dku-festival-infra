const action = document.querySelector("#owner-notice-action");

window.addEventListener("pagehide", () => { action.hidden = true; });
window.addEventListener("pageshow", async () => {
  try {
    const response = await fetch("/api/festival-session", { cache: "no-store" });
    if (response.ok && (await response.json()).signedIn === true) action.hidden = false;
  } catch {
    // The public notice board remains available without the session check.
  }
});

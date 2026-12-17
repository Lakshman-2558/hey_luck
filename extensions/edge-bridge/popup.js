function refreshPopup() {
  chrome.runtime.sendMessage({ type: "get_popup_state" }, (state) => {
    if (!state) return;
    document.getElementById("backendUrl").value = state.backendUrl || "http://127.0.0.1:8000";
    document.getElementById("statusText").textContent = state.controlPaused
      ? "paused (user control)"
      : state.connectionState || "disconnected";
    const authNote = document.getElementById("authModeNote");
    if (authNote) {
      if (state.manualToken) {
        authNote.textContent = "Auth: Custom API token stored locally.";
      } else if (state.hasToken) {
        authNote.textContent = "Auth: Automatic localhost session active (auto-renews).";
      } else {
        authNote.textContent = "Auth: Will auto-authenticate with local backend on connect.";
      }
    }

    const pauseBtn = document.getElementById("pauseBtn");
    pauseBtn.textContent = state.controlPaused ? "Resume Bridge" : "Stop Control";
    pauseBtn.onclick = () => {
      chrome.runtime.sendMessage({ type: "toggle_pause", paused: !state.controlPaused }, refreshPopup);
    };

    const authSet = new Set((state.authorizedTabIds || []).map(String));
    const container = document.getElementById("tabsList");
    container.innerHTML = "";
    for (const tab of state.tabs || []) {
      const div = document.createElement("div");
      div.className = "tab-item";
      const isAuth = authSet.has(String(tab.tab_id));
      div.innerHTML = `
        <div class="tab-title"></div>
        <div class="tab-url"></div>
        <div class="row" style="margin-top:4px;">
          <span style="color:${isAuth ? "#34d399" : "#94a3b8"};font-size:10px;">
            ${isAuth ? "Authorized for Hey Luck" : "Not authorized"}
          </span>
          <button class="primary" type="button">${isAuth ? "Authorized" : "Authorize Tab"}</button>
        </div>
      `;
      div.querySelector(".tab-title").textContent = tab.title || "(Untitled Tab)";
      div.querySelector(".tab-url").textContent = tab.url || "";
      div.querySelector("button").onclick = () => {
        chrome.runtime.sendMessage({ type: "authorize_tab", tabId: tab.tab_id }, refreshPopup);
      };
      container.appendChild(div);
    }
  });
}

document.getElementById("saveBtn").onclick = () => {
  const backendUrl = document.getElementById("backendUrl").value.trim();
  const authToken = document.getElementById("authToken").value.trim();
  const msg = { type: "save_config", backendUrl };
  if (authToken) {
    msg.authToken = authToken;
  }
  chrome.runtime.sendMessage(msg, refreshPopup);
};

const autoAuthBtn = document.getElementById("autoAuthBtn");
if (autoAuthBtn) {
  autoAuthBtn.onclick = () => {
    const backendUrl = document.getElementById("backendUrl").value.trim();
    document.getElementById("authToken").value = "";
    chrome.runtime.sendMessage({ type: "save_config", backendUrl, clearManualToken: true }, refreshPopup);
  };
}

refreshPopup();

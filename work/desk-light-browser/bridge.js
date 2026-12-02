const app = navigator.userAgent.includes("Edg/") ? "msedge.exe" : "chrome.exe";
const endpoint = "http://127.0.0.1:39864/v1";
const sites = chrome.runtime.getManifest().host_permissions.filter(site => site !== "http://127.0.0.1/*");
let current;
let updates = Promise.resolve();

async function appStatus(watchSignal) {
  try {
    const timeout = AbortSignal.timeout(watchSignal ? 18000 : 750);
    const response = await fetch(endpoint + (watchSignal ? "/status?wait=1" : "/status"), {
      method: "POST",
      cache: "no-store",
      signal: watchSignal ? AbortSignal.any([watchSignal, timeout]) : timeout,
    });
    return response.ok;
  } catch {
    return false;
  }
}

async function stopWatching() {
  if (!current) return;
  const old = current;
  current = undefined;
  old.controller.abort();
  await chrome.tabs.sendMessage(old.tabId, { type: "stopPlayback" }).catch(() => {});
}

async function watchStatus(session) {
  const signal = session.controller.signal;
  while (!signal.aborted && await appStatus(signal)) {
    if (!(await chrome.windows.getLastFocused()).focused) break;
  }
  if (!signal.aborted) {
    enqueue(async () => {
      if (current === session) await stopWatching();
    });
  }
}

function enqueue(update) {
  updates = updates.then(update).catch(() => {});
}

function checkActiveTab(navigatedTab) {
  enqueue(async () => {
    const window = await chrome.windows.getLastFocused();
    const [tab] = window.focused ? await chrome.tabs.query({ active: true, windowId: window.id, url: sites }) : [];
    if (current?.tabId === tab?.id && current && current.tabId !== navigatedTab) return;
    await stopWatching();
    if (!tab || tab.status !== "complete" || !await appStatus()) return;

    const session = { tabId: tab.id, controller: new AbortController(), reports: Promise.resolve() };
    current = session;
    try {
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["playback.js"] });
      watchStatus(session);
    } catch {
      await stopWatching();
    }
  });
}

chrome.runtime.onInstalled.addListener(() => checkActiveTab());
chrome.runtime.onStartup.addListener(() => checkActiveTab());
chrome.windows.onFocusChanged.addListener(() => checkActiveTab());
chrome.tabs.onActivated.addListener(() => checkActiveTab());
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (tab.active && (change.status === "complete" && tab.url || id === current?.tabId && change.status === "loading")) {
    checkActiveTab(id);
  } else if (tab.active && tab.url && change.audible === true) {
    checkActiveTab();
  }
});

chrome.runtime.onMessage.addListener((data, sender, respond) => {
  const session = current;
  if (data?.type !== "playback" || sender.id !== chrome.runtime.id || !sender.tab?.active
      || sender.frameId !== 0 || !session || sender.tab.id !== session.tabId) {
    respond(false);
    return;
  }
  const body = JSON.stringify({
    browser: app,
    title: data.title,
    mediaTitle: data.mediaTitle,
    duration: data.duration,
    context: data.context,
  });
  session.reports = session.reports.then(async () => {
    if (session.controller.signal.aborted) {
      respond(false);
      return;
    }
    const response = await fetch(endpoint + "/playback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      signal: AbortSignal.timeout(750),
    });
    respond(response.ok);
  }).catch(() => respond(false));
  return true;
});

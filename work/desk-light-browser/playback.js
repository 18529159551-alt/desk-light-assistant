(() => {
  if (globalThis.deskLightPlayback) return;
  const listeners = new AbortController();
  const options = { signal: listeners.signal };
  let heartbeat;
  let reported = false;
  let contextKey;
  let context = "";
  globalThis.deskLightPlayback = true;

  function fullscreenVideo() {
    const fullscreen = document.fullscreenElement;
    if (!fullscreen || document.visibilityState !== "visible" || !document.hasFocus()) return null;
    const candidates = fullscreen.matches("video") ? [fullscreen] : fullscreen.querySelectorAll("video");
    for (const video of candidates) {
      if (video.paused || video.ended || !video.videoWidth || !Number.isFinite(video.duration)) continue;
      const { width, height, left, top } = video.getBoundingClientRect();
      const widthRatio = width / innerWidth;
      const heightRatio = height / innerHeight;
      const centered = Math.abs(left + width / 2 - innerWidth / 2) < innerWidth * 0.12 &&
        Math.abs(top + height / 2 - innerHeight / 2) < innerHeight * 0.12;
      if (centered && Math.max(widthRatio, heightRatio) >= 0.9 && Math.min(widthRatio, heightRatio) >= 0.35) {
        return video;
      }
    }
    return null;
  }

  function stop() {
    listeners.abort();
    clearTimeout(heartbeat);
    chrome.runtime.onMessage.removeListener(control);
    delete globalThis.deskLightPlayback;
  }

  function control(message) {
    if (message.type === "stopPlayback") stop();
  }

  function mediaContext(video) {
    const key = JSON.stringify([document.title, video.currentSrc, video.duration]);
    if (key === contextKey) return context;
    contextKey = key;
    const episode = document.querySelector(
      ".video-pod__list .active, .episode-list .active, #multi_page .on, [itemprop='episodeNumber']"
    );
    const episodes = document.querySelector(".video-pod__list, .video-pod__body, .episode-list, #multi_page");
    const meta = selector => document.querySelector(selector)?.content ?? "";
    const fields = [
      ["简介", meta('meta[name="description"]') || meta('meta[property="og:description"]'), 205],
      ["标签", meta('meta[name="keywords"]'), 150],
      ["类型", meta('meta[itemprop="genre"]') || meta('meta[property="og:type"]'), 40],
      ["当前分集", episode?.getAttribute("content") || episode?.textContent || "", 45],
      ["选集", episodes?.innerText || "", 120],
    ];
    context = fields
      .map(([label, value, limit]) => [label, value.replace(/\s+/g, " ").trim().slice(0, limit)])
      .filter(([, value]) => value)
      .map(([label, value]) => label + "：" + value)
      .join("\n");
    return context;
  }

  function report() {
    clearTimeout(heartbeat);
    const video = fullscreenVideo();
    if (!video && !reported) return;
    reported = Boolean(video);
    if (video) heartbeat = setTimeout(report, 1000);
    const metadata = navigator.mediaSession?.metadata;
    const mediaTitle = [metadata?.title, metadata?.album].filter(Boolean).join(" ");
    Promise.resolve().then(() => chrome.runtime.sendMessage({
      type: "playback",
      title: document.title.trim().slice(0, 200),
      mediaTitle: mediaTitle.slice(0, 300),
      duration: video?.duration ?? 0,
      context: video?.duration > 1200 ? mediaContext(video) : "",
    })).catch(stop);
  }

  chrome.runtime.onMessage.addListener(control);
  document.addEventListener("fullscreenchange", report, options);
  document.addEventListener("playing", report, { ...options, capture: true });
  document.addEventListener("pause", report, { ...options, capture: true });
  document.addEventListener("visibilitychange", report, options);
  window.addEventListener("blur", report, options);
  window.addEventListener("focus", report, options);
  report();
})();

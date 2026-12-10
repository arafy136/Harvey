const button = document.querySelector("#capture");
const status = document.querySelector("#status");
button.addEventListener("click", async () => {
  button.disabled = true;
  status.textContent = "Sharing with Harvey…";
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    if (!tab?.id || !tab.url || !/^https?:\/\//i.test(tab.url)) {
      throw new Error("Open a public business website first.");
    }
    const safeUrl = new URL(tab.url);
    const hostname = safeUrl.hostname.toLowerCase().replace(/\.$/, "");
    const excluded = ["upwork.com", "freelancer.com", "linkedin.com", "threads.net",
      "instagram.com", "facebook.com", "google.com", "googleusercontent.com",
      "gmail.com", "microsoft.com", "live.com", "office.com"];
    if (excluded.some(domain => hostname === domain || hostname.endsWith("." + domain))) {
      throw new Error("Account and platform pages are excluded from this first test.");
    }
    if (safeUrl.username || safeUrl.password || hostname === "localhost" ||
        hostname.endsWith(".local") || hostname.endsWith(".internal") ||
        !hostname.includes(".") || /^[\d.]+$/.test(hostname) || hostname.includes(":")) {
      throw new Error("Open a public business website first.");
    }
    safeUrl.search = "";
    safeUrl.hash = "";
    const result = await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: () => ({title: document.title, selection: String(window.getSelection() || "")}),
    });
    const page = result[0]?.result || {};
    const response = await chrome.runtime.sendNativeMessage("com.thenovatek.harvey",
      {url: safeUrl.href, title: String(page.title || "").slice(0, 500),
       selection: String(page.selection || "").slice(0, 4000)});
    if (!response?.ok) throw new Error(response?.error || "Harvey could not receive this page.");
    status.textContent = "Shared locally. In Harvey, open Lead engine and choose Use Chrome page.";
  } catch (error) {
    status.textContent = error.message || "Could not share this page.";
  } finally {
    button.disabled = false;
  }
});

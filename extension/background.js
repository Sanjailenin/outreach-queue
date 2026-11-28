// Outreach Queue Helper: background runner.
//
// Keeps track of today's queue, opens one LinkedIn profile at a time in a single tab,
// and records "sent" / "skipped" back to your Outreach Queue app.
// It never presses Send on LinkedIn: the person does that (see linkedin.js).

const local = chrome.storage.local;     // the sender's private queue link (kept across restarts)
const session = chrome.storage.session; // the current run (cleared when Chrome closes)

// ---------------------------------------------------------------- queue link

function parseLink(link) {
  const url = new URL(String(link || "").trim());
  const match = url.pathname.match(/^(.*)\/s\/([A-Za-z0-9_-]+)\/?$/);
  if (!match || !/^https?:$/.test(url.protocol)) {
    throw new Error("That doesn't look like a private queue link. It should end in /s/<code>.");
  }
  return { origin: url.origin, base: url.origin + match[1], token: match[2] };
}

async function getLink() {
  const { queueLink } = await local.get("queueLink");
  return queueLink ? parseLink(queueLink) : null;
}

async function apiFetch(path, options = {}) {
  const link = await getLink();
  if (!link) throw new Error("Set up your queue link first.");
  let resp;
  try {
    resp = await fetch(`${link.base}/s/${link.token}${path}`, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
  } catch (_) {
    throw new Error("Can't reach your Outreach Queue app. Is it running, and did you allow access?");
  }
  if (resp.status === 404) throw new Error("Your queue link no longer works. Ask your admin for the new one.");
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.error || `The app answered with an error (${resp.status}).`);
    err.status = resp.status;
    throw err;
  }
  return data;
}

const fetchQueue = () => apiFetch("/api/queue");
const recordAction = (id, payload) => apiFetch(`/m/${id}`, { method: "POST", body: JSON.stringify(payload) });

// ---------------------------------------------------------------- run state

async function getRun() {
  return (await session.get("run")).run || null;
}
async function setRun(run) {
  if (run) await session.set({ run });
  else await session.remove("run");
}

async function openLead(run) {
  const lead = run.drafts[run.index];
  await chrome.tabs.update(run.tabId, { url: lead.profile_url, active: true });
}

async function start() {
  const queue = await fetchQueue();
  if (!queue.drafts.length) {
    throw new Error(queue.remaining === 0
      ? `You've reached today's limit of ${queue.daily_cap}. More tomorrow.`
      : "Nothing waiting in your queue right now.");
  }
  const tab = await chrome.tabs.create({ url: queue.drafts[0].profile_url, active: true });
  const run = { tabId: tab.id, drafts: queue.drafts, index: 0, done: 0, message: "" };
  await setRun(run);
  return run;
}

async function advance(run, note) {
  run.index += 1;
  run.done += 1;
  if (run.index >= run.drafts.length) {
    await setRun(null);
    await local.set({ lastResult: `${note} All done for today: ${run.done} handled.` });
    return { finished: true };
  }
  await setRun(run);
  // A short pause so the person sees the confirmation before the next profile loads.
  setTimeout(() => openLead(run).catch(() => {}), 1500);
  return { finished: false };
}

async function stop(reason) {
  await setRun(null);
  if (reason) await local.set({ lastResult: reason });
}

// ---------------------------------------------------------------- messages

function slugOf(url) {
  const m = String(url).match(/linkedin\.com\/in\/([^/?#]+)/i);
  return m ? decodeURIComponent(m[1]).toLowerCase() : "";
}

async function handle(msg, sender) {
  switch (msg.type) {
    case "status": {
      const link = await getLink().catch(() => null);
      const run = await getRun();
      const { lastResult } = await local.get("lastResult");
      if (!link) return { configured: false };
      let queue = null;
      let error = "";
      try {
        queue = await fetchQueue();
      } catch (e) {
        error = e.message;
      }
      return { configured: true, link: link.base, queue, error, run, lastResult };
    }

    case "save-link": {
      parseLink(msg.link); // validate
      await local.set({ queueLink: msg.link.trim(), lastResult: "" });
      return { ok: true };
    }

    case "forget-link":
      await setRun(null);
      await local.remove(["queueLink", "lastResult"]);
      return { ok: true };

    case "start":
      await local.set({ lastResult: "" });
      return { run: await start() };

    case "stop":
      await stop("Paused. Press Start to pick up where you left off.");
      return { ok: true };

    // ---- from the LinkedIn page script
    case "page-ready": {
      const run = await getRun();
      if (!run || !sender.tab || sender.tab.id !== run.tabId) return { active: false };
      const lead = run.drafts[run.index];
      const info = { active: true, lead, position: run.index + 1, total: run.drafts.length };
      if (msg.page === "login") return { ...info, login: true };
      if (msg.page === "profile") {
        return { ...info, matches: slugOf(msg.url) === slugOf(lead.profile_url) };
      }
      // Logged in but somewhere else (e.g. the feed right after logging in): go to the lead.
      await openLead(run);
      return { ...info, navigating: true };
    }

    case "go-to-lead": {
      const run = await getRun();
      if (run) await openLead(run);
      return { ok: true };
    }

    case "sent":
    case "skip": {
      const run = await getRun();
      if (!run) return { ok: false, error: "The helper isn't running." };
      const lead = run.drafts[run.index];
      if (!lead || lead.id !== msg.id) return { ok: false, error: "Out of step. Press Start again." };
      try {
        if (msg.type === "sent") {
          await recordAction(lead.id, {
            action: "sent",
            ...(msg.body ? { body: msg.body } : {}),
            ...(msg.kind ? { kind: msg.kind } : {}),
          });
        } else {
          await recordAction(lead.id, { action: "skip" });
        }
      } catch (e) {
        if (e.status === 429) {
          await stop(e.message);
          return { ok: false, error: e.message, stopped: true };
        }
        // 409 means it was already recorded (e.g. marked on the web page): just move on.
        if (e.status !== 409) return { ok: false, error: e.message };
      }
      const label = msg.type === "sent" ? `Sent to ${lead.first_name}.` : `Skipped ${lead.first_name}.`;
      const result = await advance(run, label);
      return { ok: true, ...result };
    }

    default:
      return { ok: false, error: `Unknown request: ${msg.type}` };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  handle(msg, sender)
    .then(sendResponse)
    .catch((e) => sendResponse({ ok: false, error: e.message }));
  return true; // keep the channel open for the async reply
});

// Closing the helper's tab pauses the run.
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const run = await getRun();
  if (run && run.tabId === tabId) await stop("Paused because the LinkedIn tab was closed. Press Start to continue.");
});

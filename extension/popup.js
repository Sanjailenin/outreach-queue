const $ = (id) => document.getElementById(id);
const bg = (msg) => chrome.runtime.sendMessage(msg);

function note(text, cls = "") {
  $("note").textContent = text || "";
  $("note").className = cls;
}

async function render() {
  const s = await bg({ type: "status" });
  $("setup").classList.toggle("hidden", s.configured);
  $("main").classList.toggle("hidden", !s.configured);
  if (!s.configured) return;

  if (s.error) {
    $("hello").textContent = "";
    note(s.error, "error");
  } else {
    $("hello").textContent = `Hi ${s.queue.sender}!`;
    $("ready").textContent = s.queue.drafts.length;
    $("sent").textContent = `${s.queue.sent_today}/${s.queue.daily_cap}`;
    note(s.lastResult || "", "ok");
  }
  const running = Boolean(s.run);
  $("running").classList.toggle("hidden", !running);
  $("idle").classList.toggle("hidden", running);
  if (running) $("pos").textContent = `${s.run.index + 1} of ${s.run.drafts.length}`;
  $("start").disabled = Boolean(s.error) || !s.queue || !s.queue.drafts.length;
}

$("save").addEventListener("click", async () => {
  const link = $("link").value.trim();
  let origin;
  try {
    const url = new URL(link);
    if (!/\/s\/[A-Za-z0-9_-]+\/?$/.test(url.pathname)) throw new Error();
    origin = `${url.origin}/*`;
  } catch (_) {
    return note("That doesn't look like a queue link. It should end in /s/<code>.", "error");
  }
  // Must be called straight from the click so Chrome shows its permission prompt.
  const granted = await chrome.permissions.request({ origins: [origin] });
  if (!granted) return note("The helper needs that access to load your drafts.", "error");
  const r = await bg({ type: "save-link", link });
  if (!r.ok) return note(r.error, "error");
  note("");
  render();
});

$("start").addEventListener("click", async () => {
  $("start").disabled = true;
  const r = await bg({ type: "start" });
  if (r.error) {
    note(r.error, "error");
    $("start").disabled = false;
    return;
  }
  window.close();
});

$("stop").addEventListener("click", async () => {
  await bg({ type: "stop" });
  render();
});

$("forget").addEventListener("click", async () => {
  await bg({ type: "forget-link" });
  $("link").value = "";
  note("");
  render();
});

render();

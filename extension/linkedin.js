// Outreach Queue Helper: runs on linkedin.com pages.
//
// Only acts in the tab the helper opened, and only while a run is active.
// For the current lead it checks whether you're already connected (the "1st/2nd/3rd" badge,
// Connect/Pending buttons), then clicks "Message" (connected) or "Connect → Add a note"
// (not connected), types the right draft, and highlights LinkedIn's Send button. It NEVER clicks Send: the person reviews the
// message and sends it. When they do, the helper records it and opens the next lead.
//
// LinkedIn changes its page often. Buttons are found by their visible text and
// accessibility labels (English and German). If anything can't be found, the panel
// says so and the person can finish by hand and press "I sent it".

(() => {
  if (window.top !== window || window.__outreachQueueHelper) return;
  window.__outreachQueueHelper = true;

  const WORDS = {
    message: ["message", "nachricht"],
    connect: ["connect", "vernetzen"],
    more: ["more", "mehr", "more actions", "weitere aktionen"],
    addNote: ["add a note", "notiz hinzufügen"],
    withoutNote: ["send without a note", "ohne notiz senden"],
    send: ["send", "senden", "send invitation", "einladung senden", "send now", "jetzt senden"],
    pending: ["pending", "ausstehend"],
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---------------------------------------------------------------- DOM helpers

  function visible(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
  }

  function textOf(el) {
    return [el.getAttribute("aria-label") || "", el.innerText || el.textContent || ""]
      .join(" ").replace(/\s+/g, " ").trim().toLowerCase();
  }

  function escapeRe(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  // Match a whole word or phrase, so "send" doesn't match "sender" and "connect" doesn't match "connections".
  function hasWord(el, words) {
    const t = textOf(el);
    return words.some((w) => new RegExp(`(^|[^\\p{L}])${escapeRe(w)}($|[^\\p{L}])`, "u").test(t));
  }

  function clickables(root) {
    return [...root.querySelectorAll('button, a[role="button"], div[role="button"], [role="menuitem"], a[href*="/messaging/compose"]')]
      .filter(visible);
  }

  function findIn(root, words, exclude = []) {
    if (!root) return null;
    return clickables(root).find((el) => hasWord(el, words) && !exclude.some((x) => hasWord(el, x))) || null;
  }

  // LinkedIn renders its chat window (and possibly dialogs) inside a shadow root
  // (#interop-outlet), which document.querySelectorAll can't see. Search every open shadow root too.
  function allRoots() {
    const roots = [document];
    const walk = (root) => {
      for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) {
          roots.push(el.shadowRoot);
          walk(el.shadowRoot);
        }
      }
    };
    walk(document);
    return roots;
  }

  function deepAll(selector) {
    return allRoots().flatMap((r) => [...r.querySelectorAll(selector)]);
  }

  async function waitFor(fn, timeout = 8000, every = 250) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const v = fn();
      if (v) return v;
      await sleep(every);
    }
    return null;
  }

  // The profile's top card: the section around the person's name.
  function topCard() {
    const h1 = document.querySelector("main h1");
    return (h1 && (h1.closest("section") || h1.closest("main"))) || document.querySelector("main");
  }

  function openDialog() {
    return deepAll('[role="dialog"], [role="alertdialog"]').filter(visible).pop() || null;
  }

  function setNativeValue(textarea, value) {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
    setter.call(textarea, value);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    textarea.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function typeIntoEditor(editor, text) {
    editor.focus();
    document.execCommand("selectAll", false);
    document.execCommand("delete", false);
    const lines = text.split("\n");
    lines.forEach((line, i) => {
      if (line) document.execCommand("insertText", false, line);
      if (i < lines.length - 1) document.execCommand("insertParagraph", false);
    });
    if (!editor.innerText.trim()) {
      // Second try: hand the text to the editor as a paste, which rich-text editors handle themselves.
      const data = new DataTransfer();
      data.setData("text/plain", text);
      editor.focus();
      editor.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
      await sleep(400);
    }
    if (!editor.innerText.trim()) {
      // Last resort if the editor ignored both.
      editor.replaceChildren(...lines.map((l) => {
        const p = document.createElement("p");
        if (l) p.textContent = l;
        else p.appendChild(document.createElement("br"));
        return p;
      }));
      editor.dispatchEvent(new InputEvent("input", { bubbles: true }));
    }
  }

  function highlight(el) {
    el.style.outline = "4px solid #f5a623";
    el.style.outlineOffset = "2px";
    el.style.borderRadius = "6px";
    el.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  // ---------------------------------------------------------------- floating panel

  let panel;
  function makePanel() {
    const host = document.createElement("div");
    host.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:2147483647;";
    const root = host.attachShadow({ mode: "closed" }); // closed, so our own searches never see the panel
    root.innerHTML = `
      <style>
        .box { width: 300px; background: #fff; color: #1c2430; border: 1px solid #d0d6de; border-radius: 12px;
               box-shadow: 0 8px 30px rgba(0,0,0,.18); font: 13.5px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; padding: 12px 14px; }
        .top { display: flex; justify-content: space-between; color: #637083; font-size: 12px; margin-bottom: 4px; }
        .who { font-weight: 600; font-size: 14.5px; }
        .kind { color: #637083; font-size: 12px; margin-bottom: 8px; }
        .status { background: #f2f5f8; border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; }
        .status.warn { background: #fff6e0; color: #6b4600; }
        .status.ok { background: #e7f5ec; color: #1d7a46; }
        .row { display: flex; gap: 6px; flex-wrap: wrap; }
        button { font: inherit; font-size: 12.5px; border: 1px solid #d0d6de; background: #fff; border-radius: 6px; padding: 5px 9px; cursor: pointer; color: #1c2430; }
        button.primary { background: #0a66c2; border-color: #0a66c2; color: #fff; }
        .hidden { display: none; }
      </style>
      <div class="box">
        <div class="top"><span>Outreach Queue</span><span id="pos"></span></div>
        <div class="who" id="who"></div>
        <div class="kind" id="kind"></div>
        <div class="status" id="status">Getting ready…</div>
        <div class="row">
          <button id="go" class="hidden">Go to profile</button>
          <button id="copy">Copy message</button>
          <button id="sent">I sent it ✓</button>
          <button id="skip">Skip</button>
          <button id="pause">Pause</button>
        </div>
      </div>`;
    document.documentElement.appendChild(host);
    const $ = (id) => root.getElementById(id);
    return {
      $,
      status(text, cls = "") {
        $("status").textContent = text;
        $("status").className = `status ${cls}`;
      },
      remove() {
        host.remove();
      },
    };
  }

  // ---------------------------------------------------------------- reporting back

  let reported = false;
  let lead = null;
  let sentKind = null;   // what the helper chose after checking the profile: "message" or "connection"
  let currentText = "";  // the text it typed (and what "Copy message" copies)

  async function report(type, body) {
    if (reported) return;
    reported = true;
    panel.status(type === "sent" ? "Sent ✓ Opening the next person…" : "Skipped. Opening the next person…", "ok");
    const r = await chrome.runtime.sendMessage({ type, id: lead.id, body, kind: type === "sent" ? sentKind : undefined });
    if (!r || !r.ok) {
      reported = false;
      panel.status((r && r.error) || "Couldn't record that. Try again.", "warn");
      return;
    }
    if (r.finished) panel.status("All done for today. Nice work! 🎉", "ok");
  }

  // Watch for the person pressing Send. We only listen; we never click it.
  // Only a real click on Send counts, or (in a message box) Enter followed by the box emptying.
  // Closing the box or deleting the text does not count as sent.
  function watchSend(sendButton, readText, editor) {
    highlight(sendButton);
    let fired = false;
    const onSend = (text) => {
      if (fired) return;
      fired = true;
      setTimeout(() => report("sent", text), 1200);
    };
    sendButton.addEventListener("click", (e) => {
      if (e.isTrusted) onSend(readText());
    }, { capture: true });
    if (editor) {
      editor.addEventListener("keydown", (e) => {
        if (!e.isTrusted || e.key !== "Enter" || e.shiftKey) return;
        const before = readText();
        setTimeout(() => {
          if (before && !readText()) onSend(before);
        }, 1000);
      }, true);
    }
  }

  // ---------------------------------------------------------------- are we connected?

  // The connection degree LinkedIn shows next to the name: "· 1st", "· 2nd", "· 3rd+"
  // (German: "· 1.", "· 2.", "· 3.+"), plus screen-reader text like "1st degree connection".
  function connectionDegree(card) {
    const leaves = [...card.querySelectorAll("span, div, p")]
      .filter((e) => !e.children.length)
      .map((e) => (e.textContent || "").replace(/\s+/g, " ").trim().toLowerCase())
      .filter((t) => t && t.length < 50);
    for (const t of leaves) {
      if (/^(·\s*)?(1st|1\.)$/.test(t) || /\b1st degree\b|kontakt 1\. grades|\b1\. grades/.test(t)) return 1;
      if (/^(·\s*)?(2nd|3rd\+?|2\.|3\.\+?)$/.test(t) || /\b(2nd|3rd) degree\b|kontakt [23]\. grades|\b[23]\. grades/.test(t)) return 2;
    }
    return 0;
  }

  function openMenus() {
    return deepAll('[role="menu"], .artdeco-dropdown__content, [aria-hidden="false"]').filter(visible);
  }

  // Opens "More" and looks for Connect (or Pending) inside it. Leaves the menu open only if Connect was found.
  async function lookUnderMore(card) {
    const more = findIn(card, WORDS.more);
    if (!more) return null;
    more.click();
    const found = await waitFor(() => {
      for (const m of openMenus()) {
        if (findIn(m, WORDS.pending)) return "pending";
        const c = findIn(m, WORDS.connect, [WORDS.pending]);
        if (c) return c;
      }
      return null;
    }, 2500);
    if (!found || found === "pending") more.click(); // close the menu again
    return found;
  }

  async function detectRelation() {
    const card = topCard();
    if (findIn(card, WORDS.pending)) return { state: "pending" };
    const degree = connectionDegree(card);
    if (degree === 1) return { state: "connected", why: "1st-degree connection" };
    const connect = findIn(card, WORDS.connect, [WORDS.pending]);
    if (connect) return { state: "not_connected", connect, why: degree ? "2nd/3rd-degree" : "Connect button shown" };
    const underMore = await lookUnderMore(card);
    if (underMore === "pending") return { state: "pending" };
    if (underMore) return { state: "not_connected", connect: underMore, why: "Connect is under More" };
    if (degree >= 2) return { state: "not_connected", why: "2nd/3rd-degree" };
    if (findIn(card, WORDS.message)) return { state: "connected", why: "Message button and no Connect" };
    return { state: "unknown" };
  }

  // ---------------------------------------------------------------- the two flows

  async function connectFlow(text, preFound) {
    const card = topCard();
    let connect = preFound && preFound.isConnected && visible(preFound) ? preFound : findIn(card, WORDS.connect, [WORDS.pending]);
    if (!connect) {
      const underMore = await lookUnderMore(card);
      connect = underMore && underMore !== "pending" ? underMore : null;
    }
    if (!connect) {
      panel.status("Couldn't find the Connect button. Send it by hand (use “Copy message”), then press “I sent it”, or Skip.", "warn");
      return;
    }
    connect.click();

    const dialog = await waitFor(openDialog, 6000);
    if (!dialog) {
      panel.status("LinkedIn didn't open the invitation box. Finish by hand, then press “I sent it”.", "warn");
      return;
    }
    const addNote = await waitFor(() => findIn(openDialog(), WORDS.addNote), 3000);
    if (!addNote) {
      const without = findIn(openDialog(), WORDS.withoutNote);
      panel.status("LinkedIn didn't offer “Add a note” (free accounts get only a few notes a month). You can send without a note, or Skip.", "warn");
      if (without) watchSend(without, () => "");
      return;
    }
    addNote.click();
    const textarea = await waitFor(() => openDialog() && openDialog().querySelector("textarea"), 4000);
    if (!textarea) {
      panel.status("LinkedIn asked for something else (maybe Premium for notes). Finish by hand, or Skip.", "warn");
      return;
    }
    setNativeValue(textarea, text);
    const send = await waitFor(() => findIn(openDialog(), WORDS.send, [WORDS.withoutNote]), 3000);
    if (!send) {
      panel.status("Note typed in. Press LinkedIn's Send button, then “I sent it” if the helper doesn't notice.", "warn");
      return;
    }
    if (text.length > 300) {
      panel.status(`Note typed in, but it's ${text.length} characters and LinkedIn allows 300. Shorten it, then press the highlighted Send button.`, "warn");
    } else {
      panel.status("Note typed in. Check it, then press the highlighted Send button.", "ok");
    }
    watchSend(send, () => textarea.value);
  }

  async function messageFlow(text) {
    const card = topCard();
    const btn = findIn(card, WORDS.message);
    if (!btn) {
      panel.status("Couldn't find the Message button. Use “Copy message”, send by hand, then press “I sent it”, or Skip.", "warn");
      return;
    }
    btn.click();
    const editor = await waitFor(() => {
      const eds = deepAll('.msg-form__contenteditable, [contenteditable="true"][role="textbox"], [contenteditable="true"][aria-label]')
        .filter((e) => visible(e) && e.isContentEditable);
      return eds.pop() || null;
    }, 10000);
    if (!editor) {
      panel.status("The message box didn't open. Use “Copy message”, paste it by hand, send, then press “I sent it”.", "warn");
      return;
    }
    await sleep(400);
    await typeIntoEditor(editor, text);
    if (!editor.innerText.trim()) {
      panel.status("The message box opened but wouldn't accept the text. Click into it, press ⌘V to paste (already copied), then Send.", "warn");
      await navigator.clipboard.writeText(text).catch(() => {});
      watchSend(editor, () => editor.innerText.trim(), editor);
      return;
    }
    const form = editor.closest("form") || editor.closest('[class*="msg-form"]') || document;
    const send = await waitFor(
      () => [...form.querySelectorAll('button[type="submit"], button')].filter(visible).find((b) => hasWord(b, WORDS.send)) || null,
      3000,
    );
    if (!send) {
      panel.status("Message typed in. Press LinkedIn's Send button, then “I sent it”.", "warn");
      return;
    }
    panel.status("Message typed in. Check it, then press the highlighted Send button.", "ok");
    watchSend(send, () => editor.innerText.replace(/\n{3,}/g, "\n\n").trim(), editor);
  }

  // ---------------------------------------------------------------- start

  function pageType() {
    const p = location.pathname;
    if (/^\/(login|uas\/login|checkpoint|authwall|signup)/.test(p) || document.querySelector('input[name="session_password"]')) {
      return "login";
    }
    if (/^\/in\/[^/]+\/?$/.test(p)) return "profile";
    return "other";
  }

  async function main() {
    const type = pageType();
    const info = await chrome.runtime.sendMessage({ type: "page-ready", page: type, url: location.href }).catch(() => null);
    if (!info || !info.active || info.navigating) return;

    lead = info.lead;
    panel = makePanel();
    panel.$("pos").textContent = `${info.position} of ${info.total}`;
    panel.$("who").textContent = `${lead.first_name} ${lead.last_name}`.trim() || lead.profile_url;
    panel.$("kind").textContent = "Checking whether you're connected…";
    currentText = lead.body;

    panel.$("copy").addEventListener("click", async () => {
      await navigator.clipboard.writeText(currentText).catch(() => {});
      panel.$("copy").textContent = "Copied!";
      setTimeout(() => (panel.$("copy").textContent = "Copy message"), 1500);
    });
    panel.$("sent").addEventListener("click", () => report("sent"));
    panel.$("skip").addEventListener("click", () => report("skip"));
    panel.$("pause").addEventListener("click", async () => {
      await chrome.runtime.sendMessage({ type: "stop" });
      panel.status("Paused. Click the helper icon and press Start to continue.");
    });
    panel.$("go").addEventListener("click", () => chrome.runtime.sendMessage({ type: "go-to-lead" }));

    if (info.login) {
      panel.status("Log in to LinkedIn here. The helper continues by itself once you're in.", "warn");
      return;
    }
    if (!info.matches) {
      panel.status("This isn't the profile in your queue (LinkedIn may have changed the address).", "warn");
      panel.$("go").classList.remove("hidden");
      return;
    }

    await waitFor(() => document.querySelector("main h1"), 10000);
    await sleep(800); // let the action buttons render
    try {
      const rel = await detectRelation();
      const messageText = lead.message_text || lead.body;
      const noteText = lead.note_text || lead.body;
      if (rel.state === "pending") {
        panel.$("kind").textContent = "Connection request already pending";
        panel.status("You already sent this person a request. Press Skip.", "warn");
      } else if (rel.state === "connected") {
        sentKind = "message";
        currentText = messageText;
        panel.$("kind").textContent = `✓ Already connected (${rel.why}) → message`;
        await messageFlow(messageText);
      } else if (rel.state === "not_connected") {
        sentKind = "connection";
        currentText = noteText;
        panel.$("kind").textContent = `Not connected yet (${rel.why}) → connection request with a note`;
        await connectFlow(noteText, rel.connect);
      } else {
        // Couldn't tell: fall back to the type from the lead list.
        sentKind = lead.kind;
        currentText = lead.kind === "connection" ? noteText : messageText;
        panel.$("kind").textContent = "Couldn't tell if you're connected, so using the lead list's type";
        if (lead.kind === "connection") await connectFlow(noteText);
        else await messageFlow(messageText);
      }
    } catch (e) {
      panel.status(`Something went wrong (${e.message}). Finish by hand, then press “I sent it”, or Skip.`, "warn");
    }
  }

  main();
})();

// Outreach Queue: small progressive enhancements. No build step, no dependencies.

(function () {
  "use strict";

  // ---- character counters (connection notes have a hard 300-character limit)
  function updateCounter(area) {
    const counter = area.closest("form, article")?.querySelector(".counter");
    if (!counter) return;
    const limit = parseInt(area.dataset.limit || "0", 10);
    const n = area.value.length;
    counter.textContent = limit ? `${n} / ${limit} characters` : `${n} characters`;
    counter.classList.toggle("over", limit > 0 && n > limit);
  }
  document.querySelectorAll("textarea.counted").forEach((area) => {
    updateCounter(area);
    area.addEventListener("input", () => updateCounter(area));
  });

  // ---- copy-link buttons (admin pages)
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      // Fallback for http:// pages, where the async clipboard API is blocked.
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }
  document.querySelectorAll(".copy-link").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.preventDefault();
      const ok = await copyText(btn.dataset.link);
      const label = btn.textContent;
      btn.textContent = ok ? "Copied!" : "Copy failed";
      setTimeout(() => (btn.textContent = label), 1500);
    });
  });

  // ---- dashboard: poll draft-writing progress
  const progress = document.getElementById("progress");
  if (progress && !progress.classList.contains("hidden")) {
    const tick = async () => {
      try {
        const r = await fetch(progress.dataset.url, { credentials: "same-origin" });
        const data = await r.json();
        document.getElementById("queued-count").textContent = data.queued;
        if (data.queued === 0 || !data.running) return window.location.reload();
      } catch (_) { /* try again next tick */ }
      setTimeout(tick, 2500);
    };
    setTimeout(tick, 2500);
  }

  // ---- sender queue
  const queue = document.getElementById("queue");
  const base = queue?.dataset.base;
  if (!base) return;

  async function post(id, payload) {
    const r = await fetch(`${base}/m/${id}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || !data.ok) throw new Error(data.error || "Something went wrong. Reload the page and try again.");
    return data;
  }

  function flash(card, text, cls) {
    let note = card.querySelector(".note");
    if (!note) {
      note = document.createElement("div");
      card.appendChild(note);
    }
    note.className = `note ${cls || ""}`;
    note.textContent = text;
  }

  function removeCard(card, text) {
    card.classList.add("gone");
    flash(card, text, "ok");
    setTimeout(() => card.remove(), 900);
  }

  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const card = btn.closest(".draft, .followup");
    if (!card) return;
    const id = card.dataset.id;
    const area = card.querySelector("textarea.body");
    btn.disabled = true;
    try {
      if (btn.classList.contains("act-open")) {
        const limit = parseInt(area.dataset.limit || "0", 10);
        if (limit && area.value.length > limit) {
          flash(card, `LinkedIn only allows ${limit} characters in a connection note. Shorten it first.`, "error");
          return;
        }
        // Open the tab first, synchronously, so popup blockers allow it.
        window.open(card.dataset.url, "_blank", "noopener");
        await copyText(area.value);
        await post(id, { action: "save", body: area.value });
        flash(card, "Copied. Paste it into LinkedIn, send it, then press Mark sent.", "ok");
        card.querySelector(".act-sent")?.classList.add("primary");
      } else if (btn.classList.contains("act-sent")) {
        await post(id, { action: "sent", body: area.value });
        const counter = document.getElementById("done-today");
        if (counter) counter.textContent = parseInt(counter.textContent, 10) + 1;
        removeCard(card, "Marked as sent ✓");
      } else if (btn.classList.contains("act-skip")) {
        await post(id, { action: "skip" });
        removeCard(card, "Skipped");
      } else if (btn.classList.contains("act-replied")) {
        await post(id, { action: "replied" });
        removeCard(card, "Marked as replied ✓");
      } else if (btn.classList.contains("act-followed")) {
        await post(id, { action: "followed_up" });
        removeCard(card, "Follow-up noted ✓");
      }
    } catch (err) {
      flash(card, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
})();

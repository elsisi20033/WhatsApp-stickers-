(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("form"), go = $("go"), formError = $("formError");
  const duration = $("duration"), durationOut = $("durationOut");
  const results = $("results"), sheet = $("sheet"), progress = $("progress");
  const tpl = $("stickerTpl");

  let pollTimer = null;
  let current = null;          // the <audio> that is playing
  const rendered = new Map();  // index -> status already drawn

  duration.addEventListener("input", () => { durationOut.textContent = duration.value; });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    formError.hidden = true;
    const body = {
      urls: $("urls").value,
      start: parseFloat($("start").value) || 0,
      duration: parseInt(duration.value, 10),
      mode: form.querySelector('input[name="mode"]:checked').value,
      pack: $("pack").value,
      author: $("author").value,
    };
    go.disabled = true;
    go.textContent = "بنحوّل…";
    try {
      const res = await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "التحويل ما بدأش. جرّب تاني.");
      start(data);
    } catch (err) {
      formError.textContent = err.message;
      formError.hidden = false;
      resetButton();
    }
  });

  function resetButton() {
    go.disabled = false;
    go.textContent = "حوّل لملصقات";
  }

  function start(job) {
    clearTimeout(pollTimer);
    stopSound();
    sheet.innerHTML = "";
    rendered.clear();
    $("packBar").hidden = true;
    $("packTitle").textContent = job.pack;
    results.hidden = false;
    results.scrollIntoView({ behavior: "smooth", block: "start" });
    update(job);
  }

  async function poll(id) {
    try {
      const res = await fetch(`/api/jobs/${id}`);
      if (!res.ok) throw new Error();
      update(await res.json());
    } catch {
      pollTimer = setTimeout(() => poll(id), 3000);
    }
  }

  function update(job) {
    job.items.forEach((item) => drawItem(job.id, item));
    const done = job.items.filter((i) => i.status === "done").length;
    const failed = job.items.filter((i) => i.status === "error").length;
    const total = job.items.length;
    progress.textContent = job.done
      ? `خلصنا: ${done} من ${total} ملصق${failed ? `، ${failed} ما اتحوّلش` : ""}`
      : `بنجهّز ${done + failed} من ${total}…`;

    if (job.done) {
      resetButton();
      if (done > 0) showPackBar(job.id, done);
    } else {
      pollTimer = setTimeout(() => poll(job.id), 1500);
    }
  }

  function drawItem(jobId, item) {
    let slot = sheet.querySelector(`[data-index="${item.index}"]`);
    if (!slot) {
      slot = tpl.content.firstElementChild.cloneNode(true);
      slot.dataset.index = item.index;
      slot.classList.add("pending");
      slot.querySelector(".sticker").style.setProperty("--tilt", `${(Math.random() * 8 - 4).toFixed(1)}deg`);
      slot.querySelector(".sticker").disabled = true;
      slot.querySelector(".caption").textContent = shortUrl(item.url);
      sheet.appendChild(slot);
    }
    if (rendered.get(item.index) === item.status) return;
    rendered.set(item.index, item.status);

    const peel = slot.querySelector(".peel");
    const btn = slot.querySelector(".sticker");
    if (item.status === "error") {
      slot.classList.replace("pending", "failed");
      peel.textContent = item.error || "ما اتحوّلش";
      return;
    }
    if (item.status !== "done") return;

    const base = `/files/${jobId}/`;
    slot.classList.remove("pending");
    peel.innerHTML = "";
    const img = new Image();
    img.src = base + item.sticker;
    img.alt = item.title || "ملصق";
    peel.appendChild(img);
    slot.querySelector(".caption").textContent = item.title || shortUrl(item.url);

    if (item.audio) {
      const audio = new Audio(base + item.audio);
      audio.preload = "none";
      btn.disabled = false;
      btn.addEventListener("click", () => toggleSound(audio, btn));
      audio.addEventListener("ended", () => btn.classList.remove("playing"));
    } else {
      btn.setAttribute("aria-label", "الفيديو ده من غير صوت");
    }

    const actions = slot.querySelector(".actions");
    actions.append(
      chip("الملصق", base + item.sticker + "?dl=1"),
      chip("فيديو بالصوت", base + item.video + "?dl=1"),
    );
    if (item.audio) actions.append(chip("الصوت", base + item.audio + "?dl=1"));
    if (navigator.canShare) actions.append(shareChip(base + item.sticker, item.sticker));
  }

  function chip(label, href) {
    const a = document.createElement("a");
    a.className = "chip";
    a.href = href;
    a.textContent = label;
    a.download = "";
    return a;
  }

  function shareChip(url, name) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.textContent = "شارك";
    b.addEventListener("click", async () => {
      try {
        const blob = await (await fetch(url)).blob();
        const file = new File([blob], name, { type: "image/webp" });
        if (navigator.canShare({ files: [file] })) await navigator.share({ files: [file] });
      } catch { /* user closed the share sheet */ }
    });
    return b;
  }

  function toggleSound(audio, btn) {
    if (current === audio && !audio.paused) { stopSound(); return; }
    stopSound();
    current = audio;
    audio.currentTime = 0;
    audio.play().then(() => btn.classList.add("playing")).catch(() => {});
    current.btn = btn;
  }

  function stopSound() {
    if (!current) return;
    current.pause();
    current.btn && current.btn.classList.remove("playing");
    current = null;
  }

  function showPackBar(jobId, count) {
    $("packDl").href = `/api/jobs/${jobId}/pack.wastickers`;
    $("allDl").href = `/api/jobs/${jobId}/all.zip`;
    $("packWarn").hidden = count >= 3;
    $("packBar").hidden = false;
  }

  function shortUrl(u) {
    try { const p = new URL(u); return p.hostname.replace("www.", "") + p.pathname; }
    catch { return u; }
  }
})();

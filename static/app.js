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

  const source = () => form.querySelector('input[name="source"]:checked').value;
  form.querySelectorAll('input[name="source"]').forEach((r) => r.addEventListener("change", () => {
    const channel = source() === "channel";
    $("linksBox").hidden = channel;
    $("channelBox").hidden = !channel;
    formError.hidden = true;
  }));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    formError.hidden = true;
    const pack = $("pack").value.trim();
    const body = {
      start: parseFloat($("start").value) || 0,
      duration: parseInt(duration.value, 10),
      mode: form.querySelector('input[name="mode"]:checked').value,
      pack,
      author: $("author").value,
    };
    if (source() === "channel") {
      body.channel = $("channel").value.trim();
      body.limit = parseInt($("limit").value, 10);
      if (!body.channel) return showError("اكتب لينك القناة أو اسمها.");
      // untouched default name: let the server name the pack after the channel
      if (pack === $("pack").defaultValue) body.pack = "";
    } else {
      body.urls = $("urls").value;
    }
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
      showError(err.message);
    }
  });

  function showError(msg) {
    formError.textContent = msg;
    formError.hidden = false;
    resetButton();
  }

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
    $("packTitle").textContent = job.pack;
    if (job.error) {
      progress.textContent = job.error;
    } else if (job.expanding) {
      progress.textContent = "بنجيب فيديوهات القناة…";
    } else {
      progress.textContent = job.done
        ? `خلصنا: ${done} من ${total} ملصق${failed ? `، ${failed} ما اتحوّلش` : ""}`
        : `بنجهّز ${done + failed} من ${total}…`;
    }

    if (job.done) {
      resetButton();
      if (done > 0) showPackBar(job.id, done, job.packs);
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
    if (item.sound_sticker) {
      const hot = chip("ملصق بالصوت", base + item.sound_sticker + "?dl=1");
      hot.classList.add("hot");
      hot.title = "فيديو 5 ثواني تعمل منه ملصق بالصوت في واتساب";
      actions.append(hot);
      if (navigator.canShare) {
        actions.append(shareChip(base + item.sound_sticker, item.sound_sticker, "video/mp4", "احفظ في الصور"));
      }
    }
    actions.append(
      chip("الملصق", base + item.sticker + "?dl=1"),
      chip("فيديو بالصوت", base + item.video + "?dl=1"),
    );
    if (item.audio) actions.append(chip("الصوت", base + item.audio + "?dl=1"));
    if (navigator.canShare) actions.append(shareChip(base + item.sticker, item.sticker, "image/webp", "شارك"));
  }

  function chip(label, href) {
    const a = document.createElement("a");
    a.className = "chip";
    a.href = href;
    a.textContent = label;
    a.download = "";
    return a;
  }

  function shareChip(url, name, type, label) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.textContent = label;
    b.addEventListener("click", async () => {
      try {
        const blob = await (await fetch(url)).blob();
        const file = new File([blob], name, { type });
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

  function showPackBar(jobId, count, packs) {
    const parts = $("packParts");
    parts.innerHTML = "";
    $("packDl").hidden = packs > 1;
    parts.hidden = packs <= 1;
    if (packs > 1) {
      for (let n = 1; n <= packs; n++) {
        const a = document.createElement("a");
        a.className = "btn-primary";
        a.href = `/api/jobs/${jobId}/pack.wastickers?part=${n}`;
        a.textContent = `باكدج ${n} من ${packs}`;
        parts.appendChild(a);
      }
    }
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

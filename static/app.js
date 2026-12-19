"use strict";
/* نزّلها — واجهة الويب. عقد API:
   POST /api/preview {url} | POST /api/jobs {url,quality} | GET /api/jobs/{id}
   POST /api/jobs/{id}/cancel | GET /api/jobs/{id}/file */

const $ = (id) => document.getElementById(id);
const els = {
  url: $("url"), pasteBtn: $("pasteBtn"), platform: $("platform"),
  preview: $("preview"), thumb: $("previewThumb"), title: $("previewTitle"),
  duration: $("previewDuration"), size: $("previewSize"), previewNote: $("previewNote"),
  downloadBtn: $("downloadBtn"), job: $("job"), track: $("progressTrack"),
  bar: $("progressBar"), message: $("jobMessage"), percent: $("jobPercent"),
  cancelBtn: $("cancelBtn"), fileBtn: $("fileBtn"), fileName: $("fileName"),
  iosHint: $("iosHint"), error: $("error"), installBtn: $("installBtn"),
};

const PLATFORMS = [
  [/(^|\.)youtube\.com$|(^|\.)youtu\.be$|(^|\.)youtube-nocookie\.com$/, "يوتيوب"],
  [/(^|\.)tiktok\.com$/, "تيك توك"],
  [/(^|\.)instagram\.com$/, "إنستغرام"],
  [/(^|\.)facebook\.com$|(^|\.)fb\.watch$|(^|\.)fb\.com$/, "فيسبوك"],
  [/(^|\.)x\.com$|(^|\.)twitter\.com$/, "إكس"],
  [/(^|\.)threads\.(net|com)$/, "ثريدز"],
  [/(^|\.)snapchat\.com$/, "سناب شات"],
];

let previewSeq = 0;      // لتجاهل ردود معاينة قديمة
let previewTimer = null;
let currentJobId = null;
let pollTimer = null;
let autoDownloadTried = false;

function extractUrl(text) {
  if (!text) return "";
  const m = String(text).match(/https?:\/\/[^\s<>"']+/i);
  return m ? m[0].replace(/[)\].,،؛]+$/, "") : "";
}
function validUrl(text) {
  try {
    const u = new URL(extractUrl(text) || text.trim());
    return (u.protocol === "http:" || u.protocol === "https:") ? u : null;
  } catch { return null; }
}
function platformName(u) {
  const host = u.hostname.toLowerCase();
  for (const [re, name] of PLATFORMS) if (re.test(host)) return name;
  return null;
}
function showError(msg) {
  els.error.textContent = msg;
  els.error.hidden = !msg;
}
function fmtDuration(v) {
  if (v == null || v === "") return "";
  if (typeof v === "string" && /[:دث]/.test(v)) return "المدة: " + v;
  const s = Math.round(Number(v));
  if (!Number.isFinite(s) || s <= 0) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return "المدة: " + (h ? h + ":" + pad(m) + ":" + pad(sec) : m + ":" + pad(sec));
}
function fmtSize(v) {
  if (v == null || v === "") return "";
  if (typeof v === "string" && /[a-zA-Z\u0600-\u06FF]/.test(v) && Number.isNaN(Number(v))) {
    return "الحجم تقريباً: " + v;
  }
  const bytes = Number(v);
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  const units = ["بايت", "كيلوبايت", "ميغابايت", "غيغابايت"];
  let n = bytes, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return "الحجم تقريباً: " + (i === 0 ? n : n.toFixed(1)) + " " + units[i];
}

async function apiJson(path, options) {
  const res = await fetch(path, options);
  let data = null;
  try { data = await res.json(); } catch { /* رد غير JSON */ }
  if (!res.ok || (data && data.error)) {
    throw new Error((data && data.error) || "صار خطأ بالخادم (" + res.status + ")، جرّب مرة تانية.");
  }
  return data || {};
}
const postJson = (path, body) => apiJson(path, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/* ---------- المعاينة ---------- */
function clearPreview() {
  els.preview.hidden = true;
  els.thumb.hidden = true; els.thumb.removeAttribute("src");
  els.title.hidden = true; els.duration.hidden = true; els.size.hidden = true;
  els.previewNote.hidden = true;
}
function onUrlChanged() {
  const u = validUrl(els.url.value);
  const name = u ? platformName(u) : null;
  els.platform.hidden = !u;
  if (u) els.platform.textContent = name ? "المنصة: " + name : "رابط عام — منجرّب نزّله";
  clearTimeout(previewTimer);
  if (!u) { previewSeq++; clearPreview(); return; }
  previewTimer = setTimeout(() => loadPreview(u.href), 450);
}
async function loadPreview(url) {
  const seq = ++previewSeq;
  els.previewNote.hidden = false;
  els.previewNote.textContent = "عم نجيب معاينة…";
  try {
    const d = await postJson("/api/preview", { url });
    if (seq !== previewSeq) return;
    els.previewNote.hidden = true;
    const hasThumb = !!d.thumbnail, hasTitle = !!d.title;
    const dur = fmtDuration(d.duration), siz = fmtSize(d.approx_size);
    if (hasThumb) { els.thumb.src = d.thumbnail; els.thumb.hidden = false; }
    else els.thumb.hidden = true;
    els.title.textContent = d.title || ""; els.title.hidden = !hasTitle;
    els.duration.textContent = dur; els.duration.hidden = !dur;
    els.size.textContent = siz; els.size.hidden = !siz;
    if (d.platform) { els.platform.hidden = false; els.platform.textContent = "المنصة: " + d.platform; }
    els.preview.hidden = !(hasThumb || hasTitle || dur || siz);
  } catch (e) {
    if (seq !== previewSeq) return;
    /* فشل المعاينة لا يمنع التحميل */
    clearPreview();
    els.previewNote.hidden = false;
    els.previewNote.textContent = "ما قدرنا نجيب معاينة (" + e.message + ") — فيك تكمل التحميل عادي.";
  }
}
els.thumb.addEventListener("error", () => { els.thumb.hidden = true; });
els.url.addEventListener("input", onUrlChanged);
els.url.addEventListener("paste", () => setTimeout(() => {
  const found = extractUrl(els.url.value);
  if (found && found !== els.url.value.trim()) els.url.value = found;
  onUrlChanged();
}, 0));

els.pasteBtn.addEventListener("click", async () => {
  showError("");
  try {
    if (!navigator.clipboard || !navigator.clipboard.readText) throw new Error("unsupported");
    const text = await navigator.clipboard.readText();
    const found = extractUrl(text);
    if (!found) { showError("ما لقينا رابط بالحافظة — انسخ رابط الفيديو أولاً."); return; }
    els.url.value = found;
    onUrlChanged();
  } catch {
    els.url.focus();
    showError("المتصفح ما سمح باللصق التلقائي — الصق الرابط يدوياً بالحقل.");
  }
});

/* ---------- التحميل والتقدم ---------- */
function setProgress(pct, message) {
  const p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
  els.bar.style.width = p + "%";
  els.track.setAttribute("aria-valuenow", String(p));
  els.percent.textContent = p + "٪";
  if (message) els.message.textContent = message;
}
function stopPolling() { clearTimeout(pollTimer); pollTimer = null; }
function finishJobUi() {
  els.downloadBtn.disabled = false;
  els.cancelBtn.hidden = true;
}

async function pollJob(id) {
  let d;
  try {
    d = await apiJson("/api/jobs/" + encodeURIComponent(id));
  } catch (e) {
    /* انقطاع عابر: نعيد المحاولة بدل إعلان الفشل فوراً */
    pollTimer = setTimeout(() => pollJob(id), 2000);
    els.message.textContent = "الاتصال متقطع، عم نعيد المحاولة…";
    return;
  }
  if (id !== currentJobId) return;
  const status = d.status || "running";
  const fallback = {
    queued: "بالانتظار، دورك قريب…",
    running: "عم ينزّل الفيديو…",
    done: "جهز! اضغط زر التنزيل 👇",
    error: "ما زبط التحميل.",
    canceled: "أُلغي التحميل.",
  }[status] || "عم يشتغل…";

  if (status === "done") {
    stopPolling();
    setProgress(100, d.message || fallback);
    const fileUrl = "/api/jobs/" + encodeURIComponent(id) + "/file";
    els.fileBtn.href = fileUrl;
    if (d.filename) els.fileBtn.setAttribute("download", d.filename);
    els.fileBtn.hidden = false;
    els.fileName.hidden = !d.filename;
    if (d.filename) els.fileName.textContent = d.filename;
    els.iosHint.hidden = !/iPhone|iPad|iPod/i.test(navigator.userAgent);
    finishJobUi();
    if (!autoDownloadTried) {
      autoDownloadTried = true;
      /* محاولة تنزيل تلقائي مرة واحدة؛ سفاري قد يحجبها فيبقى الزر واضحاً */
      setTimeout(() => { try { els.fileBtn.click(); } catch { /* الزر اليدوي موجود */ } }, 350);
    }
    return;
  }
  if (status === "error" || status === "canceled") {
    stopPolling();
    setProgress(d.progress, d.message || fallback);
    showError(d.error || fallback);
    finishJobUi();
    return;
  }
  setProgress(d.progress, d.message || fallback);
  pollTimer = setTimeout(() => pollJob(id), 1000);
}

els.downloadBtn.addEventListener("click", async () => {
  showError("");
  const u = validUrl(els.url.value);
  if (!u) { showError("الصق رابط فيديو صحيح أولاً (يبدأ بـ https)."); els.url.focus(); return; }
  const quality = (document.querySelector('input[name="quality"]:checked') || {}).value || "best";
  els.downloadBtn.disabled = true;
  els.job.hidden = false;
  els.fileBtn.hidden = true; els.fileName.hidden = true; els.iosHint.hidden = true;
  els.cancelBtn.hidden = false;
  autoDownloadTried = false;
  setProgress(0, "عم نبلّش…");
  try {
    const d = await postJson("/api/jobs", { url: u.href, quality });
    if (!d.id) throw new Error("الخادم ما رجّع رقم مهمة، جرّب مرة تانية.");
    currentJobId = String(d.id);
    stopPolling();
    pollJob(currentJobId);
  } catch (e) {
    showError(e.message);
    els.job.hidden = true;
    finishJobUi();
  }
});

els.cancelBtn.addEventListener("click", async () => {
  if (!currentJobId) return;
  els.cancelBtn.disabled = true;
  els.message.textContent = "عم نلغي…";
  try {
    await apiJson("/api/jobs/" + encodeURIComponent(currentJobId) + "/cancel", { method: "POST" });
  } catch (e) {
    showError(e.message);
  } finally {
    els.cancelBtn.disabled = false;
  }
  /* الحالة النهائية تصل عبر polling */
});

/* ---------- تثبيت PWA (أندرويد/كروم) ---------- */
let installPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installPrompt = e;
  els.installBtn.hidden = false;
});
els.installBtn.addEventListener("click", async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  await installPrompt.userChoice.catch(() => {});
  installPrompt = null;
  els.installBtn.hidden = true;
});

/* Service worker: هيكل الصفحة فقط، لا API ولا ملفات تحميل (انظر sw.js) */
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("sw.js").catch(() => { /* الموقع يعمل بدونه */ });
  });
}

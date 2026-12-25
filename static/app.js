"use strict";
/* نزّلها — واجهة الويب. عقد API:
   POST /api/preview {url} | POST /api/jobs {url,quality} | GET /api/jobs/{id}
   POST /api/jobs/{id}/cancel | GET /api/jobs/{id}/file
   السجل والإعدادات محلياً في localStorage على جهاز المستخدم فقط. */

const $ = (id) => document.getElementById(id);
const els = {
  url: $("url"), pasteBtn: $("pasteBtn"), platform: $("platform"),
  preview: $("preview"), thumb: $("previewThumb"), title: $("previewTitle"),
  duration: $("previewDuration"), size: $("previewSize"), previewKind: $("previewKind"),
  previewNote: $("previewNote"), qualityFieldset: $("qualityFieldset"),
  downloadBtn: $("downloadBtn"), queueBtn: $("queueBtn"),
  queueCard: $("queueCard"), queueList: $("queueList"),
  resumeQueueBtn: $("resumeQueueBtn"), clearQueueBtn: $("clearQueueBtn"),
  historyCard: $("historyCard"), historyList: $("historyList"),
  historySearch: $("historySearch"), historyEmpty: $("historyEmpty"),
  platformChips: $("platformChips"), historySort: $("historySort"),
  historySortValue: $("historySortValue"), historySortMenu: $("historySortMenu"),
  clearHistoryBtn: $("clearHistoryBtn"), toast: $("toast"),
  shareAutoToggle: $("shareAutoToggle"), notifyBtn: $("notifyBtn"), notifyNote: $("notifyNote"),
  error: $("error"), notice: $("notice"), installBtn: $("installBtn"),
};

const PLATFORMS = [
  [/(^|\.)youtube\.com$|(^|\.)youtu\.be$|(^|\.)youtube-nocookie\.com$/, "يوتيوب"],
  [/(^|\.)tiktok\.com$/, "تيك توك"],
  [/(^|\.)instagram\.com$/, "إنستغرام"],
  [/(^|\.)facebook\.com$|(^|\.)fb\.watch$|(^|\.)fb\.com$/, "فيسبوك"],
  [/(^|\.)x\.com$|(^|\.)twitter\.com$/, "إكس"],
  [/(^|\.)threads\.(net|com)$/, "ثريدز"],
  [/(^|\.)snapchat\.com$/, "سناب شات"],
  [/(^|\.)likee\.video$|(^|\.)likee\.onelink\.me$/, "لايكي"],
  [/^(www\.|m\.|k\.)?kwai\.com$|^kw\.ai$|^s\.kw\.ai$|^(www\.)?kwai-video\.com$/, "كواي"],
  [/(^|\.)vimeo\.com$/, "فيميو"],
  [/(^|\.)dailymotion\.com$|^dai\.ly$/, "ديلي موشن"],
  [/(^|\.)pinterest\.[a-z.]+$|^pin\.it$/, "بينترست"],
  [/(^|\.)reddit\.com$|(^|\.)redd\.it$/, "ريديت"],
  [/(^|\.)bilibili\.com$|^b23\.tv$/, "بيليبيلي"],
  [/(^|\.)tumblr\.com$/, "تمبلر"],
  [/(^|\.)ted\.com$/, "TED"],
  [/(^|\.)linkedin\.com$/, "لينكدإن"],
  [/(^|\.)9gag\.com$/, "9GAG"],
  [/(^|\.)imdb\.com$/, "آي إم دي بي"],
  [/(^|\.)pexels\.com$/, "بيكسلز"],
  [/(^|\.)unsplash\.com$/, "أنسبلاش"],
  [/(^|\.)veoh\.com$/, "فيوه"],
];
const QUALITY_LABELS = { best: "أفضل جودة", "1080": "1080", "720": "720", "360": "360", mp3: "MP3 صوت" };
const LS = { quality: "nazzilha.quality", shareAuto: "nazzilha.shareAuto",
             history: "nazzilha.history.v1", historySort: "nazzilha.historySort",
             queue: "nazzilha.queue.v1" };

function lsGet(key, fallback) {
  try { const v = localStorage.getItem(key); return v == null ? fallback : JSON.parse(v); }
  catch { return fallback; }
}
function lsSet(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; }
  catch { return false; /* وضع خاص/ممتلئ: نتابع بلا حفظ */ }
}
let toastTimer = null;
function showToast(msg) {
  if (!els.toast) { showNotice(msg); return; }
  els.toast.textContent = msg;
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.hidden = true; }, 3200);
}

function extractUrls(text) {
  if (!text) return [];
  const found = String(text).match(/https?:\/\/[^\s<>"']+/gi) || [];
  const cleaned = found.map((u) => u.replace(/[)\].,،؛]+$/, ""));
  return [...new Set(cleaned)];
}
function extractUrl(text) { return extractUrls(text)[0] || ""; }
function validUrl(text) {
  try {
    const u = new URL(extractUrl(text) || String(text || "").trim());
    return (u.protocol === "http:" || u.protocol === "https:") ? u : null;
  } catch { return null; }
}
function platformName(u) {
  const host = u.hostname.toLowerCase();
  for (const [re, name] of PLATFORMS) if (re.test(host)) return name;
  return null;
}
function showError(msg) { els.error.textContent = msg || ""; els.error.hidden = !msg; }
function showNotice(msg) { els.notice.textContent = msg || ""; els.notice.hidden = !msg; }
function fmtDuration(v) {
  if (v == null || v === "") return "";
  if (typeof v === "string" && /[:دث]/.test(v)) return "المدة: " + v;
  const s = Math.round(Number(v));
  if (!Number.isFinite(s) || s <= 0) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return "المدة: " + (h ? h + ":" + pad(m) + ":" + pad(sec) : m + ":" + pad(sec));
}
function fmtSize(v, approx) {
  if (v == null || v === "") return "";
  if (typeof v === "string" && /[a-zA-Z\u0600-\u06FF]/.test(v) && Number.isNaN(Number(v))) {
    return (approx ? "الحجم تقريباً: " : "الحجم: ") + v;
  }
  const bytes = Number(v);
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  const units = ["بايت", "كيلوبايت", "ميغابايت", "غيغابايت"];
  let n = bytes, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return (approx ? "الحجم تقريباً: " : "الحجم: ") + (i === 0 ? n : n.toFixed(1)) + " " + units[i];
}
function fmtDate(ts) {
  try {
    return new Intl.DateTimeFormat("ar", { dateStyle: "medium", timeStyle: "short" }).format(new Date(ts));
  } catch { return ""; }
}

async function apiJson(path, options) {
  const res = await fetch(path, options);
  let data = null;
  try { data = await res.json(); } catch { /* رد غير JSON */ }
  if (!res.ok || (data && data.error)) {
    const err = new Error((data && data.error) || "صار خطأ بالخادم (" + res.status + ")، جرّب مرة تانية.");
    err.definitive = !!(data && data.definitive);
    err.status = res.status;
    throw err;
  }
  return data || {};
}
const postJson = (path, body) => apiJson(path, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/* ---------- الجودة والإعدادات المحفوظة ---------- */
function selectedQuality() {
  return (document.querySelector('input[name="quality"]:checked') || {}).value || "best";
}
(function restoreSettings() {
  const q = lsGet(LS.quality, "best");
  const radio = document.querySelector('input[name="quality"][value="' + q + '"]');
  if (radio) radio.checked = true;
  els.shareAutoToggle.checked = lsGet(LS.shareAuto, true) !== false;
})();
document.querySelectorAll('input[name="quality"]').forEach((r) =>
  r.addEventListener("change", () => lsSet(LS.quality, selectedQuality())));
els.shareAutoToggle.addEventListener("change", () => {
  lsSet(LS.shareAuto, els.shareAutoToggle.checked);
  showNotice(els.shareAutoToggle.checked
    ? "التحميل التلقائي عند المشاركة شغال."
    : "التحميل التلقائي عند المشاركة مطفي؛ الرابط المشارَك بيجهز وبينتظر كبستك.");
});

/* ---------- المعاينة ---------- */
let previewSeq = 0;
let previewTimer = null;
let lastPreview = null; // {url, platform, title, thumbnail, approx_size}
let lastPreviewError = null; // {url, message} خطأ حاسم من المعاينة (ستوري مقفل مثلاً)
function kindLabel(kind, count, imageCount, videoCount) {
  if (kind === "gallery") {
    if (videoCount > 0 && imageCount > 0)
      return "ألبوم مختلط: " + count + " عناصر (" + imageCount + " صور و"
        + videoCount + " فيديو) — بيتنزّل كملف ZIP واحد، والجودة للفيديو";
    if (videoCount > 0)
      return "ألبوم فيديو: " + count + " فيديوهات — بيتنزّل كملف ZIP واحد";
    return "ألبوم صور: " + (count || "") + " صور — بيتنزّل كملف ZIP واحد";
  }
  if (kind === "image") return "صورة بأعلى دقة";
  return "";
}
function setQualityEnabled(enabled) {
  if (els.qualityFieldset) els.qualityFieldset.disabled = !enabled;
}
function clearPreview() {
  els.preview.hidden = true;
  els.thumb.hidden = true; els.thumb.removeAttribute("src");
  els.title.hidden = true; els.duration.hidden = true; els.size.hidden = true;
  els.previewKind.hidden = true;
  els.previewNote.hidden = true;
  setQualityEnabled(true);
}
function onUrlChanged() {
  const urls = extractUrls(els.url.value);
  const u = urls.length ? validUrl(urls[0]) : null;
  const name = u ? platformName(u) : null;
  els.platform.hidden = !u;
  if (u) {
    els.platform.textContent = (name ? "المنصة: " + name : "رابط عام — منجرّب نزّله")
      + (urls.length > 1 ? " • " + urls.length + " روابط بالقائمة" : "");
  }
  clearTimeout(previewTimer);
  if (!u) { previewSeq++; clearPreview(); lastPreview = null; lastPreviewError = null; return; }
  previewTimer = setTimeout(() => loadPreview(u.href), 450);
}
async function loadPreview(url) {
  const seq = ++previewSeq;
  els.previewNote.hidden = false;
  els.previewNote.textContent = "عم نجيب معاينة…";
  try {
    const d = await postJson("/api/preview", { url });
    if (seq !== previewSeq) return;
    lastPreviewError = null;
    lastPreview = { url, platform: d.platform || null, title: d.title || null,
                    thumbnail: d.thumbnail || null, approx_size: d.approx_size ?? null,
                    kind: d.kind || "video", count: d.count || 1,
                    image_count: d.image_count || 0, video_count: d.video_count || 0 };
    els.previewNote.hidden = true;
    const dur = fmtDuration(d.duration), siz = fmtSize(d.approx_size, true);
    if (d.thumbnail) { els.thumb.src = d.thumbnail; els.thumb.hidden = false; }
    else els.thumb.hidden = true;
    els.title.textContent = d.title || ""; els.title.hidden = !d.title;
    els.duration.textContent = dur; els.duration.hidden = !dur;
    els.size.textContent = siz; els.size.hidden = !siz;
    const klabel = kindLabel(d.kind, d.count, d.image_count, d.video_count);
    els.previewKind.textContent = klabel; els.previewKind.hidden = !klabel;
    /* الصور بأعلى دقة دائماً؛ الجودة للفيديو وحده في الألبوم المختلط */
    setQualityEnabled(!(d.kind === "image"
      || (d.kind === "gallery" && !(d.video_count > 0))));
    if (d.platform) { els.platform.hidden = false; els.platform.textContent = "المنصة: " + d.platform; }
    els.preview.hidden = !(d.thumbnail || d.title || dur || siz || klabel);
  } catch (e) {
    if (seq !== previewSeq) return;
    lastPreview = null;
    lastPreviewError = e.definitive ? { url, message: e.message } : null;
    clearPreview();
    els.previewNote.hidden = false;
    /* خطأ حاسم (ستوري/هايلايت مقفل بتسجيل الدخول مثلاً): الرسالة
       كما هي، بلا إيحاء أن التحميل سيعمل */
    els.previewNote.textContent = e.definitive
      ? e.message
      : "ما قدرنا نجيب معاينة (" + e.message + ") — فيك تكمل التحميل عادي.";
  }
}
els.thumb.addEventListener("error", () => { els.thumb.hidden = true; });
els.url.addEventListener("input", onUrlChanged);

/* ---------- اللصق: يدوي وتلقائي عند عودة التركيز ---------- */
let lastFilledByApp = ""; // آخر رابط ملأه التطبيق نفسه (لصق/مشاركة/سجل)
function fillUrl(url, note) {
  els.url.value = url;
  lastFilledByApp = url;
  onUrlChanged();
  if (note) showNotice(note);
}
async function pasteFromClipboard(manual) {
  try {
    if (!navigator.clipboard || !navigator.clipboard.readText) throw new Error("unsupported");
    const text = await navigator.clipboard.readText();
    const found = extractUrls(text);
    if (!found.length) {
      if (manual) showError("ما لقينا رابط بالحافظة — انسخ رابط الفيديو أولاً.");
      return false;
    }
    fillUrl(found.join("\n"), manual ? "" : "لصقت الرابط من الحافظة. اختر الجودة واضغط «نزّلها الآن».");
    return true;
  } catch {
    if (manual) {
      els.url.focus();
      showError("المتصفح ما سمح باللصق التلقائي — الصق الرابط يدوياً بالحقل.");
    }
    return false;
  }
}
els.pasteBtn.addEventListener("click", () => { showError(""); pasteFromClipboard(true); });

let lastAutoPasted = "";
async function autoPasteOnFocus() {
  /* لا نطلب إذناً ولا نزعج: نقرأ فقط إن كان الإذن ممنوحاً أصلاً،
     ولا ندهس كتابة المستخدم (الحقل فارغ أو يحمل ما ملأه التطبيق). */
  const current = els.url.value.trim();
  if (current && current !== lastFilledByApp) return;
  try {
    if (!navigator.clipboard || !navigator.clipboard.readText) return;
    if (navigator.permissions && navigator.permissions.query) {
      const perm = await navigator.permissions.query({ name: "clipboard-read" });
      if (perm.state !== "granted") return;
    } else return;
    const text = await navigator.clipboard.readText();
    const found = extractUrl(text);
    if (!found || found === current || found === lastAutoPasted) return;
    lastAutoPasted = found;
    fillUrl(found, "لصقت الرابط من الحافظة. اختر الجودة واضغط «نزّلها الآن».");
  } catch { /* سفاري وغيره: زر اللصق اليدوي موجود */ }
}
window.addEventListener("focus", autoPasteOnFocus);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") autoPasteOnFocus();
});

/*PURE-BEGIN — منطق صافٍ بلا DOM، يُختبر في Node من tests/test_web_parity.js */
/* ترتيب شرائح المنصات وملصقاتها كما في تطبيق أندرويد (HistoryFilter) */
const PLATFORM_KEYS = ["youtube", "tiktok", "facebook", "x", "instagram",
  "threads", "snapchat", "likee", "kwai", "dailymotion", "vimeo",
  "pinterest", "reddit", "bilibili", "tumblr", "ted", "linkedin",
  "9gag", "imdb", "pexels", "unsplash", "veoh", "tools", "other"];
const PLATFORM_LABELS = { youtube: "يوتيوب", tiktok: "تيك توك",
  facebook: "فيسبوك", x: "إكس", instagram: "إنستغرام", threads: "ثريدز",
  snapchat: "سناب شات", likee: "لايكي", kwai: "كواي",
  dailymotion: "ديلي موشن", vimeo: "فيميو", pinterest: "بينترست",
  reddit: "ريديت", bilibili: "بيليبيلي", tumblr: "تمبلر", ted: "TED",
  linkedin: "لينكدإن", "9gag": "9GAG", imdb: "آي إم دي بي",
  pexels: "بيكسلز", unsplash: "أنسبلاش", veoh: "فيوه",
  tools: "أدوات", other: "أخرى" };
function historyPlatformKey(item) {
  /* الملصق المحفوظ أولاً؛ سجل قديم بلا منصة يُستنتج من بادئة الاسم كالتطبيق */
  const p = String((item && item.platform) || "").trim();
  const lower = p.toLowerCase();
  if (p.includes("يوتيوب") || lower.includes("youtube")) return "youtube";
  if (p.includes("تيك توك") || lower.includes("tiktok")) return "tiktok";
  if (p.includes("فيسبوك") || lower.includes("facebook")) return "facebook";
  if (p === "X" || p.includes("إكس") || lower.includes("twitter")) return "x";
  if (p.includes("إنستغرام") || p.includes("انستغرام")
      || lower.includes("instagram")) return "instagram";
  if (p.includes("ثريدز") || lower.includes("threads")) return "threads";
  if (p.includes("سناب") || lower.includes("snapchat")) return "snapchat";
  if (p.includes("لايكي") || lower.includes("likee")) return "likee";
  if (p.includes("كواي") || lower.includes("kwai")) return "kwai";
  if (p.includes("ديلي موشن") || lower.includes("dailymotion")
      || lower.includes("dai.ly")) return "dailymotion";
  if (p.includes("فيميو") || lower.includes("vimeo")) return "vimeo";
  if (p.includes("بينترست") || lower.includes("pinterest")
      || lower.includes("pin.it")) return "pinterest";
  if (p.includes("ريديت") || lower.includes("reddit")
      || lower.includes("redd.it")) return "reddit";
  if (p.includes("بيليبيلي") || lower.includes("bilibili")) return "bilibili";
  if (p.includes("تمبلر") || lower.includes("tumblr")) return "tumblr";
  if (p === "TED" || lower === "ted") return "ted";
  if (p.includes("لينكدإن") || lower.includes("linkedin")) return "linkedin";
  if (lower.includes("9gag")) return "9gag";
  if (p.includes("آي إم دي بي") || lower.includes("imdb")) return "imdb";
  if (p.includes("بيكسلز") || lower.includes("pexels")) return "pexels";
  if (p.includes("أنسبلاش") || lower.includes("unsplash")) return "unsplash";
  if (p.includes("فيوه") || lower.includes("veoh")) return "veoh";
  if (p.includes("أدوات") || lower.includes("tools")) return "tools";
  if (p && p !== "—") return "other";
  const n = String((item && item.filename) || "").toLowerCase();
  const prefixes = [["likee-", "likee"], ["likee_", "likee"],
    ["kwai-", "kwai"], ["kwai_", "kwai"],
    ["dailymotion-", "dailymotion"], ["dailymotion_", "dailymotion"],
    ["vimeo-", "vimeo"], ["vimeo_", "vimeo"],
    ["threads-", "threads"], ["threads_", "threads"],
    ["snapchat-", "snapchat"], ["snap-", "snapchat"],
    ["instagram-", "instagram"], ["tiktok-", "tiktok"],
    ["youtube-", "youtube"], ["facebook-", "facebook"],
    ["pinterest-", "pinterest"], ["reddit-", "reddit"],
    ["bilibili-", "bilibili"], ["tumblr-", "tumblr"], ["ted-", "ted"],
    ["linkedin-", "linkedin"], ["9gag-", "9gag"], ["imdb-", "imdb"],
    ["pexels-", "pexels"], ["unsplash-", "unsplash"], ["veoh-", "veoh"]];
  for (const [prefix, key] of prefixes) if (n.startsWith(prefix)) return key;
  /* رابط محفوظ بلا منصة: نستنتج من نطاقه قبل «أخرى» */
  const url = String((item && item.url) || "").toLowerCase();
  const hosts = [["youtube.", "youtube"], ["youtu.be", "youtube"],
    ["tiktok.", "tiktok"], ["facebook.", "facebook"], ["fb.watch", "facebook"],
    ["instagram.", "instagram"], ["threads.", "threads"],
    ["snapchat.", "snapchat"], ["likee.", "likee"], ["kwai.", "kwai"],
    ["kw.ai", "kwai"], ["dailymotion.", "dailymotion"], ["dai.ly", "dailymotion"],
    ["vimeo.", "vimeo"], ["pinterest.", "pinterest"], ["pin.it", "pinterest"],
    ["reddit.", "reddit"], ["redd.it", "reddit"],
    ["bilibili.", "bilibili"], ["b23.tv", "bilibili"],
    ["tumblr.", "tumblr"], ["ted.com", "ted"],
    ["linkedin.", "linkedin"], ["9gag.", "9gag"], ["imdb.", "imdb"],
    ["pexels.", "pexels"], ["unsplash.", "unsplash"], ["veoh.", "veoh"],
    ["x.com", "x"], ["twitter.", "x"]];
  for (const [host, key] of hosts) if (url.includes(host)) return key;
  return "other";
}
function presentPlatformKeys(items) {
  const present = new Set((items || []).map(historyPlatformKey));
  return PLATFORM_KEYS.filter((key) => present.has(key));
}
const HISTORY_LIMIT = 200;
function trimHistory(list, limit) {
  /* الأحدث أولاً؛ عند التجاوز تُحذف الأقدم غير المفضلة أولاً،
     ولا تُمس المفضلة إلا إن فاضت وحدها عن الحد */
  const max = limit || HISTORY_LIMIT;
  const out = [...(list || [])];
  while (out.length > max) {
    let idx = -1;
    for (let i = out.length - 1; i >= 0; i--) {
      if (!out[i].favorite) { idx = i; break; }
    }
    out.splice(idx >= 0 ? idx : out.length - 1, 1);
  }
  return out;
}
const SORT_OPTIONS = [
  { value: "newest", label: "الأحدث" },
  { value: "oldest", label: "الأقدم" },
  { value: "largest", label: "الأكبر حجماً" },
  { value: "smallest", label: "الأصغر حجماً" },
];
function normalizeSort(value) {
  return SORT_OPTIONS.some((o) => o.value === value) ? value : "newest";
}
function sortLabel(value) {
  const found = SORT_OPTIONS.find((o) => o.value === normalizeSort(value));
  return found ? found.label : SORT_OPTIONS[0].label;
}
function sortHistoryEntries(entries, sort) {
  /* entries: [{item, idx}] — الحجم المجهول يغرق آخراً بالاتجاهين كالتطبيق */
  const at = (e) => Number(e.item && e.item.at) || 0;
  const size = (e) => Number(e.item && e.item.size) || 0;
  const bySize = (a, b, largestFirst) => {
    const sa = size(a), sb = size(b);
    if (sa <= 0 && sb <= 0) return 0;
    if (sa <= 0) return 1;
    if (sb <= 0) return -1;
    return largestFirst ? sb - sa : sa - sb;
  };
  return [...entries].sort((a, b) => {
    let r = 0;
    if (sort === "oldest") r = at(a) - at(b);
    else if (sort === "largest") r = bySize(a, b, true);
    else if (sort === "smallest") r = bySize(a, b, false);
    else r = at(b) - at(a);
    return r || (at(b) - at(a)) || (a.idx - b.idx);
  });
}
const QUEUE_QUALITIES = ["best", "1080", "720", "360", "mp3"];
function serializeQueue(items) {
  /* يُحفظ المنتظر والجاري فقط؛ الجاري عند التحديث يصير «مقاطَع» لا مكتملاً */
  return (items || [])
    .filter((i) => i && (i.status === "waiting" || i.status === "running"))
    .map((i) => ({ url: i.url,
                   quality: QUEUE_QUALITIES.includes(i.quality) ? i.quality : "best",
                   interrupted: i.status === "running" }));
}
function restoreQueueData(data) {
  if (!Array.isArray(data)) return [];
  const out = [];
  for (const raw of data) {
    if (!raw || typeof raw.url !== "string") continue;
    let u;
    try { u = new URL(raw.url); } catch { continue; }
    if (u.protocol !== "http:" && u.protocol !== "https:") continue;
    out.push({ url: u.href,
               quality: QUEUE_QUALITIES.includes(raw.quality) ? raw.quality : "best",
               interrupted: raw.interrupted === true });
  }
  return out;
}
function shareAction(env) {
  /* مشاركة نظام إن وُجدت، وإلا نسخ الرابط، وإلا لا شيء متاحاً */
  if (env && env.hasShare) return "share";
  if (env && env.hasClipboard) return "copy";
  return "none";
}
/* إزالة عنصر من القائمة فوراً (إلغاء العنصر العالق): يعيد true إن وُجد.
   الإلغاء المحلي لا ينتظر الخادم أبداً — ملاحظة وائل 2026-12-20
   «بضغط إلغاء ما بغير شي» على عنصر ستوري عالق في حلقة الاستطلاع. */
function removeQueueItem(queue, item) {
  const i = (queue || []).indexOf(item);
  if (i < 0) return false;
  queue.splice(i, 1);
  return true;
}
/* قرار استطلاع حالة المهمة عند فشل طلب الحالة:
   404 يعني المهمة ما عادت على الخادم (أعيد تشغيله/نُشرت نسخة جديدة
   أثناء التحميل) فإعادة المحاولة عبث وتنتهي فوراً؛ أعطال الاتصال
   العابرة تُعاد حتى حد واضح ثم فشل صريح، لا تعليق للأبد.
   (ملاحظة وائل 2026-12-20: ستوري علق «الاتصال متقطع» بلا نهاية) */
const POLL_MAX_FAILURES = 15;
function pollFailureDecision(httpStatus, consecutiveFailures) {
  if (httpStatus === 404) {
    return { action: "fail", message:
      "المهمة ما عادت موجودة على الخادم (يمكن أعيد تشغيله أثناء "
      + "التحميل)، فوقفنا هالمحاولة. اضغط «نزّلها الآن» مرة تانية "
      + "إذا بدك تعيدها." };
  }
  if (consecutiveFailures >= POLL_MAX_FAILURES) {
    return { action: "fail", message:
      "انقطع الاتصال بالخادم وما قدرنا نعرف حالة التحميل، "
      + "فوقفنا هالمحاولة بدل ما تضل معلقة. تأكد من اتصالك "
      + "وجرّب مرة تانية." };
  }
  return { action: "retry", message: "الاتصال متقطع، عم نعيد المحاولة…" };
}
/*PURE-END*/

/* ---------- السجل المحلي: مفضلة وفرز وبحث (مساواة بالتطبيق) ---------- */
const AUDIO_EXT = /\.(mp3|m4a|opus|aac|ogg|wav)$/i;
const IMAGE_EXT = /\.(jpg|jpeg|png|webp|gif)$/i;
function historyKind(item) {
  /* ترحيل السجلات القديمة بلا kind: من الامتداد (gif صورة، zip ألبوم) */
  if (item.kind === "image" || item.kind === "gallery") return item.kind;
  if (/\.zip$/i.test(item.filename || "")) return "gallery";
  if (IMAGE_EXT.test(item.filename || "")) return "image";
  return "video";
}
function normalizeHistoryItem(item) {
  /* ترحيل: سجلات قديمة بلا مفضلة/نوع تُستكمل دون فقدان أي حقل */
  if (!item || typeof item !== "object") return null;
  return { ...item, favorite: item.favorite === true, kind: historyKind(item) };
}
function loadHistory() {
  const h = lsGet(LS.history, []);
  if (!Array.isArray(h)) return [];
  return h.map(normalizeHistoryItem).filter(Boolean);
}
function saveHistory(h) {
  /* حد 200 كالتطبيق؛ المصغّرات روابط لا بيانات مضمّنة فالحجم صغير،
     وإن امتلأت حصة المتصفح تُقلم الأقدم غير المفضلة حتى يتسع، بلا انهيار */
  let list = trimHistory(h);
  while (!lsSet(LS.history, list)) {
    if (!list.length) break;
    let idx = -1;
    for (let i = list.length - 1; i >= 0; i--) {
      if (!list[i].favorite) { idx = i; break; }
    }
    if (idx < 0) break; // مفضلة فقط وما اتسعت: نترك المحفوظ السابق كما هو
    list.splice(idx, 1);
  }
}
function addHistory(entry) {
  const h = loadHistory();
  h.unshift(normalizeHistoryItem(entry));
  saveHistory(h);
  renderHistory();
}
function isAudioItem(item) {
  return historyKind(item) === "video"
    && (item.quality === "mp3" || AUDIO_EXT.test(item.filename || ""));
}
function isImageItem(item) {
  const kind = historyKind(item);
  return kind === "image" || kind === "gallery";
}
function normalizeSearch(text) {
  return String(text || "").toLowerCase()
    .replace(/[\u064B-\u0652\u0640]/g, "")   // تشكيل وتطويل عربي
    .replace(/[إأآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي")
    .trim();
}
function historyMatches(item, filter, query, platformKey) {
  if (filter === "video" && (isAudioItem(item) || isImageItem(item))) return false;
  if (filter === "audio" && !isAudioItem(item)) return false;
  if (filter === "image" && !isImageItem(item)) return false;
  if (filter === "favorites" && !item.favorite) return false;
  if (platformKey && platformKey !== "all"
      && historyPlatformKey(item) !== platformKey) return false;
  const q = normalizeSearch(query);
  if (!q) return true;
  const hay = normalizeSearch([item.filename, item.title, item.platform].filter(Boolean).join(" "));
  return q.split(/\s+/).every((word) => hay.includes(word));
}
function historyCounts(h) {
  return {
    all: h.length,
    video: h.filter((i) => !isAudioItem(i) && !isImageItem(i)).length,
    audio: h.filter(isAudioItem).length,
    image: h.filter(isImageItem).length,
    favorites: h.filter((i) => i.favorite).length,
  };
}
let historyFilter = "all";
let historyPlatform = "all";
let historySort = normalizeSort(lsGet(LS.historySort, "newest"));
/* قائمة ترتيب مخصصة بهوية «دمشقي ليلي» بدل قائمة النظام البيضاء */
function refreshSortUi() {
  if (els.historySortValue) els.historySortValue.textContent = sortLabel(historySort);
  if (els.historySortMenu) {
    els.historySortMenu.querySelectorAll("[data-sort]").forEach((li) =>
      li.setAttribute("aria-selected",
        li.dataset.sort === historySort ? "true" : "false"));
  }
}
function setSortMenuOpen(open, focusSelected) {
  if (!els.historySort || !els.historySortMenu) return;
  els.historySortMenu.hidden = !open;
  els.historySort.setAttribute("aria-expanded", open ? "true" : "false");
  if (open && focusSelected) {
    const selected = els.historySortMenu
      .querySelector('[data-sort="' + historySort + '"]');
    if (selected) selected.focus();
  }
}
function chooseSort(value) {
  historySort = normalizeSort(value);
  lsSet(LS.historySort, historySort);
  refreshSortUi();
  setSortMenuOpen(false);
  renderHistory();
  if (els.historySort) els.historySort.focus();
}
if (els.historySort && els.historySortMenu) {
  refreshSortUi();
  const sortOptions = () =>
    [...els.historySortMenu.querySelectorAll("[data-sort]")];
  els.historySort.addEventListener("click", () =>
    setSortMenuOpen(els.historySortMenu.hidden));
  els.historySort.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setSortMenuOpen(true, true);
    } else if (e.key === "Escape") {
      setSortMenuOpen(false);
    }
  });
  sortOptions().forEach((li) => {
    li.addEventListener("click", () => chooseSort(li.dataset.sort));
    li.addEventListener("keydown", (e) => {
      const options = sortOptions();
      const idx = options.indexOf(li);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const next = e.key === "ArrowDown"
          ? options[(idx + 1) % options.length]
          : options[(idx - 1 + options.length) % options.length];
        next.focus();
      } else if (e.key === "Home" || e.key === "End") {
        e.preventDefault();
        (e.key === "Home" ? options[0] : options[options.length - 1]).focus();
      } else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        chooseSort(li.dataset.sort);
      } else if (e.key === "Escape" || e.key === "Tab") {
        setSortMenuOpen(false);
        if (e.key === "Escape") els.historySort.focus();
      }
    });
  });
  document.addEventListener("click", (e) => {
    if (!els.historySortMenu.hidden
        && !e.target.closest(".sort-dropdown")) {
      setSortMenuOpen(false);
    }
  });
}
function renderPlatformChips(h) {
  if (!els.platformChips) return;
  const present = presentPlatformKeys(h);
  if (historyPlatform !== "all" && !present.includes(historyPlatform)) {
    historyPlatform = "all"; // منصة اختفت من السجل: نرجع للكل
  }
  const counts = {};
  h.forEach((item) => {
    const key = historyPlatformKey(item);
    counts[key] = (counts[key] || 0) + 1;
  });
  els.platformChips.textContent = "";
  els.platformChips.hidden = !h.length;
  const makeChip = (key, label, count) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "platform-chip" + (historyPlatform === key ? " is-active" : "");
    chip.dataset.platform = key;
    chip.setAttribute("aria-pressed", historyPlatform === key ? "true" : "false");
    const labelSpan = document.createElement("span");
    labelSpan.textContent = label;
    chip.appendChild(labelSpan);
    const c = document.createElement("span");
    c.className = "count";
    c.textContent = "(" + count + ")";
    chip.appendChild(c);
    chip.addEventListener("click", () => {
      historyPlatform = key;
      renderHistory();
    });
    els.platformChips.appendChild(chip);
  };
  makeChip("all", "كل المنصات", h.length);
  present.forEach((key) => makeChip(key, PLATFORM_LABELS[key] || key, counts[key] || 0));
}
async function shareHistoryItem(item) {
  /* نشارك رابط المنشور الأصلي لا الملف: الملف على جهاز المستخدم لا عند الموقع */
  const url = item && item.url;
  if (!url) { showToast("ما في رابط أصلي محفوظ لهذه البطاقة."); return; }
  const action = shareAction({
    hasShare: typeof navigator !== "undefined" && !!navigator.share,
    hasClipboard: typeof navigator !== "undefined"
      && !!(navigator.clipboard && navigator.clipboard.writeText),
  });
  if (action === "share") {
    try {
      await navigator.share({ title: item.title || item.filename || "نزّلها",
                              text: item.filename || item.title || "", url });
      return;
    } catch (e) {
      if (e && e.name === "AbortError") return; // المستخدم ألغى بنفسه
      /* غير ذلك نسقط للنسخ إن أمكن */
    }
  }
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(url);
      showToast("نُسخ رابط المنشور الأصلي ✓ الصقه وين ما بدك.");
      return;
    } catch { /* نسقط للرسالة الصريحة */ }
  }
  showToast("المتصفح ما بيدعم المشاركة ولا النسخ هنا — الرابط: " + url);
}
function setHistoryFilter(filter) {
  historyFilter = filter;
  document.querySelectorAll(".filter-pill").forEach((b) =>
    b.classList.toggle("is-active", b.dataset.filter === filter));
  renderHistory();
}
document.querySelectorAll(".filter-pill").forEach((b) =>
  b.addEventListener("click", () => setHistoryFilter(b.dataset.filter)));
els.historySearch.addEventListener("input", renderHistory);

const EMPTY_STATES = {
  all: "لسا ما في تنزيلات بالسجل 🌙 نزّل أول فيديو وبيظهر هون.",
  video: "ما في فيديوهات بالسجل بعد.",
  audio: "ما في صوتيات بالسجل بعد — جرّب جودة MP3.",
  image: "ما في صور بالسجل بعد — جرّب رابط صورة من إنستغرام أو بينترست أو ريديت.",
  favorites: "ما في مفضلة بعد ♥ كبس القلب على أي بطاقة بالسجل.",
};
function renderHistory() {
  const h = loadHistory();
  const counts = historyCounts(h);
  document.querySelectorAll("[data-count]").forEach((el) => {
    el.textContent = counts[el.dataset.count] ? "(" + counts[el.dataset.count] + ")" : "";
  });
  renderPlatformChips(h);
  const query = els.historySearch.value;
  const visible = sortHistoryEntries(
    h.map((item, idx) => ({ item, idx }))
      .filter(({ item }) => historyMatches(item, historyFilter, query, historyPlatform)),
    historySort);
  els.historyList.textContent = "";
  els.historyEmpty.hidden = visible.length > 0;
  if (!visible.length) {
    els.historyEmpty.textContent = (h.length && (normalizeSearch(query)
        || historyPlatform !== "all"))
      ? "ما لقينا شي بيطابق بحثك وفرزك — جرّب كلمة أو منصة تانية."
      : EMPTY_STATES[historyFilter];
  }
  visible.forEach(({ item, idx }) => {
    const card = document.createElement("div");
    card.className = "history-item";
    if (item.thumbnail) {
      const img = document.createElement("img");
      img.src = item.thumbnail; img.alt = ""; img.loading = "lazy";
      img.addEventListener("error", () => img.remove());
      card.appendChild(img);
    } else {
      const ph = document.createElement("div");
      ph.className = "thumb-placeholder";
      ph.textContent = isAudioItem(item) ? "♪"
        : historyKind(item) === "gallery" ? "▦"
        : isImageItem(item) ? "▣" : "▶";
      card.appendChild(ph);
    }
    const body = document.createElement("div");
    body.className = "history-body";
    const name = document.createElement("p");
    name.className = "history-name"; name.dir = "auto";
    name.textContent = item.filename || item.title || "فيديو";
    const meta = document.createElement("p");
    meta.className = "history-meta";
    const kindText = historyKind(item) === "gallery"
      ? "ألبوم" + (item.count ? " (" + item.count + ")" : "") + " • ZIP"
      : historyKind(item) === "image" ? "صورة بأعلى دقة"
      : QUALITY_LABELS[item.quality] || item.quality;
    meta.textContent = [item.platform, kindText,
      fmtSize(item.size, false).replace("الحجم: ", ""), fmtDate(item.at)]
      .filter(Boolean).join(" • ");
    body.append(name, meta);

    const actions = document.createElement("div");
    actions.className = "history-actions";
    const fav = document.createElement("button");
    fav.type = "button";
    fav.className = "fav-btn" + (item.favorite ? " is-fav" : "");
    fav.textContent = item.favorite ? "♥" : "♡";
    fav.setAttribute("aria-pressed", item.favorite ? "true" : "false");
    fav.setAttribute("aria-label", item.favorite ? "إزالة من المفضلة" : "إضافة إلى المفضلة");
    fav.title = item.favorite ? "إزالة من المفضلة" : "إضافة إلى المفضلة";
    fav.addEventListener("click", (e) => {
      e.stopPropagation();
      const list = loadHistory();
      if (list[idx]) { list[idx].favorite = !list[idx].favorite; saveHistory(list); }
      renderHistory();
    });
    const del = document.createElement("button");
    del.type = "button"; del.className = "btn btn-ghost btn-small";
    del.textContent = "حذف";
    del.addEventListener("click", (e) => {
      e.stopPropagation();
      const list = loadHistory(); list.splice(idx, 1); saveHistory(list); renderHistory();
    });
    actions.append(fav, del);
    if (item.url) {
      const share = document.createElement("button");
      share.type = "button"; share.className = "btn btn-ghost btn-small share-btn";
      share.textContent = "مشاركة الرابط";
      share.title = "مشاركة رابط المنشور الأصلي (لا الملف)";
      share.setAttribute("aria-label", "مشاركة رابط المنشور الأصلي");
      share.addEventListener("click", (e) => {
        e.stopPropagation();
        shareHistoryItem(item);
      });
      actions.appendChild(share);
    }
    card.append(body, actions);
    card.title = "إعادة ملء الرابط الأصلي";
    card.addEventListener("click", () => {
      if (item.url) {
        fillUrl(item.url, "رجّعنا الرابط من السجل — اضغط «نزّلها الآن» لتحميله من جديد.");
        document.getElementById("homeSection")
          .scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
    els.historyList.appendChild(card);
  });
}
els.clearHistoryBtn.addEventListener("click", () => { saveHistory([]); renderHistory(); });

/* ---------- التنقّل العلوي بين الأقسام ---------- */
document.querySelectorAll(".nav-pill").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-pill").forEach((b) =>
      b.classList.toggle("is-active", b === btn));
    if (btn.dataset.navFilter) setHistoryFilter(btn.dataset.navFilter);
    else if (btn.dataset.nav === "historyCard") setHistoryFilter("all");
    const target = document.getElementById(btn.dataset.nav);
    if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
  });
});

/* ---------- إشعارات المتصفح (بإذن المستخدم فقط) ---------- */
function refreshNotifyUi() {
  if (!("Notification" in window)) {
    els.notifyBtn.hidden = true;
    els.notifyNote.hidden = false;
    els.notifyNote.textContent = "المتصفح لا يدعم الإشعارات هنا.";
    return;
  }
  if (Notification.permission === "granted") {
    els.notifyBtn.textContent = "الإشعارات مفعّلة ✓";
    els.notifyBtn.disabled = true;
  } else if (Notification.permission === "denied") {
    els.notifyBtn.hidden = true;
    els.notifyNote.hidden = false;
    els.notifyNote.textContent = "الإشعارات محجوبة من إعدادات المتصفح.";
  }
}
els.notifyBtn.addEventListener("click", async () => {
  if (!("Notification" in window)) return;
  try { await Notification.requestPermission(); } catch { /* يبقى الزر */ }
  refreshNotifyUi();
});
function notifyDone(filename) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  if (document.visibilityState === "visible") return; // المستخدم شايف الصفحة أصلاً
  try {
    new Notification("نزّلها 🌙 جهز الملف", {
      body: filename || "الملف جاهز للتنزيل",
      icon: "icons/icon-192.png",
      tag: "nazzilha-done",
    });
  } catch { /* بعض المتصفحات تشترط service worker */ }
}

/* ---------- قائمة الانتظار والتنفيذ بالتتابع ---------- */
const queue = [];       // عناصر: {uid,url,quality,status,message,progress,jobId,filename,size,preview}
let queueSeq = 0;
let processing = false;
let lastPersistedQueue = null;
function persistQueue() {
  /* روابط المنتظر محفوظة على الجهاز فقط؛ نكتب فقط عند تغيّر فعلي
     حتى لا نضرب localStorage مع كل تحديث تقدم */
  const data = serializeQueue(queue);
  const text = JSON.stringify(data);
  if (text === lastPersistedQueue) return;
  if (lsSet(LS.queue, data)) lastPersistedQueue = text;
}

function enqueueUrls(urls, quality) {
  let added = 0;
  for (const raw of urls) {
    const u = validUrl(raw);
    if (!u) continue;
    const item = {
      uid: ++queueSeq, url: u.href, quality,
      status: "waiting", message: "بالانتظار…", progress: 0,
      jobId: null, filename: null, size: null,
      preview: (lastPreview && lastPreview.url === u.href) ? lastPreview : null,
      previewError: (lastPreviewError && lastPreviewError.url === u.href)
        ? lastPreviewError.message : null,
      autoTried: false,
    };
    queue.push(item);
    added++;
    if (!item.preview) fetchPreviewFor(item);
  }
  renderQueue();
  processQueue();
  return added;
}
async function fetchPreviewFor(item) {
  try {
    const d = await postJson("/api/preview", { url: item.url });
    item.preview = { platform: d.platform || null, title: d.title || null,
                     thumbnail: d.thumbnail || null, approx_size: d.approx_size ?? null,
                     kind: d.kind || "video", count: d.count || 1,
                    image_count: d.image_count || 0, video_count: d.video_count || 0 };
    renderQueue();
  } catch (e) {
    /* خطأ حاسم من المعاينة (ستوري/خاص/محجوب): يُحفظ ليُنهي العنصر
       فوراً عند دوره بدل إنشاء مهمة محكوم عليها بالفشل */
    if (e && e.definitive) item.previewError = e.message;
  }
}

function statusLabel(item) {
  return {
    waiting: "بالانتظار", running: "عم ينزّل", done: "جهز ✓",
    error: "فشل", canceled: "أُلغي",
  }[item.status] || item.status;
}
function renderQueue() {
  persistQueue();
  els.queueCard.hidden = !queue.length;
  const waiting = queue.some((i) => i.status === "waiting");
  if (els.resumeQueueBtn) els.resumeQueueBtn.hidden = !(waiting && !processing);
  if (els.clearQueueBtn) els.clearQueueBtn.hidden = !waiting;
  els.queueList.textContent = "";
  for (const item of queue) {
    const row = document.createElement("div");
    row.className = "queue-item";
    const pv = item.preview || {};
    if (pv.thumbnail) {
      const img = document.createElement("img");
      img.src = pv.thumbnail; img.alt = ""; img.loading = "lazy";
      img.addEventListener("error", () => img.remove());
      row.appendChild(img);
    }
    const body = document.createElement("div");
    body.className = "queue-body";
    const title = document.createElement("p");
    title.className = "queue-title"; title.dir = "auto";
    title.textContent = item.filename || pv.title || item.url;
    const meta = document.createElement("p");
    meta.className = "queue-meta";
    const u = validUrl(item.url);
    meta.textContent = [pv.platform || (u && platformName(u)) || "رابط عام",
      kindLabel(item.kind || pv.kind, item.count || pv.count,
        pv.image_count, pv.video_count)
        || QUALITY_LABELS[item.quality] || item.quality, statusLabel(item),
      item.status === "running" ? Math.round(item.progress) + "٪" : "",
      item.size ? fmtSize(item.size, false).replace("الحجم: ", "") : ""]
      .filter(Boolean).join(" • ");
    body.append(title, meta);
    if (item.status === "running" || item.status === "waiting") {
      const track = document.createElement("div");
      track.className = "progress-track";
      const bar = document.createElement("div");
      bar.className = "progress-bar";
      bar.style.width = Math.max(0, Math.min(100, item.progress || 0)) + "%";
      track.appendChild(bar);
      body.appendChild(track);
    }
    if (item.message && item.status !== "waiting") {
      const msg = document.createElement("p");
      msg.className = "queue-message";
      msg.textContent = item.message;
      body.appendChild(msg);
    }
    row.appendChild(body);

    const actions = document.createElement("div");
    actions.className = "queue-actions";
    if (item.status === "done" && item.jobId) {
      const a = document.createElement("a");
      a.className = "btn btn-main btn-small";
      a.href = "/api/jobs/" + encodeURIComponent(item.jobId) + "/file";
      a.setAttribute("download", item.filename || "");
      a.textContent = "تنزيل الملف ⬇";
      a.id = "fileBtn-" + item.uid;
      actions.appendChild(a);
    }
    if (item.status === "waiting") {
      const rm = document.createElement("button");
      rm.type = "button"; rm.className = "btn btn-ghost btn-small"; rm.textContent = "حذف";
      rm.addEventListener("click", () => {
        const i = queue.indexOf(item);
        if (i >= 0) queue.splice(i, 1);
        renderQueue();
      });
      actions.appendChild(rm);
    }
    if (item.status === "running") {
      const cancel = document.createElement("button");
      cancel.type = "button"; cancel.className = "btn btn-danger btn-small"; cancel.textContent = "إلغاء";
      cancel.addEventListener("click", () => {
        /* الإلغاء يعمل دائماً وفوراً محلياً: إيقاف الاستطلاع، إزالة
           العنصر من القائمة والتخزين، والقائمة تكمل للي بعده.
           إلغاء الخادم أفضل جهد فقط ولا يحجب الواجهة إن علق/لم يرد. */
        item.cancelRequested = true;
        item.localTerminal = true;
        item.status = "canceled";
        removeQueueItem(queue, item);
        renderQueue(); // يحفظ القائمة دون العنصر الملغي
        showNotice("تم إلغاء التحميل وإزالته من القائمة.");
        if (item.jobId) {
          apiJson("/api/jobs/" + encodeURIComponent(item.jobId) + "/cancel",
            { method: "POST" }).catch(() => { /* أفضل جهد فقط */ });
        }
      });
      actions.appendChild(cancel);
    }
    if (["done", "error", "canceled"].includes(item.status)) {
      const rm = document.createElement("button");
      rm.type = "button"; rm.className = "btn btn-ghost btn-small"; rm.textContent = "إخفاء";
      rm.addEventListener("click", () => {
        const i = queue.indexOf(item);
        if (i >= 0) queue.splice(i, 1);
        renderQueue();
      });
      actions.appendChild(rm);
    }
    row.appendChild(actions);
    els.queueList.appendChild(row);
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function runItem(item) {
  if (item.previewError) {
    /* رسالة حاسمة معروفة من المعاينة: تنتهي فوراً وتتقدم القائمة */
    item.status = "error"; item.message = item.previewError;
    renderQueue(); return;
  }
  item.status = "running";
  item.message = "عم نبلّش…";
  renderQueue();
  let id;
  try {
    const d = await postJson("/api/jobs", { url: item.url, quality: item.quality });
    if (!d.id) throw new Error("الخادم ما رجّع رقم مهمة، جرّب مرة تانية.");
    id = String(d.id);
    item.jobId = id;
  } catch (e) {
    item.status = "error"; item.message = e.message; renderQueue();
    return;
  }
  let pollFailures = 0;
  const pollStarted = Date.now();
  for (;;) {
    if (item.localTerminal) return; // أُلغي محلياً (المهمة غير موجودة)
    if (Date.now() - pollStarted > 12 * 60 * 1000) {
      item.status = "error";
      item.message = "طال التحميل أكثر من الحد المتوقع، فوقفنا هالمحاولة "
        + "بدل ما تضل معلقة. جرّب مرة تانية أو جودة أدنى.";
      renderQueue(); return;
    }
    let d;
    try {
      d = await apiJson("/api/jobs/" + encodeURIComponent(id));
      if (item.localTerminal) return; // أُلغي أثناء الطلب: لا سجل ولا رسائل
      pollFailures = 0;
    } catch (e) {
      if (item.localTerminal) return;
      pollFailures++;
      const decision = pollFailureDecision(e && e.status, pollFailures);
      if (decision.action === "fail") {
        item.status = item.cancelRequested ? "canceled" : "error";
        item.message = item.cancelRequested
          ? "تم إلغاء التحميل." : decision.message;
        renderQueue(); return;
      }
      item.message = decision.message;
      renderQueue();
      await sleep(Math.min(2000 + pollFailures * 500, 5000));
      continue;
    }
    const status = d.status || "running";
    item.progress = Number(d.progress) || 0;
    if (status === "done") {
      item.status = "done";
      item.progress = 100;
      item.filename = d.filename || null;
      item.size = d.size ?? null;
      item.kind = d.kind || (item.preview && item.preview.kind) || "video";
      item.count = d.count || (item.preview && item.preview.count) || 1;
      item.message = d.message || "جهز! اضغط زر التنزيل 👇";
      if (item.kind === "gallery") {
        item.message += " على آيفون: احفظ ZIP في «الملفات» وفكّ ضغطه هناك بنقرة.";
      } else if (item.kind === "image") {
        item.message += " على آيفون: افتح الصورة ثم المشاركة ← «حفظ الصورة» إن ظهرت.";
      }
      renderQueue();
      const pv = item.preview || {};
      addHistory({
        url: item.url, filename: item.filename, title: pv.title || null,
        thumbnail: pv.thumbnail || null,
        platform: pv.platform || platformName(validUrl(item.url) || new URL(item.url)),
        quality: item.quality, size: item.size, at: Date.now(),
        kind: item.kind, count: item.count,
      });
      notifyDone(item.filename);
      if (!item.autoTried) {
        item.autoTried = true;
        /* محاولة تنزيل تلقائي مرة؛ سفاري قد يحجبها فيبقى الزر اليدوي واضحاً */
        setTimeout(() => {
          const btn = $("fileBtn-" + item.uid);
          if (btn) { try { btn.click(); } catch { /* الزر اليدوي موجود */ } }
        }, 350);
      }
      return;
    }
    if (status === "error" || status === "canceled") {
      item.status = status;
      item.message = d.error || d.message || (status === "error" ? "ما زبط التحميل." : "أُلغي التحميل.");
      renderQueue();
      return;
    }
    item.message = d.message || (status === "queued" ? "بالانتظار على الخادم…" : "عم ينزّل الفيديو…");
    renderQueue();
    await sleep(1000);
  }
}
async function processQueue() {
  if (processing) return;
  processing = true;
  try {
    for (;;) {
      const next = queue.find((i) => i.status === "waiting");
      if (!next) break;
      await runItem(next); // فشل عنصر لا يوقف البقية
    }
  } finally {
    processing = false;
    renderQueue(); // إظهار «استئناف» إن بقي منتظر لسبب ما
  }
}
function restorePersistedQueue() {
  /* قرار: نستعيد المنتظر والمقاطَع كمنتظر ولا نبدأ من تلقاء أنفسنا؛
     المستخدم يكبس «استئناف القائمة». الجاري عند التحديث لا ندّعي اكتماله:
     مهمة الخادم قد تكون أكملت أو لا، والمتصفح فقدها، فتُعاد من الأول. */
  const saved = restoreQueueData(lsGet(LS.queue, []));
  for (const entry of saved) {
    const item = {
      uid: ++queueSeq, url: entry.url, quality: entry.quality,
      status: "waiting",
      message: entry.interrupted
        ? "انقطع عند تحديث الصفحة — اضغط «استئناف القائمة» ليعاد من الأول."
        : "استُعيد من جلستك السابقة — اضغط «استئناف القائمة» ليكمل.",
      progress: 0, jobId: null, filename: null, size: null,
      preview: null, autoTried: false,
    };
    queue.push(item);
    fetchPreviewFor(item);
  }
  if (saved.length) {
    showNotice("رجّعنا " + saved.length + " رابط من قائمة انتظارك السابقة — "
      + "اضغط «استئناف القائمة» وقت ما بدك، أو «مسح المنتظر» لحذفها.");
  }
  renderQueue();
}
if (els.resumeQueueBtn) {
  els.resumeQueueBtn.addEventListener("click", () => { showError(""); processQueue(); });
}
if (els.clearQueueBtn) {
  els.clearQueueBtn.addEventListener("click", () => {
    for (let i = queue.length - 1; i >= 0; i--) {
      if (queue[i].status === "waiting") queue.splice(i, 1);
    }
    renderQueue();
    showNotice("مسحنا روابط الانتظار المحفوظة.");
  });
}
/* الاستعادة قبل معالجة رابط المشاركة حتى لا تُدهس القائمة المحفوظة */
restorePersistedQueue();

function enqueueFromField(clearField) {
  showError(""); showNotice("");
  const urls = extractUrls(els.url.value);
  if (!urls.length) {
    showError("الصق رابط فيديو صحيح أولاً (يبدأ بـ https).");
    els.url.focus();
    return 0;
  }
  const added = enqueueUrls(urls, selectedQuality());
  if (added && clearField) {
    els.url.value = "";
    lastFilledByApp = "";
    onUrlChanged();
  }
  if (added > 1) showNotice("أُضيف " + added + " روابط إلى قائمة الانتظار، وبيتنفذوا واحداً تلو الآخر.");
  return added;
}
els.downloadBtn.addEventListener("click", () => enqueueFromField(true));
els.queueBtn.addEventListener("click", () => {
  if (enqueueFromField(true)) showNotice("أُضيف إلى قائمة الانتظار.");
});

/* ---------- هدف مشاركة الويب (أندرويد) ---------- */
(function handleShareTarget() {
  const params = new URLSearchParams(location.search);
  const shared = [params.get("url"), params.get("text"), params.get("title")]
    .filter(Boolean).join("\n");
  const found = extractUrl(shared);
  if (!found) return;
  history.replaceState(null, "", location.pathname);
  fillUrl(found, "");
  if (els.shareAutoToggle.checked) {
    showNotice("وصل الرابط من المشاركة وبلّش التحميل لحاله 🌙");
    enqueueFromField(true);
  } else {
    showNotice("وصل الرابط من المشاركة وجهزت المعاينة — اضغط «نزّلها الآن» وقت ما بدك.");
  }
})();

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

renderHistory();
refreshNotifyUi();

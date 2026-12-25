"use strict";
/* اختبارات منطق مساواة الويب: شرائح منصات، ترتيب، حد سجل، حفظ قائمة، مشاركة.
   تستخرج كتلة PURE من app.js نفسها وتقيّمها، فتختبر الكود الحقيقي لا نسخة منه.
   التشغيل: node tests/test_web_parity.js */
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");
const begin = src.indexOf("/*PURE-BEGIN");
const end = src.indexOf("/*PURE-END*/");
assert(begin >= 0 && end > begin, "PURE block not found in app.js");
const pure = src.slice(src.indexOf("*/", begin) + 2, end);
const api = new Function(pure + `
  return { PLATFORM_KEYS, PLATFORM_LABELS, historyPlatformKey,
           presentPlatformKeys, HISTORY_LIMIT, trimHistory,
           SORT_OPTIONS, normalizeSort, sortLabel,
           sortHistoryEntries, serializeQueue, restoreQueueData, shareAction,
           POLL_MAX_FAILURES, pollFailureDecision, removeQueueItem };
`)();

let passed = 0;
function check(name, fn) { fn(); passed++; console.log("PASS", name); }

/* شرائح: الموجود فعلياً فقط، بترتيب التطبيق */
check("chips present-only in app order", () => {
  const items = [
    { platform: "ريديت" }, { platform: "يوتيوب" }, { platform: "إنستغرام" },
    { platform: "يوتيوب" }, { platform: "بينترست" },
  ];
  assert.deepStrictEqual(api.presentPlatformKeys(items),
    ["youtube", "instagram", "pinterest", "reddit"]);
});
check("chips empty history", () => {
  assert.deepStrictEqual(api.presentPlatformKeys([]), []);
});
check("platform labels mirror app (x as إكس on web)", () => {
  assert.strictEqual(api.PLATFORM_LABELS.youtube, "يوتيوب");
  assert.strictEqual(api.PLATFORM_LABELS.x, "إكس");
  assert.strictEqual(api.PLATFORM_LABELS.other, "أخرى");
  assert.strictEqual(api.PLATFORM_KEYS.length, 24);
});

/* استنتاج منصة سجل قديم */
check("new platform chips labels and inference", () => {
  assert.strictEqual(api.PLATFORM_LABELS.bilibili, "بيليبيلي");
  assert.strictEqual(api.PLATFORM_LABELS.tumblr, "تمبلر");
  assert.strictEqual(api.PLATFORM_LABELS.ted, "TED");
  assert.strictEqual(api.PLATFORM_LABELS.linkedin, "لينكدإن");
  assert.strictEqual(api.PLATFORM_LABELS["9gag"], "9GAG");
  assert.strictEqual(api.PLATFORM_LABELS.imdb, "آي إم دي بي");
  assert.strictEqual(api.PLATFORM_LABELS.pexels, "بيكسلز");
  assert.strictEqual(api.PLATFORM_LABELS.unsplash, "أنسبلاش");
  assert.strictEqual(api.PLATFORM_LABELS.veoh, "فيوه");
  assert.strictEqual(api.historyPlatformKey({ platform: "بيليبيلي" }), "bilibili");
  assert.strictEqual(api.historyPlatformKey({ filename: "Tumblr-blog-1.mp4" }), "tumblr");
  assert.strictEqual(api.historyPlatformKey(
    { filename: "v.mp4", url: "https://b23.tv/AbC123" }), "bilibili");
  assert.strictEqual(api.historyPlatformKey(
    { filename: "v.mp4", url: "https://www.ted.com/talks/x" }), "ted");
  assert.deepStrictEqual(api.presentPlatformKeys(
    [{ platform: "9GAG" }, { platform: "بيليبيلي" }, { platform: "TED" }]),
    ["bilibili", "ted", "9gag"]);
});

check("old record inferred from filename prefix", () => {
  assert.strictEqual(api.historyPlatformKey({ filename: "Likee-AD3J9F.mp4" }), "likee");
  assert.strictEqual(api.historyPlatformKey({ filename: "Instagram-DhD3cIuEbri.zip" }), "instagram");
  assert.strictEqual(api.historyPlatformKey({ filename: "Snapchat-x.mp4" }), "snapchat");
});
check("old record inferred from saved url host", () => {
  assert.strictEqual(api.historyPlatformKey(
    { filename: "video.mp4", url: "https://pin.it/abc" }), "pinterest");
  assert.strictEqual(api.historyPlatformKey(
    { filename: "video.mp4", url: "https://www.reddit.com/r/x/comments/1/" }), "reddit");
});
check("unknown platform is other; stored label wins", () => {
  assert.strictEqual(api.historyPlatformKey({ filename: "movie.mp4" }), "other");
  assert.strictEqual(api.historyPlatformKey(
    { platform: "منصة غريبة", filename: "Likee-x.mp4" }), "other");
  assert.strictEqual(api.historyPlatformKey({ platform: "إكس" }), "x");
  assert.strictEqual(api.historyPlatformKey({ platform: "X" }), "x");
});

/* ترتيب: أربع طرق + حجم مجهول يغرق آخراً بالاتجاهين */
const entries = [
  { item: { at: 300, size: 50 }, idx: 0 },
  { item: { at: 100, size: 900 }, idx: 1 },
  { item: { at: 200, size: null }, idx: 2 },
  { item: { at: 400, size: 10 }, idx: 3 },
];
const order = (sort) => api.sortHistoryEntries(entries, sort).map((e) => e.idx);
check("sort newest/oldest", () => {
  assert.deepStrictEqual(order("newest"), [3, 0, 2, 1]);
  assert.deepStrictEqual(order("oldest"), [1, 2, 0, 3]);
});
check("sort largest/smallest, unknown size last both ways", () => {
  assert.deepStrictEqual(order("largest"), [1, 0, 3, 2]);
  assert.deepStrictEqual(order("smallest"), [3, 0, 1, 2]);
});
check("sort dropdown options map values to Arabic labels", () => {
  assert.deepStrictEqual(api.SORT_OPTIONS.map((o) => o.value),
    ["newest", "oldest", "largest", "smallest"]);
  assert.strictEqual(api.sortLabel("newest"), "الأحدث");
  assert.strictEqual(api.sortLabel("oldest"), "الأقدم");
  assert.strictEqual(api.sortLabel("largest"), "الأكبر حجماً");
  assert.strictEqual(api.sortLabel("smallest"), "الأصغر حجماً");
  assert.strictEqual(api.normalizeSort("largest"), "largest");
  assert.strictEqual(api.normalizeSort("bogus"), "newest");
  assert.strictEqual(api.normalizeSort(null), "newest");
  assert.strictEqual(api.sortLabel("bogus"), "الأحدث");
});
check("sort does not mutate input", () => {
  const before = entries.map((e) => e.idx);
  api.sortHistoryEntries(entries, "largest");
  assert.deepStrictEqual(entries.map((e) => e.idx), before);
});

/* حد السجل 200 والمفضلة محمية عند القلم */
check("history limit is 200", () => assert.strictEqual(api.HISTORY_LIMIT, 200));
check("trim evicts oldest non-favourite first", () => {
  const list = [
    { id: "new", favorite: false }, { id: "mid", favorite: false },
    { id: "old-fav", favorite: true }, { id: "oldest", favorite: false },
  ];
  assert.deepStrictEqual(api.trimHistory(list, 3).map((i) => i.id),
    ["new", "mid", "old-fav"]);
  assert.deepStrictEqual(api.trimHistory(list, 2).map((i) => i.id),
    ["new", "old-fav"]);
});
check("trim keeps all under limit (migration preserves)", () => {
  const list = Array.from({ length: 20 }, (_, i) => ({ id: i, favorite: i === 19 }));
  assert.strictEqual(api.trimHistory(list).length, 20);
});

/* حفظ قائمة الانتظار واستعادتها */
check("serialize keeps waiting+running only, running=interrupted", () => {
  const data = api.serializeQueue([
    { url: "https://youtu.be/a", quality: "720", status: "waiting" },
    { url: "https://youtu.be/b", quality: "mp3", status: "running" },
    { url: "https://youtu.be/c", quality: "best", status: "done" },
    { url: "https://youtu.be/d", quality: "best", status: "error" },
    { url: "https://youtu.be/e", quality: "best", status: "canceled" },
  ]);
  assert.deepStrictEqual(data, [
    { url: "https://youtu.be/a", quality: "720", interrupted: false },
    { url: "https://youtu.be/b", quality: "mp3", interrupted: true },
  ]);
});
check("restore validates urls and quality, keeps order", () => {
  const restored = api.restoreQueueData([
    { url: "https://www.instagram.com/p/X/", quality: "1080", interrupted: true },
    { url: "javascript:alert(1)", quality: "best" },
    { url: "not a url", quality: "best" },
    { url: "https://youtu.be/z", quality: "bogus" },
    null, "junk",
  ]);
  assert.deepStrictEqual(restored, [
    { url: "https://www.instagram.com/p/X/", quality: "1080", interrupted: true },
    { url: "https://youtu.be/z", quality: "best", interrupted: false },
  ]);
  assert.deepStrictEqual(api.restoreQueueData("junk"), []);
  assert.deepStrictEqual(api.restoreQueueData(null), []);
});

/* قرار المشاركة */
check("share action decision", () => {
  assert.strictEqual(api.shareAction({ hasShare: true, hasClipboard: true }), "share");
  assert.strictEqual(api.shareAction({ hasShare: false, hasClipboard: true }), "copy");
  assert.strictEqual(api.shareAction({ hasShare: false, hasClipboard: false }), "none");
  assert.strictEqual(api.shareAction(null), "none");
});

/* استطلاع حالة المهمة: لا تعليق للأبد (ستوري وائل 2026-12-20) */
check("poll 404 job-lost fails immediately, never retries", () => {
  const d = api.pollFailureDecision(404, 1);
  assert.strictEqual(d.action, "fail");
  assert.ok(d.message.includes("ما عادت موجودة"));
});
check("poll transient failures retry then fail at bound", () => {
  assert.strictEqual(api.pollFailureDecision(0, 1).action, "retry");
  assert.strictEqual(
    api.pollFailureDecision(502, api.POLL_MAX_FAILURES - 1).action, "retry");
  const d = api.pollFailureDecision(502, api.POLL_MAX_FAILURES);
  assert.strictEqual(d.action, "fail");
  assert.ok(d.message.includes("انقطع الاتصال"));
  assert.ok(api.POLL_MAX_FAILURES >= 5 && api.POLL_MAX_FAILURES <= 30);
});
check("failed queue item is not persisted or resurrected", () => {
  const data = api.serializeQueue([
    { url: "https://www.instagram.com/stories/x/1/", quality: "best",
      status: "error" },
    { url: "https://youtu.be/a", quality: "best", status: "waiting" },
  ]);
  assert.deepStrictEqual(data.map((i) => i.url), ["https://youtu.be/a"]);
});

check("cancel removes stuck item from queue and persistence", () => {
  const stuck = { url: "https://www.instagram.com/stories/x/1/",
                  quality: "best", status: "running" };
  const next = { url: "https://youtu.be/a", quality: "best",
                 status: "waiting" };
  const q = [stuck, next];
  assert.strictEqual(api.removeQueueItem(q, stuck), true);
  assert.deepStrictEqual(q, [next]); // القائمة تكمل للي بعده
  assert.deepStrictEqual(api.serializeQueue(q).map((i) => i.url),
    ["https://youtu.be/a"]); // لا يعود من التخزين بعد تحديث
  assert.strictEqual(api.removeQueueItem(q, stuck), false); // إلغاء مكرر آمن
});

console.log(`\n${passed} passed, 0 failed`);

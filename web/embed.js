/* AI Eval — загрузчик виджетов.
   <script src="https://HOST/embed.js" data-widget="report" data-token="SHARE_TOKEN"></script>
   <script src="https://HOST/embed.js" data-widget="check" data-pack="legal" data-theme="dark" data-lang="en"></script> */
(function () {
  var script = document.currentScript;
  if (!script) return;
  var origin = new URL(script.src).origin;
  var d = script.dataset;
  var path = d.widget === "check" ? "/embed/check" : "/embed/report/" + encodeURIComponent(d.token || "");
  var params = [];
  if (d.pack) params.push("pack=" + encodeURIComponent(d.pack));
  if (d.theme) params.push("theme=" + encodeURIComponent(d.theme));
  if (d.lang) params.push("lang=" + encodeURIComponent(d.lang));
  var frame = document.createElement("iframe");
  frame.src = origin + path + (params.length ? "?" + params.join("&") : "");
  frame.title = d.widget === "check" ? "AI Eval: проверка RAG" : "AI Eval: отчёт";
  frame.loading = "lazy";
  frame.style.cssText = "width:100%;min-width:280px;border:0;display:block;height:" + (d.widget === "check" ? 420 : 320) + "px";
  script.parentNode.insertBefore(frame, script.nextSibling);
  window.addEventListener("message", function (e) {
    if (e.origin !== origin || e.source !== frame.contentWindow) return;
    if (e.data && e.data.type === "aieval:height" && e.data.height > 0) frame.style.height = Math.ceil(e.data.height) + "px";
  });
})();

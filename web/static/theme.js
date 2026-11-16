// Тема применяется до первой отрисовки, чтобы страница не мигала.
(function () {
  var saved = null;
  try { saved = localStorage.getItem("aieval-theme"); } catch (e) {}
  var q = new URLSearchParams(location.search).get("theme");
  var dark = (q || saved) ? (q || saved) === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();

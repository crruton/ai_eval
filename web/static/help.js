// Справка: показывает руководство пользователя (Markdown) на языке интерфейса.
// Разметка разбирается здесь же — без внешних библиотек и без innerHTML.
import { h, clear, lang, tr, translateTree, langToggle, themeToggle } from "./ui.js";

translateTree();
document.getElementById("bar").append(h("a", { class: "btn sm", href: "/app" }, "Открыть приложение"), langToggle(), themeToggle());

function inline(text) {
  const out = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    if (t[0] === "`") out.push(h("code", {}, t.slice(1, -1)));
    else if (t[0] === "*") out.push(h("strong", {}, inline(t.slice(2, -2))));
    else { const [, label, href] = t.match(/\[([^\]]+)\]\(([^)]+)\)/); out.push(h("a", { href }, label)); }
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
const slug = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "");

function render(md) {
  const lines = md.split("\n"), blocks = [], toc = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    if (line.startsWith("```")) {
      const code = [];
      while (++i < lines.length && !lines[i].startsWith("```")) code.push(lines[i]);
      blocks.push(h("pre", { class: "code" }, code.join("\n")));
    } else if (/^#{1,3} /.test(line)) {
      const level = line.indexOf(" "), text = line.slice(level + 1), id = slug(text);
      blocks.push(h("h" + level, { id }, text));
      if (level === 2) toc.push([id, text]);
    } else if (line.startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(lines[i++].split("|").slice(1, -1).map((c) => c.trim()));
      i--;
      blocks.push(h("div", { class: "tablewrap card pad0" }, h("table", {},
        h("thead", {}, h("tr", {}, rows[0].map((c) => h("th", {}, inline(c))))),
        h("tbody", {}, rows.slice(2).map((r) => h("tr", {}, r.map((c) => h("td", {}, inline(c)))))))));
    } else if (/^(\d+\.|-) /.test(line)) {
      const ordered = /^\d/.test(line), items = [];
      while (i < lines.length && /^(\d+\.|-) /.test(lines[i])) items.push(lines[i++].replace(/^(\d+\.|-) /, ""));
      i--;
      blocks.push(h(ordered ? "ol" : "ul", {}, items.map((t) => h("li", {}, inline(t)))));
    } else if (line.startsWith("> ")) {
      blocks.push(h("div", { class: "note" }, inline(line.slice(2))));
    } else {
      const para = [line];
      while (i + 1 < lines.length && lines[i + 1].trim() && !/^(#|\||```|> |-( )|\d+\. )/.test(lines[i + 1])) para.push(lines[++i]);
      blocks.push(h("p", {}, inline(para.join(" "))));
    }
  }
  return { blocks, toc };
}

try {
  const resp = await fetch(`/static/help/guide.${lang}.md`);
  if (!resp.ok) throw new Error(String(resp.status));
  const { blocks, toc } = render(await resp.text());
  clear(document.getElementById("doc")).append(blocks);
  clear(document.getElementById("toc")).append(h("strong", {}, "Содержание"), toc.map(([id, text]) => h("a", { href: "#" + id }, text)));
  document.title = (blocks[0] && blocks[0].textContent) || document.title;
  if (location.hash) document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();
} catch (e) {
  clear(document.getElementById("doc")).append(h("div", { class: "note err" }, tr("Не получилось загрузить справку. Обновите страницу.")));
}

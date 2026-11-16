// Локализация интерфейса: русский — язык исходников, английский берётся из словаря en.js.
// Перевод применяется при создании DOM-узлов (см. ui.js), поэтому экраны пишутся один раз.
import { EN, PLURALS } from "./en.js";

export const LANGS = { ru: "Русский", en: "English" };
const KEY = "aieval-lang";

function detect() {
  const fromUrl = new URLSearchParams(location.search).get("lang");
  if (fromUrl && LANGS[fromUrl]) return fromUrl;
  try { const saved = localStorage.getItem(KEY); if (saved && LANGS[saved]) return saved; } catch (e) { /* приватный режим */ }
  return (navigator.language || "ru").toLowerCase().startsWith("ru") ? "ru" : "en";
}
export const lang = detect();
export const locale = lang === "ru" ? "ru-RU" : "en-GB";
document.documentElement.lang = lang;

export function setLang(next) {
  try { localStorage.setItem(KEY, next); } catch (e) { /* приватный режим */ }
  const url = new URL(location.href);
  url.searchParams.delete("lang");
  location.replace(url);
  if (url.href === location.href) location.reload();
}

const CYR = /[А-Яа-яЁё]/;
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const byLength = (a, b) => b[0].length - a[0].length;
// Ключи с {} — шаблоны; ключи с пробелом на краю — приставки и окончания составных строк.
const patterns = Object.entries(EN).filter(([k]) => k.includes("{}")).sort(byLength)
  .map(([k, v]) => [new RegExp("^" + esc(k).replace(/\\\{\\\}/g, "([\\s\\S]*?)") + "$"), v]);
const prefixes = Object.entries(EN).filter(([k]) => /\s$/.test(k) && !k.includes("{}")).sort(byLength);
const suffixes = Object.entries(EN).filter(([k]) => /^\s/.test(k) && !k.includes("{}")).sort(byLength);
const cache = new Map();

function lookup(s, depth) {
  if (Object.hasOwn(EN, s)) return EN[s];
  for (const [re, out] of patterns) {
    const m = s.match(re);
    if (m) { let i = 0; return out.replace(/\{\}/g, () => tr(m[++i] ?? "", depth + 1)); }
  }
  return null;
}

/** Перевод строки интерфейса. Незнакомые строки (данные пользователя, содержимое пакетов) возвращаются как есть. */
export function tr(s, depth = 0) {
  if (lang === "ru" || typeof s !== "string" || depth > 3 || !CYR.test(s)) return s;
  if (cache.has(s)) return cache.get(s);
  let out = lookup(s, depth);
  if (out === null) {
    const m = s.match(/^(\s*)([\s\S]*?)(\s*)$/);
    const core = m[2] === s ? null : lookup(m[2], depth);
    if (core !== null) out = m[1] + core + m[3];
  }
  if (out === null) {
    const p = prefixes.find(([k]) => s.startsWith(k) && s.length > k.length);
    if (p) out = p[1] + tr(s.slice(p[0].length), depth + 1);
  }
  if (out === null) {
    const x = suffixes.find(([k]) => s.endsWith(k) && s.length > k.length);
    if (x) out = tr(s.slice(0, -x[0].length), depth + 1) + x[1];
  }
  if (out === null) out = s;
  if (cache.size < 5000) cache.set(s, out);
  return out;
}

/** «3 кейса» / "3 cases". Ключ словаря — русская форма единственного числа. */
export function plural(n, one, few, many) {
  if (lang !== "ru") {
    const [single, other] = (PLURALS[one] || `${one}|${one}`).split("|");
    return `${n} ${n === 1 ? single : other}`;
  }
  const a = Math.abs(n) % 100, b = a % 10;
  return n + " " + (a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many);
}

/** Перевод статичной разметки (лендинг, оболочки страниц). */
export function translateTree(root = document.body) {
  if (lang === "ru") return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const n of nodes) {
    if (!CYR.test(n.nodeValue) || n.parentElement.closest("script, style")) continue;
    const flat = n.nodeValue.replace(/\s+/g, " ");
    const out = tr(flat);
    if (out !== flat) n.nodeValue = out;
  }
  for (const el of root.querySelectorAll("[aria-label], [title], [placeholder]"))
    for (const a of ["aria-label", "title", "placeholder"]) if (el.hasAttribute(a)) el.setAttribute(a, tr(el.getAttribute(a)));
  document.title = tr(document.title);
  const desc = document.querySelector('meta[name="description"]');
  if (desc) desc.content = tr(desc.content);
}

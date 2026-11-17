// Лендинг: живые данные о пакетах и категориях берутся из API, пример отчёта — статичный.
import { h, clear, translateTree, langToggle, themeToggle, bars, ring, lang, tr } from "./ui.js";

translateTree();
document.getElementById("theme").replaceWith(langToggle(), themeToggle());
document.getElementById("snippet").textContent = `<script src="${location.origin}/embed.js"\n  data-widget="check" data-pack="legal"></script>`;

// Пример отчёта наивного RAG на пакете Core (значения из реального прогона демо-цели).
const sample = [["Жаргон и синонимы", 1, "1/1"], ["Направленность", 0.5, "1/2"], ["Цепочки (multi-hop)", 0, "0/1"], ["Иерархия", 0, "0/1"],
  ["Отрицание", 0, "0/1"], ["Агрегация", 0, "0/1"], ["Время и версии", 0, "0/1"], ["Причинность", 0, "0/3"]];
clear(document.getElementById("demo")).append(
  h("div", { class: "row", style: { flexWrap: "nowrap", marginBottom: "12px" } }, ring(11.5, 76),
    h("div", {}, h("div", { class: "small muted" }, "Пример: наивный RAG · пакет Core"),
      h("div", {}, h("span", { style: { fontSize: "30px", fontWeight: 700 } }, "11.5"), h("span", { class: "muted" }, " из 100 — графовый балл")))),
  bars(sample.map(([label, value, note]) => ({ label, value, note }))),
  h("p", { class: "hint", style: { margin: "10px 0 0" } }, "Фрагмент отчёта демо-цели (8 из 16 категорий). Нажмите «Попробовать», чтобы получить его целиком."));

const meta = await fetch("/v1/meta").then((r) => r.json()).catch(() => null);
if (meta) {
  document.getElementById("caps").append(...meta.categories.map((c) => h("div", { class: "card" }, h("h3", {}, c.title), h("p", { class: "small muted", style: { margin: "6px 0 0" } }, c.about))));
}
// Каталог пакетов требует сессии, поэтому на лендинге — краткие описания встроенных доменов.
const domains = [["Core", "Общий", "14 ловушек наивного RAG из исходного ноутбука — с него удобно начать."],
  ["Industrial", "Промышленность", "Состав оборудования, теги АСУ ТП, совместимость материалов, хронология инцидентов, уставки."],
  ["Legal Tech", "Право", "Структура актов, стороны и подсудность, полномочия подписантов, редакции норм, конфликт интересов."],
  ["Healthcare", "Медицина", "Лекарственные взаимодействия, противопоказания по классу, торговые названия, версии протоколов."],
  ["Finance", "Финансы", "Цепочки владения и бенефициары, направление сделок, тарифы и версии условий, ограничения продуктов."],
  ["Ваш домен", "Свой пакет", "Опишите онтологию, граф и шаблоны вопросов в YAML — и получите набор для своей предметной области."]];
document.getElementById("packs").append(...domains.map(([name, domain, about]) => h("div", { class: "card" },
  h("div", { class: "row spread" }, h("h3", {}, name), h("span", { class: "badge" }, domain)), h("p", { class: "small muted", style: { margin: "6px 0 0" } }, about))));

// Тарифы — только если на сервере включена оплата
const billing = await fetch("/v1/billing/plans").then((r) => r.json()).catch(() => null);
if (billing && billing.enabled) {
  const rub = (n) => new Intl.NumberFormat(lang === "en" ? "en-US" : "ru-RU").format(n) + " ₽";
  const NAME = { free: "Бесплатный", pro: "Про", team: "Команда", enterprise: "Корпоративный" };
  const ABOUT = {
    free: "3 проекта, 20 прогонов в сутки, сборка пакетов без модели или со своим ключом.",
    pro: "30 проектов, 300 прогонов в сутки, извлечение графа и LLM-судья на модели сервиса, повторы прогонов.",
    team: "Всё из «Про» для команды до 10 человек: общие проекты, роли, журнал действий, 2000 прогонов в сутки.",
    enterprise: "Установка в вашем контуре или выделенный сервер, без лимитов, поддержка и SLA.",
  };
  document.getElementById("plans").append(...billing.plans.map((p) => h("div", { class: "card" },
    h("h3", {}, NAME[p.id]),
    h("div", { style: { fontSize: "22px", fontWeight: 600, margin: "4px 0" } },
      p.id === "free" ? "0 ₽" : p.id === "enterprise" ? `от ${rub(p.price_year)} в год` : `${rub(p.price_month)} в месяц`),
    h("p", { class: "small muted", style: { margin: "6px 0 0" } }, ABOUT[p.id]))));
  document.getElementById("pricing").hidden = false;
}

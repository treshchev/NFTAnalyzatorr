"use strict";

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const ru = (n, digits = 2) => Number(n ?? 0).toLocaleString("ru-RU", { maximumFractionDigits: digits });
const money = (cents) => cents == null ? "нет" : "$" + (cents / 100).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const clock = (t, seconds = true) => new Date(t * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", ...(seconds && { second: "2-digit" }) });
const KINDS = { listed: "Выставлен", price_changed: "Новая цена", sold: "Продан", delisted: "Снят" };

async function api(path, method = "GET", body) {
  const res = await fetch("/api/" + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Проверьте введённые данные");
  return data;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 5000);
}
const attempt = (fn) => async (...args) => {
  try { await fn(...args); } catch (e) { toast(e.message); }
};

// ---------- общие куски разметки ----------

const nft = (r, sub) => `<div class="nft">
  <img loading="lazy" alt="" src="https://nft.fragment.com/gift/${esc(r.slug.toLowerCase())}.small.jpg">
  <div><a href="https://t.me/nft/${encodeURIComponent(r.slug)}" target="_blank" rel="noopener">${esc(r.collection)} #${r.num}</a>
  <small>${esc(sub ?? r.model)}</small></div></div>`;

const emptyRow = (cols, text) => `<tr><td colspan="${cols}" class="empty">${text}</td></tr>`;

/** Таблица. Заголовок с «>» в начале выравнивается вправо. */
const table = (heads, rows, empty) => `<div class="scroll"><table>
  <thead><tr>${heads.map((h) => h[0] === ">" ? `<th class="num">${h.slice(1)}</th>` : `<th>${h}</th>`).join("")}</tr></thead>
  <tbody>${rows.join("") || emptyRow(heads.length, empty)}</tbody></table></div>`;

const tiles = (items) => items.map(([value, title]) => `<div><b>${value}</b><span>${title}</span></div>`).join("");

// ---------- графики ----------

document.addEventListener("pointermove", (e) => {
  const target = e.target.closest?.("[data-tip]");
  const tip = $("tip");
  tip.hidden = !target;
  if (!target) return;
  tip.textContent = target.dataset.tip;
  tip.style.left = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = e.clientY - tip.offsetHeight - 10 + "px";
});

function niceMax(v) {
  const p = 10 ** Math.floor(Math.log10(Math.max(v, 1)));
  return [1, 2, 4, 5, 10].map((k) => k * p).find((x) => x >= v);
}

const gridLines = (w, h, left, top, max, label) => [0, 0.5, 1].map((k) => {
  const y = top + h * (1 - k);
  return `<line class="grid" x1="${left}" x2="${w}" y1="${y}" y2="${y}"/><text x="${left - 8}" y="${y + 4}" text-anchor="end">${label(max * k)}</text>`;
}).join("");

function barChart(box, rows) {
  const W = 1100, H = 150, L = 48, T = 10;
  const step = (W - L) / rows.length;
  const max = niceMax(Math.max(...rows.map((r) => r.n)));
  const bars = rows.map((r, i) => {
    const h = r.n / max * H, x = L + i * step, w = step - 2, round = Math.min(4, h);
    const tip = `${clock(r.at, false)}: ${ru(r.n)}`;
    const bar = h && `<path class="mark" data-tip="${tip}" d="M${x + 1} ${T + H}v${-(h - round)}q0 ${-round} ${round} ${-round}h${w - 2 * round}q${round} 0 ${round} ${round}v${h - round}z"/>`;
    return `<rect class="hit" data-tip="${tip}" x="${x}" y="${T}" width="${step}" height="${H}"/>${bar || ""}`;
  }).join("");
  const labels = rows.map((r, i) => i % 10 ? "" : `<text x="${L + i * step}" y="${T + H + 18}">${clock(r.at, false)}</text>`).join("");
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H + 36}" role="img" aria-label="Событий в минуту">${gridLines(W, H, L, T, max, ru)}${bars}${labels}</svg>`;
}

function salesChart(sales) {
  if (sales.length < 2) return `<p class="empty">Продаж пока мало для графика.</p>`;
  const W = 1100, H = 190, L = 64, T = 10;
  const times = sales.map((s) => s.at), t0 = Math.min(...times), t1 = Math.max(...times, t0 + 1);
  const max = niceMax(Math.max(...sales.map((s) => s.price_cents)) / 100) * 100;
  const dots = sales.map((s) => {
    const x = L + 10 + (s.at - t0) / (t1 - t0) * (W - L - 20), y = T + H * (1 - s.price_cents / max);
    const tip = [money(s.price_cents), s.market, s.model, clock(s.at)].filter(Boolean).join(", ");
    return `<circle class="dot" r="6" cx="${x}" cy="${y}" data-tip="${esc(tip)}"/>`;
  }).join("");
  return `<div class="chart"><svg viewBox="0 0 ${W} ${H + 36}" role="img" aria-label="Цены продаж">
    ${gridLines(W, H, L, T, max, (v) => "$" + ru(v / 100))}${dots}
    <text x="${L}" y="${T + H + 20}">${clock(t0, false)}</text>
    <text x="${W}" y="${T + H + 20}" text-anchor="end">${clock(t1, false)}</text></svg></div>`;
}

// ---------- сделки ----------

async function loadDeals() {
  const f = $("deal-filters").elements;
  const params = new URLSearchParams({ min_lots: f.lots.value || 1, min_sales: f.sales.value || 0, sort: f.sort.value });
  if (f.price.value) params.set("max_price", Math.round(f.price.value * 100));
  const [stats, deals] = await Promise.all([api("overview"), api("deals?" + params)]);
  showStatus(stats);
  $("stats").innerHTML = tiles([
    [ru(stats.active_lots), "активных лотов"], [ru(stats.events), "событий за час"],
    [ru(stats.sales), "продаж за час"], [money(stats.volume_cents), "объём продаж за час"],
  ]);
  $("deal-rows").innerHTML = deals.map((d) => `<tr>
    <td>${nft(d)}</td>
    <td>${money(d.buy_cents)}<small>${esc(d.buy_market)}</small></td>
    <td>${money(d.sell_cents)}<small>${esc(d.sell_market)}</small></td>
    <td class="num good"><b>+${money(d.profit_cents)}</b><small>+${ru(d.roi_percent, 1)}%</small></td>
    <td class="num">${ru(d.sales)}</td>
    <td class="num"><button data-buy="${d.lot_id}">Купить виртуально</button></td></tr>`).join("")
    || emptyRow(6, "Подходящих сделок пока нет. Уменьшите требования к лотам и продажам или подождите, пока накопятся данные.");
}

function showStatus(s) {
  $("status").textContent = s.mode === "demo" ? "Демо: запись рынка"
    : s.connected ? "Данные в реальном времени" : "Нет связи с рынком";
}

$("deal-filters").addEventListener("input", attempt(loadDeals));
$("deal-filters").addEventListener("submit", (e) => e.preventDefault());

// ---------- лента ----------

let feedKind = "";
const feedRow = (e, fresh) => `<tr class="${fresh ? "fresh" : ""}"><td>${nft(e)}</td><td>${KINDS[e.kind]}</td><td>${esc(e.market)}</td>
  <td class="num">${e.price_cents == null ? "" : money(e.price_cents)}</td><td class="num">${clock(e.at)}</td></tr>`;

async function loadFeed() {
  const [rows, activity] = await Promise.all([api("feed?kind=" + feedKind), api("activity")]);
  $("feed-rows").innerHTML = rows.map((e) => feedRow(e)).join("") || emptyRow(5, "Событий пока нет.");
  barChart($("activity"), activity);
}

$("feed-kinds").addEventListener("click", attempt(async (e) => {
  if (e.target.dataset.kind === undefined) return;
  feedKind = e.target.dataset.kind;
  for (const b of $("feed-kinds").children) b.setAttribute("aria-pressed", b === e.target);
  await loadFeed();
}));

function pushFeed(events) {
  const rows = events.filter((e) => !feedKind || e.kind === feedKind);
  if (!rows.length) return;
  const body = $("feed-rows");
  body.querySelector(".empty")?.closest("tr").remove();
  body.insertAdjacentHTML("afterbegin", rows.map((e) => feedRow(e, true)).join(""));
  while (body.children.length > 60) body.lastElementChild.remove();
}

// ---------- коллекции ----------

async function loadCollections(id) {
  $("collection-list").hidden = Boolean(id);
  $("collection-page").hidden = !id;
  if (id) return loadCollection(id);
  const rows = await api("collections?search=" + encodeURIComponent($("search").value));
  $("collection-rows").innerHTML = rows.map((c) => `<tr><td><a href="#collections/${c.id}">${esc(c.name)}</a></td>
    <td class="num">${money(c.floor_cents)}</td><td class="num">${money(c.median_cents)}</td><td class="num">${ru(c.sales)}</td>
    <td class="num">${ru(c.lots)}</td><td class="num">${c.markets}</td></tr>`).join("") || emptyRow(6, "Ничего не найдено.");
}
$("search").addEventListener("input", attempt(() => loadCollections()));

async function loadCollection(id) {
  const [c, me] = await Promise.all([api("collections/" + Number(id)), api("me")]);
  const watched = me.watchlist.some((w) => w.id === c.id);
  const suggested = c.markets.length ? (c.markets[0].floor_cents / 100).toFixed(2) : "";
  $("collection-page").innerHTML = `
    <p><a href="#collections">Все коллекции</a></p>
    <h1>${esc(c.name)}</h1>
    <div class="row"><button data-watch="${c.id}" data-on="${watched}">${watched ? "Убрать из избранного" : "В избранное"}</button></div>
    <form class="filters" id="alert-form">
      <label>Сообщить, если появится не дороже, $<input name="price" type="number" min="0.01" step="0.01" required value="${suggested}"></label>
      <label>&nbsp;<button class="primary">Создать алерт</button></label>
    </form>
    <h2>Цены по площадкам</h2>
    ${table(["Площадка", ">Минимум", ">Лотов", ">Комиссия", ">Получите при продаже"], c.markets.map((m) => `<tr><td>${esc(m.market)}</td>
      <td class="num">${money(m.floor_cents)}</td><td class="num">${ru(m.lots)}</td><td class="num">${ru(m.fee_percent)}%</td><td class="num">${money(m.net_cents)}</td></tr>`), "Активных лотов нет.")}
    <h2>Продажи</h2>
    ${salesChart(c.sales)}
    <h2>Самые доступные модели</h2>
    ${table(["Модель", ">Редкость", ">Лотов", ">Минимум"], c.models.map((m) => `<tr><td>${esc(m.name)}</td>
      <td class="num">${m.rarity_permille == null ? "" : ru(m.rarity_permille / 10, 1) + "%"}</td><td class="num">${ru(m.lots)}</td><td class="num">${money(m.floor_cents)}</td></tr>`), "Активных лотов нет.")}`;
  $("alert-form").addEventListener("submit", attempt(async (e) => {
    e.preventDefault();
    await api("alerts", "POST", { collection_id: c.id, max_price_cents: Math.round(e.target.elements.price.value * 100) });
    toast("Алерт создан. Сработавшие лоты появятся в портфеле.");
  }));
}

// ---------- портфель ----------

async function loadPortfolio() {
  const me = await api("me");
  const open = me.positions.filter((p) => !p.sold_at), closed = me.positions.filter((p) => p.sold_at);
  const result = closed.reduce((sum, p) => sum + p.sell_cents - p.buy_cents, 0);
  const signed = (v) => `${v < 0 ? "−" : "+"}${money(Math.abs(v))}`;
  const diff = (v) => `<td class="num ${v < 0 ? "bad" : "good"}"><b>${signed(v)}</b></td>`;

  const openRows = open.map((p) => `<tr><td>${nft(p, p.buy_market)}</td><td class="num">${money(p.buy_cents)}</td><td class="num">${money(p.now_cents)}</td>
    ${p.now_cents == null ? "<td></td>" : diff(p.now_cents - p.buy_cents)}
    <td class="num"><button data-sell="${p.id}" ${p.now_cents == null ? "disabled" : ""}>Продать</button></td></tr>`);
  const closedRows = closed.map((p) => `<tr><td>${nft(p, `${p.buy_market} → ${p.sell_market}`)}</td><td class="num">${money(p.buy_cents)}</td>
    <td class="num">${money(p.sell_cents)}</td>${diff(p.sell_cents - p.buy_cents)}</tr>`);
  const watchRows = me.watchlist.map((w) => `<tr><td><a href="#collections/${w.id}">${esc(w.name)}</a></td><td class="num">${money(w.floor_cents)}</td>
    <td class="num"><button data-watch="${w.id}" data-on="true">Убрать</button></td></tr>`);
  const alertRows = me.alerts.map((a) => `<tr><td>${esc(a.collection)}<small>до ${money(a.max_price_cents)}, сработал: ${ru(a.hits)}</small></td>
    <td class="num"><button data-alert="${a.id}" data-active="${a.is_active}">${a.is_active ? "Выключить" : "Включить"}</button>
    <button data-alert-delete="${a.id}">Удалить</button></td></tr>`);
  const hitRows = me.notifications.map((n) => `<tr><td>${nft(n, n.market)}</td><td class="num">${money(n.price_cents)}</td><td class="num">${clock(n.created_at)}</td></tr>`);

  $("portfolio-body").innerHTML = `
    <div class="stats">${tiles([[money(me.balance_cents), "свободно"], [open.length, "NFT куплено"], [result ? signed(result) : money(0), "результат закрытых сделок"]])}</div>
    <h2>Куплено</h2>
    ${table(["NFT", ">Покупка", ">Сейчас за него дадут", ">Разница", ""], openRows, `Пока пусто. Выберите лот на странице <a href="#deals">Сделки</a>.`)}
    ${closedRows.length ? `<h2>Закрытые сделки</h2>${table(["NFT", ">Покупка", ">Продажа", ">Результат"], closedRows)}` : ""}
    <div class="columns">
      <div><h2>Избранные коллекции</h2>${table(["Коллекция", ">Минимум", ""], watchRows, "Добавьте коллекцию с её страницы.")}</div>
      <div><h2>Алерты</h2>${table(["Условие", ""], alertRows, "Создайте алерт на странице коллекции.")}</div>
    </div>
    ${hitRows.length ? `<h2>Сработавшие алерты</h2>${table(["NFT", ">Цена", ">Время"], hitRows)}` : ""}
    <div class="row" style="margin-top:40px"><button id="reset">Начать заново</button><span class="note">Удалит портфель, избранное и алерты.</span></div>`;
}

document.addEventListener("click", attempt(async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.buy) {
    const r = await api(`lots/${d.buy}/buy`, "POST");
    toast(`Куплено за ${money(r.price_cents)}. NFT в портфеле.`);
  } else if (d.sell) {
    const r = await api(`positions/${d.sell}/sell`, "POST");
    toast(`Продано на ${r.market}, получено ${money(r.net_cents)}.`);
  } else if (d.watch) {
    await api("watchlist/" + d.watch, d.on === "true" ? "DELETE" : "PUT");
  } else if (d.alert) {
    await api("alerts/" + d.alert, "PATCH", { active: d.active !== "1" });
  } else if (d.alertDelete) {
    await api("alerts/" + d.alertDelete, "DELETE");
  } else if (b.id === "reset") {
    if (!confirm("Удалить портфель, избранное и алерты?")) return;
    await api("me", "DELETE");
  } else return;
  await route();
}));

// ---------- база данных: консоль ----------

const PRESETS = {
  "Лучшие сделки": `SELECT collection, model, buy_market, buy_cents / 100.0 AS buy_usd,
       sell_market, profit_cents / 100.0 AS profit_usd, roi_percent
FROM v_deals
WHERE sales >= 3
ORDER BY profit_cents DESC
LIMIT 10;`,
  "JOIN": `SELECT g.slug, c.name AS collection, mo.name AS model, m.name AS market, l.price_cents / 100.0 AS usd
FROM lots l
JOIN gifts g        ON g.id = l.gift_id
JOIN collections c  ON c.id = g.collection_id
JOIN markets m      ON m.id = l.market_id
LEFT JOIN models mo ON mo.id = g.model_id
WHERE l.status = 'active'
ORDER BY l.price_cents DESC
LIMIT 15;`,
  "GROUP BY и HAVING": `SELECT c.name, COUNT(*) AS sales,
       ROUND(AVG(e.price_cents) / 100, 2) AS avg_usd,
       MIN(e.price_cents) / 100.0 AS min_usd, MAX(e.price_cents) / 100.0 AS max_usd
FROM events e
JOIN gifts g       ON g.id = e.gift_id
JOIN collections c ON c.id = g.collection_id
WHERE e.kind = 'sold'
GROUP BY c.id
HAVING COUNT(*) >= 2
ORDER BY sales DESC;`,
  "Оконная функция": `-- Три самых дешёвых лота на каждой площадке
SELECT * FROM (
    SELECT m.name AS market, g.slug, l.price_cents / 100.0 AS usd,
           ROW_NUMBER() OVER (PARTITION BY l.market_id ORDER BY l.price_cents) AS place
    FROM lots l
    JOIN gifts g   ON g.id = l.gift_id
    JOIN markets m ON m.id = l.market_id
    WHERE l.status = 'active'
)
WHERE place <= 3;`,
  "Подзапрос": `-- Лоты хотя бы вдвое дешевле средней цены своей коллекции
SELECT g.slug, l.price_cents / 100.0 AS usd, ROUND(a.avg_cents / 100, 2) AS avg_usd
FROM lots l
JOIN gifts g ON g.id = l.gift_id
JOIN (
    SELECT g2.collection_id, AVG(l2.price_cents) AS avg_cents
    FROM lots l2
    JOIN gifts g2 ON g2.id = l2.gift_id
    WHERE l2.status = 'active'
    GROUP BY g2.collection_id
) a ON a.collection_id = g.collection_id
WHERE l.status = 'active' AND l.price_cents * 2 < a.avg_cents
LIMIT 20;`,
  "Статистика площадок": `SELECT m.name,
       COUNT(*) FILTER (WHERE e.kind = 'listed') AS listed,
       COUNT(*) FILTER (WHERE e.kind = 'sold')   AS sold,
       ROUND(SUM(e.price_cents) FILTER (WHERE e.kind = 'sold') / 100.0, 2) AS volume_usd
FROM markets m
LEFT JOIN events e ON e.market_id = m.id
GROUP BY m.id
ORDER BY sold DESC;`,
  "Попробовать удалить": "DELETE FROM events;",
};
$("presets").innerHTML = Object.keys(PRESETS).map((k) => `<button type="button">${k}</button>`).join("");
$("sql").value = PRESETS["Лучшие сделки"];
$("presets").addEventListener("click", (e) => {
  const sql = PRESETS[e.target.textContent];
  if (!sql) return;
  $("sql").value = sql;
  runSql(sql);
});

const cell = (v) => v === null ? `<span class="note">NULL</span>` : esc(v);
const resultTable = (r) => `<table><thead><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
  <tbody>${r.rows.map((row) => `<tr>${row.map((v) => `<td>${cell(v)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;

async function runSql(sql) {
  $("console-info").textContent = "Выполняется…";
  try {
    const r = await api("db/query", "POST", { sql });
    $("console-info").textContent = `Строк: ${r.truncated ? "первые " : ""}${r.rows.length}, время: ${ru(r.ms)} мс`;
    $("console-result").innerHTML = resultTable(r);
  } catch (e) {
    $("console-info").textContent = "";
    $("console-result").innerHTML = `<p class="bad">${esc(e.message)}</p>`;
  }
}
$("console").addEventListener("submit", (e) => { e.preventDefault(); runSql($("sql").value); });
$("explain").addEventListener("click", () => {
  runSql("EXPLAIN QUERY PLAN " + $("sql").value.replace(/^\s*EXPLAIN QUERY PLAN\s+/i, ""));
});

// ---------- база данных: схема ----------

const PLACES = { // столбец и отступ сверху
  collections: [0, 0], models: [0, 130], markets: [0, 290], audit_log: [0, 450],
  gifts: [1, 120],
  lots: [2, 0], events: [2, 170], positions: [2, 340],
  watchlist: [3, 0], alerts: [3, 125], notifications: [3, 290], users: [3, 460],
};
const ENTITY_WIDTH = 200, COLUMN_STEP = 305;

function drawLinks(tables, boxes) {
  const middle = (b) => b.offsetTop + b.offsetHeight / 2;
  return tables.flatMap((t) => t.links.map((link) => {
    const a = boxes[t.name], b = boxes[link.target];
    if (!a || !b) return "";
    const ya = middle(a), yb = middle(b);
    let d;
    if (a.offsetLeft === b.offsetLeft) { // одна колонка: дуга сбоку, у последней слева
      const last = a.offsetLeft === 3 * COLUMN_STEP;
      const x = a.offsetLeft + (last ? 0 : ENTITY_WIDTH), bend = last ? -40 : 40;
      d = `M${x} ${ya}C${x + bend} ${ya} ${x + bend} ${yb} ${x} ${yb}`;
    } else {
      const right = a.offsetLeft < b.offsetLeft, bend = right ? 52 : -52;
      const x1 = a.offsetLeft + (right ? ENTITY_WIDTH : 0), x2 = b.offsetLeft + (right ? 0 : ENTITY_WIDTH);
      d = `M${x1} ${ya}C${x1 + bend} ${ya} ${x2 - bend} ${yb} ${x2} ${yb}`;
    }
    return `<path data-a="${t.name}" data-b="${link.target}" d="${d}"/>`;
  })).join("");
}

async function loadDatabase() {
  const schema = await api("db/schema");
  const er = $("er");
  er.innerHTML = `<svg aria-hidden="true"></svg>` + schema.tables.filter((t) => PLACES[t.name]).map((t) => {
    const [column, top] = PLACES[t.name];
    return `<button class="entity" data-table="${t.name}" style="left:${column * COLUMN_STEP}px;top:${top}px">
      <b>${t.name}<span>${ru(t.rows)}</span></b><small>${t.columns.map((c) => c.name).join(", ")}</small></button>`;
  }).join("");
  const boxes = Object.fromEntries([...er.querySelectorAll(".entity")].map((b) => [b.dataset.table, b]));
  er.querySelector("svg").innerHTML = drawLinks(schema.tables, boxes);

  const highlight = (name) => {
    for (const b of Object.values(boxes)) b.classList.toggle("on", b.dataset.table === name);
    for (const p of er.querySelectorAll("path")) {
      const on = p.dataset.a === name || p.dataset.b === name;
      p.classList.toggle("on", on);
      if (on) [p.dataset.a, p.dataset.b].forEach((n) => boxes[n].classList.add("on"));
    }
  };
  for (const [name, box] of Object.entries(boxes)) {
    box.onmouseenter = box.onfocus = () => highlight(name);
    box.onmouseleave = box.onblur = () => highlight("");
    box.onclick = attempt(async () => {
      const t = schema.tables.find((x) => x.name === name);
      const key = t.columns.find((c) => c.pk).name;
      const data = await api("db/query", "POST", { sql: `SELECT * FROM ${name} ORDER BY ${key} DESC LIMIT 5` });
      $("table-info").innerHTML = `<h2>${name}</h2><pre>${esc(t.sql)}</pre><div class="scroll">${resultTable(data)}</div>`;
      $("table-info").scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  }

  const types = { index: "индекс", trigger: "триггер", view: "представление" };
  $("objects").innerHTML = schema.objects.map((o) => `<details><summary>${o.name}
    <span>${types[o.type]}${o.type === "view" ? "" : ", " + o.parent}</span></summary><pre>${esc(o.sql)}</pre></details>`).join("");
  await loadAudit();
}

async function loadAudit() {
  const rows = await api("db/audit");
  $("audit").innerHTML = rows.length
    ? `<table><tbody>${rows.map((a) => `<tr><td>${clock(a.at)}</td><td><code>${a.action}</code> ${a.table_name}</td><td>${esc(a.details)}</td></tr>`).join("")}</tbody></table>`
    : `<p class="empty">Добавьте коллекцию в избранное, и запись появится здесь.</p>`;
}

$("benchmark").addEventListener("click", attempt(async () => {
  const [off, on] = await api("db/benchmark", "POST");
  const times = off.ms / Math.max(on.ms, 0.001);
  $("benchmark-result").innerHTML = [off, on].map((r) => `<p><b>${r.title}: ${ru(r.ms, 3)} мс</b></p><pre>${esc(r.sql)}\n${esc(r.plan.join("\n"))}</pre>`).join("")
    + (times >= 1.5 ? `<p>С индексом быстрее в ${ru(times, 1)} раза: база идёт сразу к нужным строкам, а не читает всю таблицу.</p>`
      : "<p>Разница пока мала: в таблице немного строк.</p>");
}));

// ---------- база данных: журнал ----------

let paused = false;
const WRITE = /^\s*(INSERT|UPDATE|DELETE|BEGIN|COMMIT|ROLLBACK)/i;
$("pause").addEventListener("click", () => {
  paused = !paused;
  $("pause").textContent = paused ? "Продолжить" : "Пауза";
});
$("only-writes").addEventListener("change", () => { $("journal").innerHTML = ""; });

function pushJournal(queries) {
  if (paused) return;
  const rows = queries.filter((q) => WRITE.test(q.sql) || !$("only-writes").checked);
  // Свежие пачки сверху, а внутри пачки порядок выполнения: BEGIN, запросы, COMMIT.
  $("journal").insertAdjacentHTML("afterbegin", rows.map((q) => `<div class="${WRITE.test(q.sql) ? "write" : ""}">
    <span>${q.source}</span><code>${esc(q.sql.replace(/\s+/g, " "))}</code>
    <span>${q.times > 1 ? `×${q.times}, ` : ""}${ru(q.ms)} мс</span></div>`).join(""));
  while ($("journal").children.length > 120) $("journal").lastElementChild.remove();
}

// ---------- навигация и обновление ----------

const PAGES = { deals: loadDeals, feed: loadFeed, collections: loadCollections, portfolio: loadPortfolio, database: loadDatabase };
const current = () => {
  const [page, id] = location.hash.slice(1).split("/");
  return PAGES[page] ? [page, id] : ["deals"];
};
const route = attempt(async () => {
  const [page, id] = current();
  for (const s of document.querySelectorAll("main > section")) s.hidden = s.id !== page;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === "#" + page) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  await PAGES[page](id);
});
// Имена секций совпадают с якорями, поэтому прокрутку браузера к секции отменяем.
addEventListener("hashchange", () => { scrollTo(0, 0); route(); });

const stream = new EventSource("/api/stream");
stream.onmessage = (m) => {
  const data = JSON.parse(m.data), [page] = current();
  if (page === "feed" && data.events.length) pushFeed(data.events);
  if (page === "database") pushJournal(data.queries);
};
stream.onerror = () => { $("status").textContent = "Переподключение…"; };

setInterval(async () => {
  if (document.hidden) return;
  const [page] = current();
  try {
    if (page === "deals") return await loadDeals();
    if (page === "feed") barChart($("activity"), await api("activity"));
    if (page === "database") await loadAudit();
    showStatus(await api("overview"));
  } catch {
    $("status").textContent = "Нет связи с сервером";
  }
}, 6000);

route();
api("overview").then(showStatus, () => {});

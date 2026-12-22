"use strict";

const MAX_LEVEL = 30;      // Dota Plus hero level
const RANKS = ["", "Herald", "Guardian", "Crusader", "Archon", "Legend", "Ancient", "Divine", "Immortal"];
const PHASES = { idle: "Ожидание матча", draft: "Драфт", ingame: "Идёт игра", post: "Матч окончен" };

let state = null;          // /api/state
let heroes = {};           // id -> {id, name, img}
let heroList = [];
let view = "auto";         // auto | home
let renderedKey = "";      // avoid redrawing the main area while the user types
let drawerId = null;
const drafts = {};         // unsent note text per account id

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), 2500);
}

function rank(rt) {
  if (!rt) return "";
  const medal = RANKS[Math.floor(rt / 10)] || "";
  const star = rt % 10;
  return medal + (star && medal !== "Immortal" ? " " + star : "");
}

function ago(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + " мин назад";
  if (s < 86400) return Math.round(s / 3600) + " ч назад";
  if (s < 86400 * 30) return Math.round(s / 86400) + " дн назад";
  return new Date(ts * 1000).toLocaleDateString("ru-RU");
}

function heroImg(id, cls = "hero") {
  const h = heroes[id];
  return h && h.img ? `<img class="${cls}" src="${esc(h.img)}" alt="${esc(h.name)}" title="${esc(h.name)}">`
                    : `<span class="${cls}"></span>`;
}
const heroName = (id) => (heroes[id] ? heroes[id].name : `герой #${id}`);

function attDot(a) {
  return `<span class="att ${a > 0 ? "good" : a < 0 ? "bad" : ""}" title="${a > 0 ? "хороший" : a < 0 ? "избегать" : "нейтрально"}"></span>`;
}

function encBadge(e) {
  if (!e || !e.total) return `<span class="badge">впервые</span>`;
  return `<span class="badge" title="с тобой ${e.with} (побед ${e.won_with}), против ${e.against} (побед ${e.won_against})">встречались ${e.total}: ${e.with} в команде, ${e.against} против</span>`;
}

function tierChips(tiers) {
  return (tiers || []).map((t) => `<span class="tierchip" title="уровень Dota+"><span class="tier">${t.tier}</span>${esc(heroName(t.hero_id))}</span>`).join("");
}

// Dota Plus hero level: saved on change, empty removes it
function levelInput(acc, heroId, current) {
  return `<input type="number" class="lvl" min="1" max="${MAX_LEVEL}" placeholder="ур." value="${current ?? ""}"
    data-acc="${acc}" data-hero="${heroId}" title="уровень Dota+ на ${esc(heroName(heroId))} (1–${MAX_LEVEL})">`;
}

const delPlayerBtn = (acc) => `<button class="del ghost delplayer" data-delplayer="${acc}" title="удалить игрока">✕</button>`;

function attButtons(acc, a) {
  return `<span class="attbtns" data-acc="${acc}">
    <button class="good ${a > 0 ? "on" : ""}" data-att="1" title="хороший игрок">👍</button>
    <button class="bad ${a < 0 ? "on" : ""}" data-att="-1" title="избегать">👎</button></span>`;
}

function playerRow(p, extra = "") {
  return `<div class="row" data-open="${p.account_id}">
    ${p.avatar ? `<img class="avatar" src="${esc(p.avatar)}">` : `<span class="avatar"></span>`}
    ${p.attitude !== undefined ? attDot(p.attitude) : ""}
    <div class="grow">
      <div class="ellipsis"><span class="name">${esc(p.name || "#" + p.account_id)}</span>
        ${p.rank_tier ? `<span class="dim small"> · ${rank(p.rank_tier)}</span>` : ""}
        ${p.notes_count ? `<span class="dim small"> · заметок: ${p.notes_count}</span>` : ""}</div>
      ${p.last_note ? `<div class="dim small ellipsis">${esc(p.last_note.text)}</div>` : ""}
      ${p.tiers && p.tiers.length ? `<div>${tierChips(p.tiers.slice(0, 6))}</div>` : ""}
    </div>
    ${p.encounters ? encBadge(p.encounters) : ""}${extra}
  </div>`;
}

// ---------- state polling ----------

async function poll() {
  try {
    const s = await api("/api/state");
    const changed = !state || s.version !== state.version;
    state = s;
    if (changed) await render();
  } catch (e) {
    $("#phase").textContent = "сервер не отвечает";
  }
  setTimeout(poll, 2000);
}

async function render() {
  const ph = $("#phase");
  ph.className = "phase " + state.phase;
  ph.textContent = PHASES[state.phase] || state.phase;
  if (!state.gsi_seen) ph.title = "От Dota ещё не было данных — проверь параметр запуска -gamestateintegration";

  const mode = view === "home" ? "home" : state.phase;
  if (mode === "post" && state.view_match) return renderPost();
  if (mode === "draft" || mode === "ingame") return renderDraft();
  return renderHome();
}

function setMain(key, html) {
  if (key === renderedKey) return false;
  renderedKey = key;
  $("#main").innerHTML = html;
  return true;
}

// ---------- screens ----------

async function renderHome() {
  const data = await api("/api/home");
  const key = "home:" + JSON.stringify(data);
  const players = data.players.map((p) => playerRow(p, delPlayerBtn(p.account_id))).join("") || `<div class="empty">Пока никого. Заметки появятся после первого матча.</div>`;
  const matches = data.matches.map((m) => {
    const won = m.radiant_win === null || m.my_radiant === null ? "" : (m.radiant_win == m.my_radiant ? "победа" : "поражение");
    const st = { live: "идёт", ended: "ждём OpenDota", ready: "", notfound: "нет в OpenDota" }[m.status] || m.status;
    return `<div class="row" data-match="${m.match_id}">
      <div class="grow"><span class="name">${m.match_id}</span> <span class="dim small">${ago(m.ended_at || m.started_at)}</span></div>
      <span class="badge">${esc(won || st)}</span></div>`;
  }).join("") || `<div class="empty">Матчей пока нет.</div>`;
  setMain(key, `
    ${!state.gsi_seen ? `<div class="banner">От Dota пока не было данных. Матч определится сам, если у Dota в параметрах запуска есть
      <code>-gamestateintegration</code> и Dota перезапущена после установки Pubtracker.</div>` : ""}
    <div class="grid2">
      <div><h3>Игроки</h3><div class="card">${players}</div></div>
      <div><h3>Последние матчи</h3><div class="card">${matches}</div></div>
    </div>`);
}

async function renderDraft() {
  const cands = state.candidates || [];
  let candHtml = "";
  if (cands.length) {
    const rows = await Promise.all(cands.map(async ([acc, c]) => {
      const p = await api(`/api/search?q=${acc}`).then((r) => r.ref).catch(() => null);
      return playerRow(p || { account_id: acc }, `<span class="badge">${esc(c.source)}</span>`);
    }));
    candHtml = `<h3>Нашёл на экране</h3><div class="card">${rows.join("")}</div>`;
  }
  const home = await api("/api/home");
  const noted = home.players.filter((p) => p.notes_count || p.tiers.length || p.attitude);
  const key = "draft:" + state.phase + JSON.stringify(cands) + JSON.stringify(noted);
  const changed = setMain(key, `
    <div class="banner"><b>${state.phase === "draft" ? "Матч найден." : "Матч идёт."}</b>
      Pubtracker читает ники с экрана загрузки и драфта и ищет их среди тех, о ком у тебя есть данные.
      Держи Dota на экране; кого не нашлось — ищи по нику в строке сверху. После игры все 10 игроков подтянутся сами.</div>
    ${candHtml}
    <h3>С заметками</h3>
    <div class="card">${noted.map((p) => playerRow(p)).join("") || `<div class="empty">Заметок пока нет.</div>`}</div>`);
  if (changed && state.phase === "draft") $("#search").focus();
}

async function renderPost() {
  const mid = state.view_match;
  const f = state.fetch || {};
  let m = null;
  try { m = await api(`/api/match/${mid}`); } catch (e) { /* not stored yet */ }
  const ready = m && m.players && m.players.length;
  if (!ready) {
    const wait = f.status === "waiting";
    const left = f.next_at ? Math.max(0, f.next_at - Math.floor(Date.now() / 1000)) : null;
    renderedKey = "";
    $("#main").innerHTML = `
      <h2>Матч ${mid}</h2>
      <div class="banner">${wait
        ? `<span class="spinner"></span>Ждём состав матча от OpenDota — обычно 1–5 минут после конца игры.
           Попытка ${f.attempt || 1}${left !== null ? `, следующая через ${left} с` : ""}.${f.error ? ` <span class="dim">(${esc(f.error)})</span>` : ""}`
        : `OpenDota не отдал этот матч${f.error ? `: ${esc(f.error)}` : ""}. Бывает у матчей с ботами и лобби, которые не начались.
           <button data-retry="${mid}">Попробовать ещё</button>`}
      </div>
      <div class="footer-actions"><button data-dismiss>Закрыть</button></div>`;
    return;
  }
  const key = "post:" + JSON.stringify(m);
  if (!setMain(key, postHtml(m))) return;
  restoreDrafts();
}

function postHtml(m) {
  const meKnown = m.players.some((p) => p.me);
  const result = m.radiant_win === null || m.my_radiant === null ? "" :
    (m.radiant_win == m.my_radiant ? `<span style="color:var(--ally)">Победа</span>` : `<span style="color:var(--enemy)">Поражение</span>`);
  const teams = meKnown
    ? [["ally", "Союзники", m.players.filter((p) => p.ally)], ["enemy", "Соперники", m.players.filter((p) => !p.ally)]]
    : [["", "Radiant", m.players.filter((p) => p.is_radiant)], ["", "Dire", m.players.filter((p) => !p.is_radiant)]];
  return `
    <h2>Матч ${m.match_id} ${result ? "· " + result : ""}
      <a class="small" href="https://www.opendota.com/matches/${m.match_id}" target="_blank">OpenDota</a>
      <a class="small" href="https://www.dotabuff.com/matches/${m.match_id}" target="_blank">Dotabuff</a></h2>
    ${meKnown ? "" : `<div class="banner">Не понял, за какую команду играл ты: Pubtracker ещё не видел твой аккаунт или он скрыт в OpenDota.</div>`}
    <div class="teams">${teams.map(([cls, title, ps]) => `
      <div class="team ${cls}"><div class="title">${title}</div>${ps.map(pcard).join("")}</div>`).join("")}
    </div>
    <div class="footer-actions">
      <span class="dim small" style="align-self:center">Ctrl+Enter — сохранить комментарий</span>
      <button class="primary" data-dismiss>Готово</button></div>`;
}

function pcard(r) {
  const kda = `<span class="kda">${r.kills ?? "–"}/${r.deaths ?? "–"}/${r.assists ?? "–"}</span>`;
  if (r.me) {
    return `<div class="pcard me"><div class="head">${heroImg(r.hero_id)}<div class="grow"><span class="name">Ты</span>
      <span class="dim small"> · ${esc(heroName(r.hero_id))}</span></div>${kda}</div></div>`;
  }
  if (!r.account_id) {
    return `<div class="pcard anon"><div class="head">${heroImg(r.hero_id)}<div class="grow"><span class="name">Скрытый профиль</span>
      <span class="dim small"> · ${esc(heroName(r.hero_id))}</span>
      <div class="dim small">Профиль закрыт в OpenDota, заметку не к чему привязать</div></div>${kda}</div></div>`;
  }
  const p = r.player || {};
  const acc = r.account_id;
  const tier = (p.tiers || []).find((t) => t.hero_id === r.hero_id);
  return `<div class="pcard" data-acc="${acc}">
    <div class="head">${heroImg(r.hero_id)}
      <div class="grow">
        <div class="ellipsis">${attDot(p.attitude)} <span class="name" data-open="${acc}">${esc(p.name || r.name || "#" + acc)}</span>
          <span class="dim small"> · ${esc(heroName(r.hero_id))}${(p.rank_tier || r.rank_tier) ? " · " + rank(p.rank_tier || r.rank_tier) : ""}</span></div>
        <div>${encBadge(p.encounters)} ${p.notes_count ? `<span class="badge">заметок: ${p.notes_count}</span>` : ""}</div>
      </div>${kda}</div>
    ${p.last_note ? `<div class="lastnote"><span class="dim small">${ago(p.last_note.created_at)}:</span> ${esc(p.last_note.text)}</div>` : ""}
    ${p.tiers && p.tiers.length ? `<div style="margin-top:6px">${tierChips(p.tiers)}</div>` : ""}
    <div class="controls">
      <span class="dim small">Dota+ на ${esc(heroName(r.hero_id))}:</span> ${levelInput(acc, r.hero_id, tier && tier.tier)}
      ${attButtons(acc, p.attitude || 0)}
    </div>
    <div class="notebox">
      <textarea rows="1" data-note="${acc}" data-match="${r.match_id}" data-hero="${r.hero_id}" placeholder="Комментарий об игроке…"></textarea>
      <button data-save="${acc}">Сохранить</button>
    </div>
  </div>`;
}

function restoreDrafts() {
  document.querySelectorAll("textarea[data-note]").forEach((ta) => {
    if (drafts[ta.dataset.note]) ta.value = drafts[ta.dataset.note];
  });
}

// ---------- player drawer ----------

async function openPlayer(acc) {
  drawerId = acc;
  const d = $("#drawer");
  d.classList.remove("hidden");
  document.body.classList.add("drawer-open");
  d.innerHTML = `<button class="close ghost" data-close>✕</button><div class="empty"><span class="spinner"></span>Загрузка…</div>`;
  let p;
  try { p = await api(`/api/player/${acc}`); } catch (e) { d.innerHTML += `<div class="empty">${esc(e.message)}</div>`; return; }
  if (drawerId !== acc) return;
  const steam64 = (BigInt(acc) + 76561197960265728n).toString();
  const tierMap = Object.fromEntries(p.tiers.map((t) => [t.hero_id, t.tier]));
  const e = p.encounters;
  d.innerHTML = `
    <button class="close ghost" data-close>✕</button>
    <div class="who">${p.avatar ? `<img src="${esc(p.avatar)}">` : ""}
      <div><div class="name" style="font-size:17px">${esc(p.name || "#" + acc)}</div>
        <div class="dim small">${[rank(p.rank_tier), "ID " + acc].filter(Boolean).join(" · ")}</div>
        <div class="links"><a href="https://www.opendota.com/players/${acc}" target="_blank">OpenDota</a>
          <a href="https://www.dotabuff.com/players/${acc}" target="_blank">Dotabuff</a>
          <a href="https://stratz.com/players/${acc}" target="_blank">STRATZ</a>
          <a href="https://steamcommunity.com/profiles/${steam64}" target="_blank">Steam</a></div></div></div>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">${attButtons(acc, p.attitude)}
      <span class="dim small grow">${e.total ? `Встречались ${e.total}: в команде ${e.with} (побед ${e.won_with}), против ${e.against} (побед ${e.won_against})` : "Раньше не встречались"}</span>
      <button class="danger" data-delplayer="${acc}" title="стереть заметки, уровни и отношение; убрать из списка">Удалить игрока</button></div>

    <h3>Комментарии</h3>
    <textarea rows="2" data-note="${acc}" placeholder="Новый комментарий… (Ctrl+Enter)"></textarea>
    <div style="text-align:right;margin:6px 0 10px"><button data-save="${acc}">Сохранить</button></div>
    ${p.notes.map((n) => `<div class="note"><div class="meta"><span>${ago(n.created_at)}${n.hero_id ? " · " + esc(heroName(n.hero_id)) : ""}${n.match_id ? ` · <a href="#" data-match="${n.match_id}">матч ${n.match_id}</a>` : ""}</span>
      <button class="del" data-delnote="${n.id}" title="удалить">✕</button></div>${esc(n.text)}</div>`).join("") || `<div class="dim small">Комментариев пока нет.</div>`}

    <h3>Уровни Dota+</h3>
    <div>${p.tiers.map((x) => `<span class="tierchip"><span class="tier">${x.tier}</span>${heroImg(x.hero_id, "hero sm")}${esc(heroName(x.hero_id))}
        <button class="del ghost" style="border:none;padding:0 2px" data-untier="${x.hero_id}" title="убрать">✕</button></span>`).join("")
      || `<div class="dim small">Уровней пока нет.</div>`}</div>
    <div class="addtier"><input list="herolist" id="tierHero" placeholder="Герой…">
      <input type="number" class="lvl" id="tierLevel" min="1" max="${MAX_LEVEL}" placeholder="ур.">
      <button data-addlevel="${acc}">Добавить</button></div>

    <h3>Чаще всего играет ${p.opendota_error ? `<span class="small">(${esc(p.opendota_error)})</span>` : ""}</h3>
    ${(p.top_heroes || []).map((h) => `<div class="tophero">${heroImg(h.hero_id, "hero sm")}
      <div class="grow ellipsis">${esc(heroName(h.hero_id))} <span class="dim small">${h.games} игр · ${Math.round(100 * h.win / h.games)}%</span></div>
      ${levelInput(acc, h.hero_id, tierMap[h.hero_id])}</div>`).join("") || `<div class="dim small">Нет данных (профиль скрыт или OpenDota недоступен).</div>`}

    <h3>Ваши матчи</h3>
    ${p.games.map((g) => `<div class="row" data-match="${g.match_id}">${heroImg(g.hero_id, "hero sm")}
      <div class="grow ellipsis">${esc(heroName(g.hero_id))} <span class="dim small">${ago(g.at)}</span></div>
      <span class="badge" style="color:${g.ally ? "var(--ally)" : "var(--enemy)"}">${g.ally ? "союзник" : "соперник"}</span>
      ${g.i_won === null ? "" : `<span class="badge">${g.i_won ? "ты выиграл" : "ты проиграл"}</span>`}</div>`).join("") || `<div class="dim small">Пока нет.</div>`}
  `;
  restoreDrafts();
}

function closeDrawer() {
  drawerId = null;
  $("#drawer").classList.add("hidden");
  document.body.classList.remove("drawer-open");
}

async function refreshAfterChange(acc) {
  renderedKey = "";
  await render();
  if (drawerId && (!acc || drawerId === acc)) await openPlayer(drawerId);
}

// ---------- actions ----------

async function saveNote(acc) {
  const tas = [...document.querySelectorAll(`textarea[data-note="${acc}"]`)];
  const ta = tas.find((t) => t.value.trim());
  if (!ta) return;
  await api(`/api/player/${acc}/note`, { method: "POST", body: {
    text: ta.value, match_id: ta.dataset.match || state.view_match || null,
    hero_id: ta.dataset.hero ? Number(ta.dataset.hero) : null } });
  delete drafts[acc];
  tas.forEach((t) => (t.value = ""));
  toast("Комментарий сохранён");
  await refreshAfterChange(Number(acc));
}

async function setTier(acc, heroId, level) {
  if (level !== null && !(level >= 1 && level <= MAX_LEVEL)) return toast(`Уровень Dota+ — от 1 до ${MAX_LEVEL}`);
  await api(`/api/player/${acc}/tier`, { method: "PUT", body: { hero_id: heroId, tier: level } });
  toast(level === null ? "Уровень убран" : `${heroName(heroId)}: ${level} уровень Dota+`);
  await refreshAfterChange(Number(acc));
}

async function deletePlayer(acc) {
  let name = "#" + acc;
  try { name = (await api(`/api/search?q=${acc}`)).ref?.name || name; } catch (e) { /* keep id */ }
  if (!confirm(`Удалить игрока ${name}?\nЗаметки, уровни Dota+ и 👍/👎 сотрутся. Матчи останутся; встретишь его снова — он вернётся в список.`)) return;
  await api(`/api/player/${acc}`, { method: "DELETE" });
  toast(`${name} удалён`);
  if (drawerId === acc) closeDrawer();
  await refreshAfterChange();
}

document.addEventListener("click", async (ev) => {
  const el = ev.target.closest("button, [data-open], [data-match], a[data-match]");
  if (!el) return;
  try {
    if (el.dataset.close !== undefined) return closeDrawer();
    if (el.dataset.save) return saveNote(el.dataset.save);
    if (el.dataset.dismiss !== undefined) { view = "auto"; await api("/api/dismiss", { method: "POST" }); return; }
    if (el.dataset.retry) { await api(`/api/match/${el.dataset.retry}/retry`, { method: "POST" }); return; }
    if (el.dataset.delnote) {
      if (!confirm("Удалить комментарий?")) return;
      await api(`/api/note/${el.dataset.delnote}`, { method: "DELETE" });
      return refreshAfterChange(drawerId);
    }
    if (el.dataset.delplayer) { ev.stopPropagation(); return deletePlayer(Number(el.dataset.delplayer)); }
    if (el.dataset.untier) return setTier(drawerId, Number(el.dataset.untier), null);
    if (el.dataset.addlevel) {
      const name = $("#tierHero").value.trim().toLowerCase();
      const h = heroList.find((x) => x.name.toLowerCase() === name) || heroList.find((x) => x.name.toLowerCase().startsWith(name));
      if (!name || !h) return toast("Выбери героя из списка");
      return setTier(Number(el.dataset.addlevel), h.id, Number($("#tierLevel").value));
    }
    if (el.dataset.att) {
      const acc = Number(el.closest(".attbtns").dataset.acc);
      const val = el.classList.contains("on") ? 0 : Number(el.dataset.att);
      await api(`/api/player/${acc}/attitude`, { method: "PUT", body: { attitude: val } });
      return refreshAfterChange(acc);
    }
    if (el.dataset.open) { hideResults(); return openPlayer(Number(el.dataset.open)); }
    if (el.dataset.match) {
      ev.preventDefault();
      view = "auto";
      await api(`/api/match/${el.dataset.match}/load`, { method: "POST" });
      closeDrawer();
      return;
    }
  } catch (e) {
    toast("Ошибка: " + e.message);
  }
});

document.addEventListener("change", (ev) => {
  const el = ev.target;
  if (!el.classList.contains("lvl") || !el.dataset.hero) return;
  const v = el.value.trim();
  setTier(Number(el.dataset.acc), Number(el.dataset.hero), v === "" ? null : Number(v)).catch((e) => toast("Ошибка: " + e.message));
});

document.addEventListener("input", (ev) => {
  if (ev.target.dataset && ev.target.dataset.note) drafts[ev.target.dataset.note] = ev.target.value;
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey) && ev.target.dataset && ev.target.dataset.note) {
    ev.preventDefault();
    saveNote(ev.target.dataset.note).catch((e) => toast("Ошибка: " + e.message));
  }
  if (ev.key === "Escape") { hideResults(); if (drawerId) closeDrawer(); }
});

$("#homeBtn").onclick = () => { view = "home"; renderedKey = ""; render(); };
$("#loadMatchBtn").onclick = async () => {
  const id = (prompt("Номер матча (из Dota, OpenDota или Dotabuff):") || "").match(/\d{6,}/);
  if (!id) return;
  view = "auto";
  await api(`/api/match/${id[0]}/load`, { method: "POST" }).catch((e) => toast(e.message));
};

// ---------- search ----------

let searchTimer = null, searchSeq = 0;
function hideResults() { $("#results").classList.add("hidden"); }
$("#search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(runSearch, 350);
});
$("#search").addEventListener("focus", () => { if ($("#results").innerHTML) $("#results").classList.remove("hidden"); });
document.addEventListener("mousedown", (ev) => { if (!ev.target.closest(".searchbox")) hideResults(); });

async function runSearch() {
  const q = $("#search").value.trim();
  const box = $("#results");
  if (!q) { box.innerHTML = ""; return hideResults(); }
  const seq = ++searchSeq;
  box.innerHTML = `<div class="empty"><span class="spinner"></span>Ищу…</div>`;
  box.classList.remove("hidden");
  let r;
  try { r = await api(`/api/search?q=${encodeURIComponent(q)}`); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (seq !== searchSeq) return;
  let html = "";
  if (r.ref) html += `<div class="group">По ID</div>` + playerRow(r.ref);
  if (r.local.length) html += `<div class="group">Мои игроки</div>` + r.local.map((p) => playerRow(p)).join("");
  if (r.remote.length) html += `<div class="group">OpenDota</div>` + r.remote.map((p) =>
    playerRow(p, p.last_match_time ? `<span class="dim small">${ago(Date.parse(p.last_match_time) / 1000)}</span>` : "")).join("");
  if (r.remote_error) html += `<div class="empty small">${esc(r.remote_error)}</div>`;
  box.innerHTML = html || `<div class="empty">Ничего не найдено</div>`;
}

// ---------- start ----------

(async function start() {
  try {
    heroList = await api("/api/heroes");
    heroes = Object.fromEntries(heroList.map((h) => [h.id, h]));
    const dl = document.createElement("datalist");
    dl.id = "herolist";
    dl.innerHTML = heroList.map((h) => `<option value="${esc(h.name)}">`).join("");
    document.body.appendChild(dl);
  } catch (e) {
    toast("Не загрузился список героев: " + e.message);
  }
  poll();
  const deep = location.hash.match(/player=(\d+)/);
  if (deep) openPlayer(Number(deep[1]));
})();

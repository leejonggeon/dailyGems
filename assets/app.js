(function () {
  "use strict";

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---- 브라우저 저장 (관심/읽음) : 실패해도 동작하도록
  const store = {
    get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } },
  };
  // 접고 펴는 섹션: 상태를 기억 (기본 펼침)
  Profile.mount(document.getElementById("profile"), () => renderAll());
  document.querySelectorAll("details.fold").forEach((d) => {
    d.open = store.get("alzza.fold." + d.id, d.open);
    d.addEventListener("toggle", () => store.set("alzza.fold." + d.id, d.open));
  });
  const stars = new Set(store.get("alzza.stars", []));
  const reads = new Set(store.get("alzza.reads", []));

  const state = { tab: "all", subType: "전체", region: "전체 지역", sort: "start", q: "", onlyNew: false, onlyHot: false, onlyStar: false };
  let data = window.SITE_DATA;

  // ---- 날짜 유틸
  const todayStr = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10); // KST
  const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 86400e3);
  const WD = "일월화수목금토";
  const fmtMD = (iso) => { const d = new Date(iso + "T00:00:00+09:00"); return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]})`; };
  const fmtRange = (r) => (r[0] === r[1] ? fmtMD(r[0]) : `${fmtMD(r[0])}~${fmtMD(r[1])}`);
  function relDay(r) {               // 접수 기간 기준 상태 문구
    const t = todayStr();
    if (r[0] <= t && t <= r[1]) return r[1] === t ? "오늘 마감" : "진행중";
    if (r[0] > t) return `D-${daysBetween(t, r[0])}`;
    return "종료";
  }
  function relTime(iso) {
    if (!iso) return "";
    const diff = (Date.now() - Date.parse(iso)) / 60000;
    if (diff < 60) return `${Math.max(1, Math.round(diff))}분 전`;
    if (diff < 60 * 24) return `${Math.round(diff / 60)}시간 전`;
    return `${Math.round(diff / 1440)}일 전`;
  }
  function ddayOf(s) {
    const t = todayStr();
    if (!s.receipt_start) return { label: "일정 확인", live: false };
    if (s.receipt_start <= t && (!s.receipt_end || t <= s.receipt_end)) {
      const left = s.receipt_end ? daysBetween(t, s.receipt_end) : 0;
      return { label: left === 0 ? "오늘 마감" : `접수중 · ${left}일 남음`, live: true };
    }
    if (s.receipt_start > t) return { label: `D-${daysBetween(t, s.receipt_start)}`, live: false };
    return { label: "마감", live: false };
  }

  function highlight(text) {
    const h = esc(text);
    if (!state.q) return h;
    const re = new RegExp(state.q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
    return h.replace(re, (m) => `<mark>${m}</mark>`);
  }

  // ---- 헤더 / 통계
  function renderHeader() {
    $("#title").textContent = data.site_title || "알짜정보 데일리";
    document.title = data.site_title || "알짜정보 데일리";
    const g = data.generated_at ? new Date(data.generated_at) : null;
    $("#updated").textContent = g ? `업데이트 ${g.toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}` : "";

    const sel = $("#archive");
    const dates = window.ARCHIVE_DATES || [data.date];
    sel.innerHTML = dates.map((d) => `<option value="${d}" ${d === data.date ? "selected" : ""}>${d}</option>`).join("");
  }

  function renderStats() {
    const news = data.categories.flatMap((c) => c.items).filter((n) => !Profile.story(n));
    const t = todayStr();
    const sched = visibleSched();
    const live = sched.filter((x) => x.start <= t && t <= x.end).length;
    const soon = sched.filter((x) => x.start > t && daysBetween(t, x.start) <= 7).length;
    const merged = news.reduce((a, n) => a + (n.others || []).length, 0);
    const cells = [
      [live, "오늘 접수·신청 가능"],
      [soon, "7일 내 접수 시작"],
      [news.filter((n) => n.is_new).length, "오늘 새 소식"],
      [merged, "중복 기사 정리"],
    ];
    $("#stats").innerHTML = cells.map(([v, l]) => `<div class="stat"><b>${v}</b><span>${l}</span></div>`).join("");
  }

  // ---- 시장 체크 (미국·한국 자체 공포/탐욕 지수를 한 그래프에, CNN 지수는 링크만)
  const FG_RANGES = [["1M", 30, "1개월"], ["3M", 91, "3개월"], ["6M", 185, "6개월"]];
  const FG_BANDS = [[0, 25, "#3b82f6"], [25, 45, "#38bdf8"], [45, 56, "#9ca3af"], [56, 76, "#fb923c"], [76, 100, "#ef4444"]];
  const FG_SERIES = [["us", "미국(자체)"], ["kr", "한국(자체)"]];
  const FG_NAME = Object.fromEntries(FG_SERIES);
  const FG = { W: 640, H: 230, L: 26, R: 8, T: 8, B: 20 };
  const DAY = 86400e3;
  const CNN_URL = "https://edition.cnn.com/markets/fear-and-greed";
  const fgLabel = (v) => (v < 25 ? "극단적 공포" : v < 45 ? "공포" : v < 56 ? "중립" : v < 76 ? "탐욕" : "극단적 탐욕");
  const isoOf = (ms) => new Date(ms).toISOString().slice(0, 10);
  const mdLabel = (iso) => `${+iso.slice(5, 7)}/${+iso.slice(8, 10)}`;
  let fgRange = store.get("alzza.fgRange", "3M");
  let fgHide = new Set(store.get("alzza.fgHide", []));
  let fgView = null;

  function fgBuild() {
    const m = data.market || {};
    const raw = { us: (m.fear_greed || {}).history || [], kr: (m.fear_greed_kr || {}).history || [] };
    const lastDate = [...raw.us, ...raw.kr].reduce((a, p) => (p[0] > a ? p[0] : a), "");
    if (!lastDate) return null;
    const days = (FG_RANGES.find((r) => r[0] === fgRange) || FG_RANGES[1])[1];
    const cut = isoOf(Date.parse(lastDate) - days * DAY);
    const series = FG_SERIES.map(([id, name]) => ({ id, name, pts: raw[id].filter((p) => p[0] >= cut && p[0] <= lastDate) }))
      .filter((s) => s.pts.length > 0);
    const all = series.flatMap((s) => s.pts.map((p) => p[0]));
    if (all.length < 2) return null;
    const t0 = Date.parse(all.reduce((a, d) => (d < a ? d : a), lastDate));
    return { series, t0, t1: Math.max(Date.parse(lastDate), t0 + DAY) };
  }
  const fgXms = (ms) => FG.L + ((ms - fgView.t0) / (fgView.t1 - fgView.t0)) * (FG.W - FG.L - FG.R);
  const fgY = (v) => FG.T + ((100 - v) / 100) * (FG.H - FG.T - FG.B);
  const fgNearest = (pts, ms, maxDays = 4) => {
    let best = null, bd = Infinity;
    pts.forEach((p) => { const d = Math.abs(Date.parse(p[0]) - ms); if (d < bd) { bd = d; best = p; } });
    return bd <= maxDays * DAY ? best : null;
  };

  function fgChart() {
    const v = fgView, vis = v.series.filter((s) => !fgHide.has(s.id));
    const bands = FG_BANDS.map(([lo, hi, c]) => `<rect x="${FG.L}" y="${fgY(hi)}" width="${FG.W - FG.L - FG.R}" height="${fgY(lo) - fgY(hi)}" fill="${c}" opacity=".13"/>`).join("");
    const grid = [0, 25, 50, 75, 100].map((n) => `<line x1="${FG.L}" x2="${FG.W - FG.R}" y1="${fgY(n)}" y2="${fgY(n)}" class="fg-grid"/><text x="${FG.L - 4}" y="${fgY(n) + 3}" text-anchor="end" class="fg-axis">${n}</text>`).join("");
    const xl = [[v.t0, "start"], [(v.t0 + v.t1) / 2, "middle"], [v.t1, "end"]].map(([ms, a]) => `<text x="${fgXms(ms)}" y="${FG.H - 5}" text-anchor="${a}" class="fg-axis">${mdLabel(isoOf(ms))}</text>`).join("");
    const lines = vis.map((s) => {
      const pts = s.pts.map((p) => [fgXms(Date.parse(p[0])), fgY(p[1])]);
      const d = pts.map((q, i) => `${i ? "L" : "M"}${q[0].toFixed(1)},${q[1].toFixed(1)}`).join("");
      const end = pts[pts.length - 1];
      return `<path d="${d}" fill="none" class="fg-line fg-${s.id}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>` +
        `<circle cx="${end[0].toFixed(1)}" cy="${end[1].toFixed(1)}" r="3.5" class="fg-end fg-${s.id}-dot"/>`;
    }).join("");
    const curs = vis.map((s) => `<circle class="fg-cursor-dot fg-${s.id}-dot" data-s="${s.id}" r="4" cx="0" cy="0" hidden/>`).join("");
    return `<svg class="fg-svg" viewBox="0 0 ${FG.W} ${FG.H}" role="img" aria-label="공포/탐욕 지수 추이 (미국·한국)">
      ${bands}${grid}${xl}${lines}
      <line class="fg-cursor" y1="${FG.T}" y2="${FG.H - FG.B}" x1="0" x2="0" hidden/>${curs}
    </svg><div class="fg-tip" hidden></div>`;
  }

  function fgTile(fg, title, basis, extra) {
    if (!fg) return `<div class="mk mk-fg"><h3>${title}</h3><span class="val">–</span><span class="stale">계산 실패</span></div>`;
    return `<div class="mk mk-fg"><h3>${title}</h3>
      <span class="val">${fg.score} <span class="chg">${esc(fg.label)}</span></span>
      <div class="gauge" role="img" aria-label="${esc(title)} ${fg.score}"><i style="left:${fg.score}%"></i></div>
      <div class="ends"><span>극단적 공포</span><span>극단적 탐욕</span></div>${extra || ""}
      <details><summary>지표별 점수</summary><table>${fg.parts.map((p) => `<tr><td>${esc(p.name)}<span class="muted">${esc(p.detail)}</span></td><td>${p.score}</td></tr>`).join("")}</table></details>
      <span class="fg-basis">${basis}</span>${fg.stale ? '<span class="stale">계산 실패 · 이전 값</span>' : ""}</div>`;
  }

  function renderMarket() {
    const blk = $("#marketBlock"), box = $("#market");
    if (!data.market) { blk.hidden = true; return; }   // 시장 지표 도입 전 아카이브
    blk.hidden = false;
    const us = data.market.fear_greed, kr = data.market.fear_greed_kr;
    const tiles = fgTile(us, "미국 시장 (자체 산출)", us && us.asof ? `${esc(us.asof)} 미국 장 마감 기준` : "", "") +
      (kr === undefined ? "" : fgTile(kr, "한국 시장 (자체 산출 · 간이)", kr && kr.asof ? `${esc(kr.asof)} 종가 기준 (전 영업일)` : "", ""));

    fgView = fgBuild();
    let chart = "";
    if (fgView) {
      const present = new Set(fgView.series.map((s) => s.id));
      const stats = fgView.series.filter((s) => !fgHide.has(s.id)).map((s) => {
        const vals = s.pts.map((p) => p[1]), d = vals[vals.length - 1] - vals[0];
        const avg = Math.round(vals.reduce((a, b) => a + b, 0) / vals.length);
        return `<span class="fg-stat"><i class="lg lg-${s.id}"></i>${s.id === "us" ? "미국" : "한국"} ${Math.min(...vals)}~${Math.max(...vals)} · 평균 <b>${avg}</b> · 변화 <b>${d > 0 ? "+" : ""}${d}</b></span>`;
      }).join("");
      const chips = FG_SERIES.filter(([id]) => present.has(id)).map(([id, name]) =>
        `<button class="fg-chip ${fgHide.has(id) ? "off" : ""}" data-fgs="${id}" aria-pressed="${!fgHide.has(id)}"><i class="lg lg-${id}"></i>${esc(name)}</button>`).join("");
      chart = `<div class="mk fg-chartcard">
        <div class="fg-top"><div class="seg fg-range">${FG_RANGES.map(([k, , l]) => `<button data-fgr="${k}" class="${k === fgRange ? "on" : ""}">${l}</button>`).join("")}</div>
          <div class="fg-chips">${chips}</div></div>
        <div class="fg-stats">${stats}</div>
        <div class="fg-chart">${fgChart()}</div>
        <div class="fg-legend"><a href="${CNN_URL}" target="_blank" rel="noopener">CNN Fear &amp; Greed 지수 보기 →</a></div>
        <div class="muted fg-foot">두 나라는 거래일이 달라 각자의 거래일 기준으로 그립니다 · 과거 값은 같은 공식을 과거 시세에 적용해 다시 계산한 값입니다</div></div>`;
    }
    box.innerHTML = `<div class="fg-wrap"><div class="fg-tiles">${tiles}</div>${chart}</div>`;
  }

  // ---- 부동산 심리 (뉴스 기반)
  function sentSpark(hist) {
    if (hist.length < 2) return `<div class="muted sent-note">일별 추이는 수집이 며칠 쌓이면 표시됩니다.</div>`;
    const W = 320, H = 90, L = 22, R = 6, T = 6, B = 16;
    const t0 = Date.parse(hist[0][0]), t1 = Date.parse(hist[hist.length - 1][0]) || t0 + DAY;
    const x = (d) => L + ((Date.parse(d) - t0) / Math.max(DAY, t1 - t0)) * (W - L - R);
    const y = (v) => T + ((100 - v) / 100) * (H - T - B);
    const path = hist.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
    const last = hist[hist.length - 1];
    const grid = [0, 50, 100].map((n) => `<line x1="${L}" x2="${W - R}" y1="${y(n)}" y2="${y(n)}" class="fg-grid"/><text x="${L - 4}" y="${y(n) + 3}" text-anchor="end" class="fg-axis">${n}</text>`).join("");
    const dots = hist.map((p) => `<circle cx="${x(p[0]).toFixed(1)}" cy="${y(p[1]).toFixed(1)}" r="2.2" class="fg-us-dot"><title>${p[0]} · ${p[1]} ${fgLabel(p[1])} (기사 ${p[2]}건)</title></circle>`).join("");
    return `<svg class="sent-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="부동산 심리 일별 추이">${grid}
      <text x="${L}" y="${H - 3}" class="fg-axis">${mdLabel(hist[0][0])}</text><text x="${W - R}" y="${H - 3}" text-anchor="end" class="fg-axis">${mdLabel(last[0])}</text>
      <path d="${path}" fill="none" class="fg-line" stroke-width="2" stroke-linejoin="round"/>${dots}</svg>`;
  }
  function sentList(title, cls, rows) {
    if (!rows.length) return "";
    return `<div class="sent-col ${cls}"><h4>${title}</h4>${rows.map((r) =>
      `<a href="${esc(r.url)}" target="_blank" rel="noopener"><span class="tt">${esc(r.title)}</span><span class="muted">${esc(r.source)} · ${esc(r.date.slice(5))} · ${r.words.map(esc).join(", ")}</span></a>`).join("")}</div>`;
  }
  function renderSentiment() {
    const blk = $("#sentBlock"), box = $("#sent"), s = data.sentiment;
    if (!s) { blk.hidden = true; return; }   // 지수 도입 전 아카이브
    blk.hidden = false;
    const total = s.greed_n + s.fear_n + s.mixed_n || 1;
    const pct = (n) => Math.round((100 * n) / total);
    const words = (s.top_words || []).map((w) => `<span class="sent-w ${w.kind}">${esc(w.word)} ${w.n}</span>`).join("");
    box.innerHTML = `<div class="sent-wrap">
      <div class="mk mk-fg"><h3>부동산 심리 (뉴스 기반)</h3>
        <span class="val">${s.score} <span class="chg">${esc(s.label)}</span></span>
        <div class="gauge" role="img" aria-label="부동산 심리 ${s.score}"><i style="left:${s.score}%"></i></div>
        <div class="ends"><span>극단적 공포</span><span>극단적 탐욕</span></div>
        <div class="sent-bar" title="탐욕 ${s.greed_n} · 혼재 ${s.mixed_n} · 공포 ${s.fear_n}">
          <i class="g" style="width:${pct(s.greed_n)}%"></i><i class="m" style="width:${pct(s.mixed_n)}%"></i><i class="f" style="width:${pct(s.fear_n)}%"></i></div>
        <div class="ends"><span>탐욕 기사 ${s.greed_n}</span><span>공포 기사 ${s.fear_n}</span></div>
        <div class="sent-words">${words}</div>
        <span class="fg-basis">최근 ${s.basis_days}일 · 기사 ${s.articles}건 중 판정 ${s.scored}건 · ${esc(s.asof)} 수집</span></div>
      <div class="mk"><h3>일별 추이</h3>${sentSpark(s.history || [])}</div>
      <div class="sent-lists">${sentList("🔥 탐욕 신호 기사", "g", s.greed_top || [])}${sentList("🧊 공포 신호 기사", "f", s.fear_top || [])}</div></div>`;
  }

  // 그래프 위에 마우스/터치를 올리면 날짜·계열별 점수 표시
  document.addEventListener("pointermove", (e) => {
    const box = document.querySelector(".fg-chart");
    if (!box) return;
    const cur = box.querySelector(".fg-cursor"), tip = box.querySelector(".fg-tip"), dots = box.querySelectorAll(".fg-cursor-dot");
    const hide = () => { cur.hidden = tip.hidden = true; dots.forEach((d) => (d.hidden = true)); };
    const svg = e.target.closest && e.target.closest(".fg-svg");
    const vis = fgView ? fgView.series.filter((s) => !fgHide.has(s.id)) : [];
    if (!svg || !vis.length) return hide();
    const rect = svg.getBoundingClientRect();
    const ms = fgView.t0 + ((((e.clientX - rect.left) / rect.width) * FG.W - FG.L) / (FG.W - FG.L - FG.R)) * (fgView.t1 - fgView.t0);
    let best = null;
    vis.forEach((s) => s.pts.forEach((p) => { const d = Math.abs(Date.parse(p[0]) - ms); if (!best || d < best.d) best = { d, date: p[0] }; }));
    const bms = Date.parse(best.date), x = fgXms(bms);
    cur.setAttribute("x1", x); cur.setAttribute("x2", x); cur.hidden = false;
    const rows = [];
    dots.forEach((dot) => {
      const s = vis.find((q) => q.id === dot.dataset.s), p = s && fgNearest(s.pts, bms);
      if (!p) { dot.hidden = true; return; }
      dot.setAttribute("cx", fgXms(Date.parse(p[0]))); dot.setAttribute("cy", fgY(p[1])); dot.hidden = false;
      rows.push(`<span class="tip-${s.id}">${FG_NAME[s.id]} <b>${p[1]}</b> ${fgLabel(p[1])}${p[0] !== best.date ? ` <span class="muted">(${mdLabel(p[0])})</span>` : ""}</span>`);
    });
    tip.innerHTML = `<span class="muted">${best.date}</span><br>${rows.join("<br>")}`;
    tip.hidden = false;
    const px = (x / FG.W) * rect.width;
    tip.style.left = Math.min(Math.max(px, tip.offsetWidth / 2), rect.width - tip.offsetWidth / 2) + "px";
  });

  // ---- 다가오는 일정
  const KIND = { musunwi: "무순위", schedule: "분양", public: "공공임대", benefit: "지원금", youth: "청년·신혼", loan: "대출", life: "생활" };
  const visibleSched = () => (data.schedule || []).filter((x) => !Profile.sched(x, data.subscriptions || []));
  function renderSchedule() {
    const box = $("#schedule");
    const sched = visibleSched().filter((x) => !state.q || x.name.toLowerCase().includes(state.q.toLowerCase()));
    if (!sched.length) { box.innerHTML = `<div class="empty">3주 이내 확인된 접수 일정이 없습니다.</div>`; return; }
    box.innerHTML = sched.map((x) => {
      const st = relDay([x.start, x.end]);
      const live = st === "진행중" || st === "오늘 마감";
      const href = x.origin === "공식" ? `#a-${x.ref}` : `#s-${x.ref}`;
      return `<a class="sch ${live ? "live" : ""}" href="${href}" data-jump="${x.origin === "공식" ? "a" : "s"}-${x.ref}">
        <span class="sch-d">${fmtRange([x.start, x.end])}</span>
        <span class="sch-s ${live ? "live" : ""}">${st}</span>
        <span class="sch-n">${highlight(x.name)}</span>
        <span class="sch-k">${esc(KIND[x.kind] || x.kind)}</span>
        <span class="badge ${x.origin === "공식" ? "type" : "src"}">${x.origin}</span>
      </a>`;
    }).join("");
  }

  // ---- 시장 관심도 (막대 = 지수, 스파크라인 = 최근 14일 일별 기사 수)
  const KIND_LABEL = (k) => KIND[k] || k;
  function sparkline(daily, max) {          // max: 전 단지 공통 축 → 높이로 보도량 비교 가능
    const w = 84, h = 22;
    const step = w / (daily.length - 1);
    const pts = daily.map((v, i) => `${(i * step).toFixed(1)},${(h - 2 - (v / max) * (h - 4)).toFixed(1)}`);
    const last = pts[pts.length - 1].split(",");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true">
      <polyline points="${pts.join(" ")}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${last[0]}" cy="${last[1]}" r="2.5" fill="currentColor"/></svg>`;
  }

  function renderInterest() {
    const box = $("#interest");
    let rows = (data.interest || []).filter((r) => !Profile.interest(r, data.subscriptions || []));
    if (state.q) rows = rows.filter((r) => r.name.toLowerCase().includes(state.q.toLowerCase()));
    if (!rows.length) { box.innerHTML = `<div class="empty">관심도를 계산할 단지가 없습니다.</div>`; return; }
    const shown = state.interestAll ? rows : rows.slice(0, 10);
    const dayMax = Math.max(1, ...rows.flatMap((r) => r.daily));
    box.innerHTML = `<div class="int-head" aria-hidden="true"><span>순위</span><span>단지</span><span>관심도</span><span>14일 보도 추이 (공통 축)</span><span>근거</span></div>` +
      shown.map((r, i) => `
      <a class="int-row" href="#${r.ref}" data-jump="${r.ref}" data-tip="${i}">
        <span class="int-rank">${i + 1}</span>
        <span class="int-name"><b>${highlight(r.name)}</b><span class="muted">${esc(KIND_LABEL(r.kind))}</span></span>
        <span class="int-bar"><span class="track"><span class="fill" style="width:${r.score}%"></span></span><b class="int-val">${r.score}</b></span>
        <span class="int-spark" title="일별 최대 ${Math.max(...r.daily)}건 (공통 축 ${dayMax}건)">${sparkline(r.daily, dayMax)}</span>
        <span class="int-meta">기사 ${r.articles} · 매체 ${r.sources} · 7일 ${r.recent7}${r.gain ? ` <span class="fact gain">차익 ${r.gain}억</span>` : ""}</span>
      </a>`).join("") +
      (rows.length > 10 ? `<button class="int-more" data-intmore="1">${state.interestAll ? "접기" : `${rows.length - 10}개 더 보기`}</button>` : "");
    box._rows = shown;
  }

  // 관심도 막대 툴팁: 점수 구성
  const tip = document.createElement("div");
  tip.className = "tip"; tip.hidden = true; document.body.appendChild(tip);
  document.addEventListener("mouseover", (e) => {
    const row = e.target.closest(".int-row");
    if (!row) { tip.hidden = true; return; }
    const r = ($("#interest")._rows || [])[+row.dataset.tip];
    if (!r) return;
    tip.innerHTML = `<b>${esc(r.name)}</b> · 관심도 ${r.score}
      <table>${Object.entries(r.parts).map(([k, v]) => `<tr><td>${k}</td><td>${v.toFixed(1)}</td></tr>`).join("")}</table>
      <div class="muted">최근 기사 ${relTime(r.latest)}</div>`;
    tip.hidden = false;
  });
  document.addEventListener("mousemove", (e) => {
    if (tip.hidden) return;
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = x + "px"; tip.style.top = (e.clientY + 14) + "px";
  });

  // ---- 청약홈 공고
  const won = (man) => {               // 만원 → "8억 4,000만"
    if (!man) return "";
    const eok = Math.floor(man / 10000), rest = man % 10000;
    if (!eok) return `${rest.toLocaleString()}만`;
    return rest ? `${eok}억 ${rest.toLocaleString()}만` : `${eok}억`;
  };
  const pyeong = (m2) => (m2 ? `${(parseFloat(m2) / 3.3058).toFixed(0)}평` : "");

  function statusNotice() {
    const st = data.applyhome_status || { state: data.applyhome_enabled ? "ok" : "no_key" };
    if (st.state === "invalid_key") {
      return `<div class="notice warn-box" style="grid-column:1/-1">
        <b>⚠ 인증키가 등록되어 있지만 청약홈 API가 아직 인증을 거부합니다.</b> (${esc(st.message)})
        <ol>
          <li>발급 직후라면 동기화에 1시간~반나절 걸립니다. 잠시 후 <code>run_daily.bat</code> 을 다시 실행하세요.</li>
          <li>공공데이터포털 마이페이지에서 <b>「한국부동산원_청약홈 분양정보 조회 서비스」</b>가 <b>승인</b> 상태인지 확인하세요. (다른 API용 키가 아닌지)</li>
          <li><code>.env</code> 에는 <b>Decoding</b> 키를 넣어야 합니다.</li>
        </ol>
        ${st.stale ? "<p>아래는 마지막으로 성공한 수집 결과입니다.</p>" : ""}</div>`;
    }
    if (st.state === "no_key") {
      return `<div class="notice" style="grid-column:1/-1">
        <b>청약홈 공식 공고를 함께 보려면 무료 인증키를 등록하세요.</b> (등록 전에는 뉴스 기반 정보만 표시됩니다)
        <ol>
          <li>공공데이터포털(data.go.kr)에서 <b>「한국부동산원_청약홈 분양정보 조회 서비스」</b> 활용신청</li>
          <li>프로젝트 폴더의 <code>.env</code> 파일에 <code>DATA_GO_KR_KEY=발급받은_일반인증키(Decoding)</code> 입력</li>
          <li><code>run_daily.bat</code> 실행 (또는 다음 자동 수집 대기)</li>
        </ol></div>`;
    }
    if (st.state === "partial") return `<div class="notice" style="grid-column:1/-1">${esc(st.message)}</div>`;
    return "";
  }

  function subCard(s) {
    const d = ddayOf(s);
    const price = s.price_max
      ? (s.price_min && s.price_min !== s.price_max ? `${won(s.price_min)} ~ ${won(s.price_max)}` : won(s.price_max))
      : "";
    const rows = [
      ["지역", [s.region, s.address].filter(Boolean).join(" · ")],
      ["접수", [s.receipt_start, s.receipt_end].filter(Boolean).join(" ~ ")],
      ["발표", s.winner_date],
      ["계약", s.contract],
      ["세대수", s.households && `${s.households}세대`],
      ["입주", s.move_in && `${s.move_in.slice(0, 4)}.${s.move_in.slice(4)}`],
      ["시행/시공", s.builder],
      ["문의", s.phone],
    ].filter(([, v]) => v);
    const models = (s.models || []).filter((m) => m.type || m.price);
    const modelTable = models.length ? `<details class="models"><summary>주택형별 분양가 ${models.length}개</summary>
      <table><thead><tr><th>주택형</th><th>공급면적</th><th>세대</th><th class="num">최고 분양가</th></tr></thead><tbody>
      ${models.map((m) => `<tr><td>${esc(m.type)}</td><td>${m.area ? `${esc(m.area)}㎡ <span class="muted">${pyeong(m.area)}</span>` : ""}</td>
        <td>${m.count ?? ""}</td><td class="num">${won(m.price)}</td></tr>`).join("")}
      </tbody></table></details>` : "";
    const related = (s.related || []).length ? `<div class="related"><span class="muted">관련 기사</span>
      ${s.related.map((n) => `<a href="${esc(n.url)}" target="_blank" rel="noopener">· ${esc(n.title)} <span class="muted"><bdi>${esc(n.source)}</bdi></span></a>`).join("")}</div>` : "";
    const nf = s.news_facts || {};
    const newsLine = (nf.gain || nf.market || nf.competition) ? `<div class="newsfacts">📰 기사 기준
      ${nf.market ? `<span>시세 ${esc(nf.market)}</span>` : ""}${nf.gain ? `<span class="gain">예상 차익 ${esc(nf.gain)}${nf.gain_estimated ? " (추정)" : ""}</span>` : ""}${nf.competition ? `<span>${esc(nf.competition)}</span>` : ""}</div>` : "";
    return `<article class="sub-card ${d.live ? "is-live" : ""}" id="a-${s.id}">
      <div class="row1">
        <div>
          ${s.is_new ? '<span class="badge new">NEW</span>' : ""}<span class="badge type">${esc(s.type)}</span>
          ${s.overheated ? '<span class="badge warn">투기과열</span>' : ""}${s.regulated ? '<span class="badge warn">조정대상</span>' : ""}
          <h3>${highlight(s.name)}</h3>
        </div>
        <span class="dday ${d.live ? "live" : ""}">${esc(d.label)}</span>
      </div>
      ${price ? `<div class="price">💰 ${price}</div>` : ""}${newsLine}
      ${Profile.notes(s).map((t) => `<div class="mynote">${esc(t)}</div>`).join("")}
      <dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${highlight(v)}</dd>`).join("")}</dl>
      ${modelTable}${related}
      <div class="links">
        <a href="${esc(s.url)}" target="_blank" rel="noopener">모집공고 보기 →</a>
        ${s.homepage ? `<a href="${esc(/^https?:/.test(s.homepage) ? s.homepage : "http://" + s.homepage)}" target="_blank" rel="noopener">분양 홈페이지</a>` : ""}
      </div>
    </article>`;
  }

  function renderSubs() {
    const box = $("#subs"), seg = $("#subFilter"), reg = $("#regionFilter");
    const notice = statusNotice();
    const allSubs = data.subscriptions || [];
    const subs = allSubs.filter((s) => !Profile.sub(s));
    if (!subs.length) {
      seg.innerHTML = ""; reg.innerHTML = "";
      box.innerHTML = notice || `<div class="empty" style="grid-column:1/-1">${allSubs.length
        ? `맞춤 필터로 공고 ${allSubs.length}건이 모두 숨겨졌습니다. 위 '내 맞춤 필터'에서 관심 지역을 넓히거나 필터를 끄세요.`
        : "현재 접수중·예정인 공고가 없습니다."}</div>`;
      return;
    }
    const types = ["전체", ...new Set(subs.map((s) => s.type))];
    seg.innerHTML = types.map((t) => `<button data-t="${esc(t)}" class="${t === state.subType ? "on" : ""}">${esc(t)}</button>`).join("");
    const regions = ["전체 지역", ...new Set(subs.map((s) => s.region).filter(Boolean))];
    reg.innerHTML = `<select id="regionSel">${regions.map((r) => `<option ${r === state.region ? "selected" : ""}>${esc(r)}</option>`).join("")}</select>
      <select id="sortSel">${[["start", "접수일순"], ["deadline", "마감 임박순"], ["price", "분양가 낮은순"]]
        .map(([v, l]) => `<option value="${v}" ${v === state.sort ? "selected" : ""}>${l}</option>`).join("")}</select>`;

    let list = subs;
    if (state.subType !== "전체") list = list.filter((s) => s.type === state.subType);
    if (state.region !== "전체 지역") list = list.filter((s) => s.region === state.region);
    if (state.q) {
      const q = state.q.toLowerCase();
      list = list.filter((s) => [s.name, s.address, s.region, s.builder].join(" ").toLowerCase().includes(q));
    }
    const by = {
      start: (a, b) => (a.receipt_start || "9").localeCompare(b.receipt_start || "9"),
      deadline: (a, b) => (a.receipt_end || "9").localeCompare(b.receipt_end || "9"),
      price: (a, b) => (a.price_min || 1e12) - (b.price_min || 1e12),
    }[state.sort];
    list = [...list].sort(by);
    box.innerHTML = notice + (list.length ? list.map(subCard).join("")
      : `<div class="empty" style="grid-column:1/-1">조건에 맞는 공고가 없습니다.</div>`);
  }

  // ---- 뉴스
  function filterNews(items) {
    const q = state.q.toLowerCase();
    return items.filter((n) =>
      !Profile.story(n) &&
      (!state.onlyNew || n.is_new) &&
      (!state.onlyHot || (n.hot && n.hot.length)) &&
      (!state.onlyStar || stars.has(n.id)) &&
      (!q || [n.title, n.source, ...(n.others || []).map((o) => o.title)].join(" ").toLowerCase().includes(q)));
  }

  function renderTabs() {
    const all = data.categories.reduce((a, c) => a + filterNews(c.items).length, 0);
    const tabs = [{ id: "all", name: "전체", icon: "", n: all },
      ...data.categories.map((c) => ({ ...c, n: filterNews(c.items).length }))];
    $("#tabs").innerHTML = tabs.map((t) =>
      `<button data-id="${t.id}" class="${t.id === state.tab ? "on" : ""}">${t.icon ? t.icon + " " : ""}${esc(t.name)}<span class="n">${t.n}</span></button>`).join("");
  }

  function factChips(f) {
    if (!f) return "";
    const c = [];
    if (f.receipt) c.push(["📅", `접수 ${fmtRange(f.receipt)}`, relDay(f.receipt) === "진행중" || relDay(f.receipt) === "오늘 마감" ? "hot" : "date"]);
    if (f.deadline) c.push(["⏰", `${fmtMD(f.deadline[1])}까지`, "date"]);
    if (f.start) c.push(["🚀", `${fmtMD(f.start[0])}부터 시행`, "date"]);
    if (f.winner) c.push(["🏆", `발표 ${fmtMD(f.winner[0])}`, ""]);
    if (f.supply) c.push(["🏠", f.supply, ""]);
    if (f.area) c.push(["📐", f.area.join("·"), ""]);
    if (f.price) c.push(["💰", `분양가 ${f.price}`, ""]);
    if (f.market) c.push(["🏙", `시세 ${f.market}`, ""]);
    if (f.gain) c.push(["📈", `예상 차익 ${f.gain}${f.gain_estimated ? " (추정)" : ""}`, "gain"]);
    if (f.competition) c.push(["🔥", `경쟁률 ${f.competition}`, ""]);
    if (f.rent) c.push(["🏷", `임대료 ${f.rent}`, ""]);
    if (f.rate_change) c.push(["💸", `금리 ${f.rate_change}`, ""]);
    if (f.discount) c.push(["🏷", f.discount, ""]);
    if (f.amount) c.push(["💵", f.amount, ""]);
    if (f.eligibility) c.push(["👤", f.eligibility.slice(0, 4).join(" · "), "elig"]);
    return c.length ? `<div class="facts">${c.map(([i, t, cls]) => `<span class="fact ${cls}">${i} ${esc(t)}</span>`).join("")}</div>` : "";
  }

  function storyItem(n) {
    const others = n.others || [];
    const guides = (n.guides || []).length ? `<details class="more guide"><summary>👤 기본 자격요건</summary>
      ${n.guides.map((g) => `<p><b>${esc(g.name)}</b> ${esc(g.text)}</p>`).join("")}
      <p class="muted">일반 기준이며 단지·공고마다 다릅니다. 반드시 모집공고문을 확인하세요.</p></details>` : "";
    const dups = others.length ? `<details class="more"><summary>📰 같은 소식 ${others.length}건 더</summary>
      ${others.map((o) => `<a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.title)} <span class="muted"><bdi>${esc(o.source)}</bdi> · ${relTime(o.published)}</span></a>`).join("")}</details>` : "";
    return `<div class="item ${reads.has(n.id) ? "read" : ""}" id="s-${n.id}">
      <button class="star ${stars.has(n.id) ? "on" : ""}" data-star="${n.id}" title="관심 표시">★</button>
      <div class="body">
        <a class="t" href="${esc(n.url)}" target="_blank" rel="noopener" data-read="${n.id}">
          <div class="tt">${n.is_new ? '<span class="badge new">NEW</span>' : ""}${(n.hot || []).slice(0, 2).map((h) => `<span class="badge hot">${esc(h)}</span>`).join("")}${highlight(n.title)}</div>
          <div class="m"><bdi>${esc(n.source)}</bdi>${others.length ? ` 외 ${others.length}곳` : ""} · ${relTime(n.published)}</div>
        </a>
        ${factChips(n.facts)}
        ${guides || dups ? `<div class="mores">${guides}${dups}</div>` : ""}
      </div>
    </div>`;
  }

  function renderNews() {
    const cats = state.tab === "all" ? data.categories : data.categories.filter((c) => c.id === state.tab);
    const html = cats.map((c) => {
      const items = filterNews(c.items);
      if (!items.length) return "";
      return `<div class="cat"><h3>${c.icon} ${esc(c.name)}</h3><div class="list">${items.map(storyItem).join("")}</div></div>`;
    }).join("");
    $("#news").innerHTML = html || `<div class="empty">조건에 맞는 소식이 없습니다.</div>`;
  }

  function renderAll() {
    if (!data) {
      document.querySelector("main").innerHTML =
        `<div class="notice" style="margin-top:20px">아직 수집된 데이터가 없습니다. <code>run_daily.bat</code> 을 먼저 실행하세요.</div>`;
      return;
    }
    Profile.setData(data); renderHeader(); Profile.renderSummary(data); renderStats(); renderMarket(); renderSentiment(); renderSchedule(); renderInterest(); renderSubs(); renderTabs(); renderNews();
  }

  // ---- 이벤트
  document.addEventListener("click", (e) => {
    const t = e.target.closest("button, a");
    if (!t) return;
    if (t.dataset.fgs) {
      fgHide.has(t.dataset.fgs) ? fgHide.delete(t.dataset.fgs) : fgHide.add(t.dataset.fgs);
      store.set("alzza.fgHide", [...fgHide]); renderMarket(); return;
    }
    if (t.dataset.fgr) { fgRange = t.dataset.fgr; store.set("alzza.fgRange", fgRange); renderMarket(); return; }
    if (t.dataset.intmore) { state.interestAll = !state.interestAll; renderInterest(); return; }
    if (t.dataset.jump) {
      e.preventDefault();
      let el = document.getElementById(t.dataset.jump);
      if (!el) {
        state.tab = "all"; state.subType = "전체"; state.region = "전체 지역"; state.onlyNew = state.onlyHot = state.onlyStar = false;
        ["onlyNew", "onlyHot", "onlyStar"].forEach((k) => ($("#" + k).checked = false));
        renderSubs(); renderTabs(); renderNews();
        el = document.getElementById(t.dataset.jump);
      }
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
      }
      return;
    }
    if (t.dataset.id) { state.tab = t.dataset.id; renderTabs(); renderNews(); }
    else if (t.dataset.t) { state.subType = t.dataset.t; renderSubs(); }
    else if (t.dataset.star) {
      const id = t.dataset.star;
      stars.has(id) ? stars.delete(id) : stars.add(id);
      store.set("alzza.stars", [...stars]);
      renderTabs(); renderNews();
    } else if (t.dataset.read) {
      reads.add(t.dataset.read);
      store.set("alzza.reads", [...reads].slice(-2000));
      t.closest(".item").classList.add("read");
    }
  });
  document.addEventListener("change", (e) => {
    if (e.target.id === "regionSel") { state.region = e.target.value; renderSubs(); }
    if (e.target.id === "sortSel") { state.sort = e.target.value; renderSubs(); }
  });
  let timer;
  $("#q").addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = e.target.value.trim(); renderSchedule(); renderInterest(); renderSubs(); renderTabs(); renderNews(); }, 150);
  });
  ["onlyNew", "onlyHot", "onlyStar"].forEach((k) =>
    $("#" + k).addEventListener("change", (e) => { state[k] = e.target.checked; renderTabs(); renderNews(); }));

  // 과거 날짜 보기: 아카이브 스크립트를 동적으로 로드 (file:// 에서도 동작)
  $("#archive").addEventListener("change", (e) => {
    const s = document.createElement("script");
    s.src = `data/archive/${e.target.value}.js?_=${Date.now()}`;
    s.onload = () => { data = window.SITE_DATA; state.subType = "전체"; state.region = "전체 지역"; renderAll(); s.remove(); };
    document.body.appendChild(s);
  });

  renderAll();
})();

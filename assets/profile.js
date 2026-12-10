/* 내 프로필 → 맞춤 필터. 프로필은 이 브라우저(localStorage)에만 저장되고 서버로 보내지 않는다.
 *
 * 숨기는 기준 (프로필 값에서 자동 도출, 화면의 "적용 규칙"에도 그대로 표시)
 *  1) 지역(region): 관심 지역 밖 공고·기사 (청약홈 지역값 / 제목의 지역명)
 *  2) 소득·주택(income/house): 소득 상한이 있는 공공임대·정책대출, 유주택이면 무주택 전용 소식
 *  3) 평형(area): 주택형이 전부 희망 전용면적 미만인 공고 (단, 시장 관심도가 높은 공고는 평형과 무관하게 포함)
 *  4) 대상(target): 나이·자녀 나이에 맞지 않는 대상 한정 소식 (청년·신혼·신생아·고령자 등)
 *     단, "일반공급·무순위·다자녀" 처럼 폭넓게 신청 가능한 표현이 함께 있으면 숨기지 않는다.
 */
window.Profile = (function () {
  "use strict";
  const KEY = "alzza.profile.v2";
  const DEFAULT = {
    on: false, home: "", metro: ["서울", "경기", "인천"], allRegions: false,
    household: 1, age: "30대 초중반", kids: "",
    houseless: true, houselessYears: 0, accountYears: 0,
    incomeEok: 0, areaMin: 0, hotScore: 50,
  };
  const AGE_BANDS = [["20대", 20], ["30대 초중반", 30], ["30대 후반", 37], ["40대 초반", 40], ["40대 중반", 44], ["40대 후반", 47], ["50대", 50], ["60대 이상", 60]];
  const METRO_ALL = ["서울", "경기", "인천"];
  // 화면에서 고르는 관심 지역. 광역시·특별자치시는 둘러싼 도에 포함한다 (PARENT). 제주는 '전국'에서만 보인다.
  const REGION_OPTIONS = ["서울", "경기", "인천", "강원", "충남", "충북", "경북", "경남", "전북", "전남"];
  const PARENT = { 부산: "경남", 울산: "경남", 대구: "경북", 광주: "전남", 대전: "충남", 세종: "충남" };
  const groupOf = (r) => PARENT[r] || r;
  // 제목에서 지역을 알아보는 단어. 하나라도 걸리면 그 지역 소식으로 본다.
  const REGIONS = {
    서울: ["서울", "송파", "강남", "서초", "강동", "마포", "용산", "성동", "노원", "강북", "동작", "영등포", "양천", "위례", "잠실", "둔촌"],
    경기: ["경기", "과천", "성남", "하남", "수원", "용인", "고양", "안양", "화성", "평택", "파주", "김포", "남양주", "의왕", "광명", "구리",
      "시흥", "안산", "부천", "오산", "의정부", "양주", "동탄", "판교", "분당", "일산", "광교", "다산", "별내", "위례"],
    인천: ["인천", "송도", "청라", "검단", "영종"],
    강원: ["강원", "춘천", "원주", "강릉", "속초"],
    충남: ["충남", "천안", "아산", "당진", "서산", "대전", "세종"],
    충북: ["충북", "청주", "충주", "제천"],
    경북: ["경북", "포항", "구미", "경산", "대구"],
    경남: ["경남", "창원", "김해", "진주", "거제", "부산", "울산"],   // '양산'은 대량생산 뜻과 겹쳐 제외
    전북: ["전북", "전주", "익산", "군산"],
    전남: ["전남", "목포", "여수", "순천", "광양"],   // 광주는 regionsIn 에서 따로 ('경기 광주'와 구분)
    제주: ["제주"],
  };
  // 이 표현이 있으면 폭넓게 신청 가능한 소식으로 보고 '대상 불일치'로 숨기지 않는다
  const KEEP = ["다자녀", "분양정보", "일반공급", "무순위", "1순위", "가점", "무주택", "생애최초", "전 연령", "누구나"];
  // 부부합산 연소득 상한(만원, 4인 가구 기준 대략치 — 제도 개편으로 달라질 수 있음). 소득이 이보다 높으면 신청 불가로 본다.
  const INCOME_CAPS = [["영구임대", 5000], ["국민임대", 8000], ["행복주택", 12000], ["매입임대", 10000], ["장기안심주택", 8000],
    ["디딤돌", 6000], ["버팀목", 5000], ["보금자리론", 10000]];
  // 유주택자에게는 해당 없는 소식
  const HOUSELESS_ONLY = ["무순위", "줍줍", "잔여세대", "생애최초", "행복주택", "국민임대", "영구임대", "매입임대", "공공분양", "뉴홈"];
  const REASON_LABEL = { region: "지역", income: "소득", house: "유주택", area: "평형", target: "대상" };

  let p = load();
  let hot = new Map();   // 공고 id → 시장 관심도 점수 (0~100, 그날 추적 단지 사이의 상대값)
  let onChange = () => {};

  function load() {
    try { return Object.assign({}, DEFAULT, JSON.parse(localStorage.getItem(KEY)) || {}); } catch { return Object.assign({}, DEFAULT); }
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(p)); } catch { /* ignore */ } }

  const ageMin = () => (AGE_BANDS.find(([l]) => l === p.age) || [0, 0])[1];
  const selected = () => new Set(p.allRegions ? Object.keys(REGIONS) : p.metro);
  const isHot = (s) => p.hotScore > 0 && (hot.get(s.id) || 0) >= p.hotScore;
  const kidAges = () => String(p.kids || "").split(/[^\d]+/).filter(Boolean).map(Number);

  /** 청약 가점 (84점 만점). 부양가족은 '가구원 수 - 1'(배우자·자녀)로 가정한다. */
  function score() {
    const y = Number(p.houselessYears) || 0, a = Number(p.accountYears) || 0;
    const house = !p.houseless ? 0 : y < 1 ? 2 : Math.min(32, 2 + 2 * Math.floor(y));
    const dep = 5 + 5 * Math.min(6, Math.max(0, p.household - 1));
    const acc = a < 0.5 ? 1 : a < 1 ? 2 : Math.min(17, 2 + Math.floor(a));
    return { house, dep, acc, total: house + dep + acc };
  }

  function excludeWords() {
    const age = ageMin(), kids = kidAges(), w = [];
    if (age >= 40) w.push("청년", "사회초년생", "대학생");
    if (p.household >= 3) w.push("1인가구", "1인 가구", "신혼", "예비부부");
    const youngest = kids.length ? Math.min(...kids) : null;
    if (youngest === null ? age >= 45 : youngest >= 8) w.push("신생아", "영유아", "출산", "임산부", "어린이집", "유치원");
    if (age < 65) w.push("고령자", "어르신", "노인", "시니어", "실버");
    return w;
  }
  /** 소득·주택 때문에 신청 자체가 불가능한 소식의 단어 → [단어, 이유] */
  function hardWords() {
    const w = [], income = (Number(p.incomeEok) || 0) * 10000;
    if (income > 0) INCOME_CAPS.forEach(([word, cap]) => { if (income > cap) w.push([word, "income"]); });
    if (!p.houseless) HOUSELESS_ONLY.forEach((word) => w.push([word, "house"]));
    return w;
  }

  function regionsIn(text) {
    text = text.replace(/원주민|대전환/g, "");   // 지명과 겹치는 일반 단어
    const hit = Object.keys(REGIONS).filter((r) => REGIONS[r].some((w) => text.includes(w)));
    if (text.includes("광주") && !text.includes("경기")) hit.push("전남");   // '경기 광주'와 구분
    if (text.includes("수도권")) hit.push(...METRO_ALL);
    return hit;
  }

  /** 제목 등 텍스트가 맞춤 대상이 아니면 이유, 맞으면 null */
  function reason(text) {
    if (!p.on) return null;
    if (!p.allRegions) {
      const hit = regionsIn(text), sel = selected();
      if (hit.length && !hit.some((r) => sel.has(r))) return "region";
    }
    const hard = hardWords().find(([w]) => text.includes(w));
    if (hard) return hard[1];
    if (!KEEP.some((w) => text.includes(w)) && excludeWords().some((w) => text.includes(w))) return "target";
    return null;
  }

  /** 주택형(전용면적 ㎡) 목록: '084.8903A' → 84.89. 읽을 수 없으면 제외 */
  const areaOf = (m) => parseFloat(m.type);
  const fits = (m) => areaOf(m) >= p.areaMin - 1;   // 84㎡형이 83.9 처럼 표기되는 경우를 허용

  function sub(s) {
    if (!p.on) return null;
    if (!p.allRegions && s.region && !selected().has(groupOf(s.region))) return "region";
    const r = reason(s.name || "");
    if (r && r !== "region") return r;
    const sizes = (s.models || []).map(areaOf).filter((a) => a > 0);
    if (p.areaMin > 0 && sizes.length && !sizes.some((a) => a >= p.areaMin - 1) && !isHot(s)) return "area";
    return null;
  }
  const story = (n) => reason([n.title, ...(n.others || []).map((o) => o.title)].join(" "));
  function sched(x, subs) {
    if (x.origin === "공식") { const s = subs.find((q) => q.id === x.ref); if (s) return sub(s); }
    return reason(x.name || "");
  }
  function interest(r, subs) {
    if (r.ref && r.ref.startsWith("a-")) { const s = subs.find((q) => "a-" + q.id === r.ref); if (s) return sub(s); }
    return reason(r.name || "");
  }

  /** 공고 카드에 붙이는 내 조건 기준 안내 (문자열 배열) */
  function notes(s) {
    if (!p.on || s.type !== "APT 분양") return [];
    const out = [];
    const home = (p.home || "").trim().split(/\s+/)[0];
    if (METRO_ALL.includes(home) && s.region) {
      if (s.region === home) out.push(`📍 ${home} 거주자 → 해당지역 우선공급 대상 (거주기간 요건은 공고 확인)`);
      else if (METRO_ALL.includes(s.region)) out.push(`📍 ${home} 거주자 → ${s.region} 단지는 해당 시·군 거주자 다음 순위인 수도권 기타지역 (공고 확인)`);
    }
    const fit = (s.models || []).filter((m) => p.areaMin > 0 && fits(m));
    if (isHot(s)) out.push(`🔥 시장 관심도 ${hot.get(s.id)}점${p.areaMin > 0 && !fit.length ? ` — 희망 평형(전용 ${p.areaMin}㎡↑) 밖이지만 관심이 커서 포함` : ""}`);
    if (fit.length) {
      const n = fit.reduce((a, m) => a + (m.count || 0), 0);
      out.push(`📐 희망 평형(전용 ${p.areaMin}㎡↑) ${fit.length}개 주택형${n ? ` · ${n}세대` : ""}: ${fit.slice(0, 3).map((m) => m.type.trim()).join(", ")}${fit.length > 3 ? " 외" : ""}`);
    }
    const minors = kidAges().filter((a) => a < 19).length;
    if (minors >= 2) {
      const hi = (Number(p.incomeEok) || 0) >= 1.5;
      out.push(`👨‍👩‍👧‍👦 다자녀 특별공급: 미성년 자녀 ${minors}명 → 2자녀 이상 기준 충족${hi ? `. 다만 특별공급은 소득·자산 기준이 따로 있어 연 ${p.incomeEok}억은 초과 가능성이 있음` : ". 특별공급은 소득·자산 기준이 따로 있으니 확인 필요"} (공고 확인)`);
    }
    if (s.detail_type === "민영" && s.region) {
      const sc = score().total;
      if (s.overheated) out.push(`🎯 투기과열지구: 세대주·5년 내 당첨 이력 없음 확인. 전용 85㎡ 이하는 가점제 비중이 가장 높아 내 가점 ${sc}점으로 경쟁 (비율은 공고 확인)`);
      else if (s.regulated) out.push(`🎯 조정대상지역: 전용 85㎡ 이하 가점제 비중이 높은 편 — 내 가점 ${sc}점 (비율은 공고 확인)`);
    }
    return out;
  }

  /** 렌더링 전에 호출: 시장 관심도를 공고와 연결 */
  function setData(data) {
    hot = new Map((data.interest || []).filter((r) => r.ref && r.ref.startsWith("a-")).map((r) => [r.ref.slice(2), r.score]));
  }

  /** 화면에 표시 중인 데이터 중 숨겨진 건수 */
  function tally(data) {
    const t = { sub: 0, news: 0, sched: 0, interest: 0, region: 0, income: 0, house: 0, area: 0, target: 0 };
    const count = (key, r) => { if (r) { t[key]++; t[r]++; } };
    const subs = data.subscriptions || [];
    subs.forEach((s) => count("sub", sub(s)));
    data.categories.forEach((c) => c.items.forEach((n) => count("news", story(n))));
    (data.schedule || []).forEach((x) => count("sched", sched(x, subs)));
    (data.interest || []).forEach((r) => count("interest", interest(r, subs)));
    return t;
  }

  /** 요약용 관심 지역 표시: 4곳 이상이면 '서울·경기·인천 외 N' */
  const regionLabel = () => p.allRegions ? "전국" : p.metro.length > 3 ? `${p.metro.slice(0, 3).join("·")} 외 ${p.metro.length - 3}` : p.metro.join("·");
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function rulesHtml() {
    const sel = p.allRegions ? "전국" : (p.metro.join("·") || "선택 없음");
    const ex = excludeWords(), hard = hardWords(), sc = score();
    const hardTxt = hard.length ? hard.map(([w, r]) => `'${esc(w)}'(${REASON_LABEL[r]})`).join(" ") : "없음";
    return `<li><b>지역</b> ${esc(sel)} 밖의 공고·기사를 숨김${p.allRegions ? " (전국 선택 시 지역 필터 꺼짐)" : ""}</li>
      <li><b>소득·주택</b> 신청 자격이 안 되는 소식을 숨김: ${hardTxt}${p.incomeEok ? ` <span class="muted">(연 ${p.incomeEok}억 원, 4인 가구 소득상한 대략치와 비교)</span>` : ""}</li>
      <li><b>평형</b> ${p.areaMin > 0 ? `주택형이 모두 전용 ${p.areaMin}㎡ 미만인 공고를 숨김${p.hotScore > 0 ? ` — 단 시장 관심도 ${p.hotScore}점 이상이면 평형과 무관하게 포함` : ""}` : "사용 안 함"}</li>
      <li><b>대상</b> 제목에 ${ex.map((w) => `'${esc(w)}'`).join(" ")} 이(가) 있으면 숨김 — 단 ${KEEP.map((w) => `'${w}'`).join(" ")} 가 함께 있으면 유지</li>
      <li><b>다자녀</b> 미성년 자녀 ${kidAges().filter((a) => a < 19).length}명 — 다자녀 특별공급은 <b>2자녀 이상</b> 기준으로 안내 (소식은 숨기지 않음)</li>
      <li><b>청약가점</b> ${sc.total}점 = 무주택기간 ${sc.house} + 부양가족 ${sc.dep} + 통장 ${sc.acc} <span class="muted">(부양가족은 가구원 수-1로 가정. 숨김 기준이 아니라 카드 안내에만 사용)</span></li>
      <li class="muted">소득 상한은 제도 개편·가구원 수에 따라 달라지는 대략치입니다. 숨겨진 소식이 의심되면 '맞춤 필터 적용'을 끄고 확인하세요. 최종 자격은 모집공고문 기준입니다.</li>
      <li id="profWhy" class="muted"></li>`;
  }

  function mount(el, cb) {
    onChange = cb;
    const num = (n, label, extra) => `<label>${label}<input name="${n}" type="number" ${extra}></label>`;
    el.innerHTML = `<div class="prof-bar">
      <details class="fold" id="foldProfile">
        <summary class="block-head"><h2>👤 내 맞춤 필터 <small id="profSum"></small></h2></summary>
        <form id="profForm" class="prof-form">
          <label>거주지<input name="home" type="text" maxlength="20" placeholder="예: 서울 마포구"></label>
          ${num("household", "가구원 수", 'min="1" max="10"')}
          <label>연령대<select name="age">${AGE_BANDS.map(([l]) => `<option>${l}</option>`).join("")}</select></label>
          <label>자녀 나이(쉼표)<input name="kids" type="text" maxlength="20" placeholder="예: 5, 8"></label>
          <label class="chk"><input type="checkbox" name="houseless">무주택</label>
          ${num("houselessYears", "무주택기간(년)", 'min="0" max="60"')}
          ${num("accountYears", "청약통장 가입(년)", 'min="0" max="60" step="0.5"')}
          ${num("incomeEok", "부부합산 연소득(억 원)", 'min="0" max="50" step="0.1"')}
          ${num("areaMin", "희망 전용면적(㎡ 이상)", 'min="0" max="300"')}
          ${num("hotScore", "관심도 N점↑는 평형 무관(0=끔)", 'min="0" max="100"')}
          <fieldset><legend>관심 지역</legend>
            ${REGION_OPTIONS.map((r) => `<label class="chk"><input type="checkbox" name="metro" value="${r}">${r}</label>`).join("")}
            <label class="chk"><input type="checkbox" name="allRegions">전국</label></fieldset>
          <div class="prof-actions"><button type="submit" class="primary">저장</button><button type="button" id="profReset">기본값(내 정보)으로</button></div>
        </form>
        <ul class="prof-rules" id="profRules"></ul>
      </details>
      <label class="prof-on"><input type="checkbox" id="profOn"> 맞춤 필터 적용</label></div>`;
    const f = el.querySelector("#profForm");
    const fill = () => {
      ["home", "household", "age", "kids", "houselessYears", "accountYears", "incomeEok", "areaMin", "hotScore"].forEach((k) => (f[k].value = p[k]));
      f.houseless.checked = p.houseless;
      f.querySelectorAll("[name=metro]").forEach((c) => (c.checked = p.metro.includes(c.value)));
      f.allRegions.checked = p.allRegions;
      el.querySelector("#profOn").checked = p.on;
      el.querySelector("#profRules").innerHTML = rulesHtml();
    };
    const clamp = (v, lo, hi, d) => { const n = parseFloat(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };
    fill();
    f.addEventListener("submit", (e) => {
      e.preventDefault();
      p = Object.assign(p, {
        home: f.home.value.trim(),
        household: Math.round(clamp(f.household.value, 1, 10, 1)),
        age: f.age.value,
        kids: f.kids.value.trim(),
        houseless: f.houseless.checked,
        houselessYears: clamp(f.houselessYears.value, 0, 60, 0),
        accountYears: clamp(f.accountYears.value, 0, 60, 0),
        incomeEok: clamp(f.incomeEok.value, 0, 50, 0),
        areaMin: Math.round(clamp(f.areaMin.value, 0, 300, 0)),
        hotScore: Math.round(clamp(f.hotScore.value, 0, 100, 0)),
        metro: [...f.querySelectorAll("[name=metro]:checked")].map((c) => c.value),
        allRegions: f.allRegions.checked,
      });
      save(); fill(); onChange();
    });
    el.querySelector("#profReset").addEventListener("click", () => { p = Object.assign({}, DEFAULT); save(); fill(); onChange(); });
    el.querySelector("#profOn").addEventListener("change", (e) => { p.on = e.target.checked; save(); fill(); onChange(); });
  }

  /** 요약 문구 갱신 (렌더링마다 호출) */
  function renderSummary(data) {
    const sum = document.getElementById("profSum");
    if (!sum) return;
    const kids = kidAges();
    const me = [p.home, `${p.household}인 가구${kids.length ? `(자녀 ${kids.length})` : ""}`, p.age, `가점 ${score().total}점`,
      p.areaMin > 0 ? `전용 ${p.areaMin}㎡↑` : "", regionLabel()].filter(Boolean).join(" · ");
    if (!p.on) { sum.textContent = `${me} · 필터 꺼짐`; return; }
    const t = tally(data), hidden = t.sub + t.news + t.sched + t.interest;
    sum.textContent = `${me} · 숨김 ${hidden}건 (공고 ${t.sub} · 소식 ${t.news} · 일정 ${t.sched} · 관심도 ${t.interest})`;
    const why = document.getElementById("profWhy");
    if (why) why.textContent = "숨긴 이유(중복 포함): " + Object.keys(REASON_LABEL).map((k) => `${REASON_LABEL[k]} ${t[k]}`).join(" · ");
  }

  return { get: () => p, on: () => p.on, setData, sub, story, sched, interest, notes, mount, renderSummary };
})();

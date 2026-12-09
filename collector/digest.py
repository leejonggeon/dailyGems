"""뉴스 묶기(중복 제거) + 제목/요약문에서 핵심 정보 추출.

- cluster_news: 같은 소식을 다룬 기사들을 하나의 '소식'으로 묶는다.
- extract_facts: 묶인 기사들의 제목을 합쳐 접수일·공급·분양가·시세차익·경쟁률·자격 키워드 등을 뽑는다.
- match_guides: config의 eligibility_guides 중 해당하는 기본 자격요건 안내를 붙인다.

규칙 기반이라 기사 원문을 읽지 않으며, 추출 값은 '참고용'이다.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter

# --------------------------------------------------------------------------- 묶기

_QUOTED_RE = re.compile(r"[‘'\"“「『]([^‘'\"“”’」』]{3,30})[’'\"”」』]")
_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)
# 같은 뜻 다른 표현 → 하나로 (묶기 정확도 향상용)
_SYNONYMS = [
    (re.compile(r"알아서\s*신청|대신\s*신청|자동\s*신청|신청까지\s*대신|신청도\s*자동"), "자동신청"),
    (re.compile(r"계약\s*취소분?|계약취소주택"), "계약취소"),
    (re.compile(r"혜택\s*알리미"), "혜택알리미"),
]
_NUMTOKEN_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(만)?\s*(\d[\d,]*)?\s*(천)?\s*(억|만호|천호|세대|가구|호|개|명|%p|%|대\s*1|:1)")
_UNIT_ALIAS = {"세대": "호", "가구": "호", "만호": "호", "천호": "호", "대1": ":1"}


def _squash(text: str) -> str:
    return _PUNCT_RE.sub("", text)


def _norm(title: str) -> str:
    t = re.sub(r"^\s*\[[^\]]{1,20}\]\s*", "", title)          # [청약 브리핑] 같은 머리말
    t = re.sub(r"\s*[:｜|ㅣ]\s*[^:｜|ㅣ]{2,15}$", "", t)          # ': 부동산', '｜매체명' 꼬리
    t = re.sub(r"\d{4}년|\d{1,2}월|\d{1,2}일|\d{1,2}/\d{1,2}", " ", t)  # 날짜는 소식 구분에 쓰지 않음
    for rx, rep in _SYNONYMS:
        t = rx.sub(rep, t)
    return _squash(t)


def _quoted(title: str) -> set[str]:
    """따옴표 안 고유명사(단지명 등). 숫자가 있거나 문장형('~나온다')인 인용문은 제외."""
    out = set()
    for m in _QUOTED_RE.findall(title):
        if re.search(r"[?!…]", m):
            continue
        q = _squash(m)
        if len(q) < 4 or re.search(r"\d", q) or re.search(r"(다|요|까|죠|나|자)$", q):
            continue
        out.add(q)
    return out


def _numtokens(title: str) -> set[str]:
    """소식을 특정하는 숫자를 표기 통일해서 뽑는다.
    '5.6만호' = '5만6천호' = '5만 6000가구' → '56000호', '7,000호' = '7천가구' → '7000호'.
    한 자리 수량(1가구 등)은 흔해서 제외.
    """
    out = set()
    for m in _NUMTOKEN_RE.finditer(title):
        head, man, tail, cheon, unit = m.groups()
        unit = re.sub(r"\s+", "", unit)
        try:
            v = float(head.replace(",", ""))
            if man or unit == "만호":
                v = v * 10000 + (float(tail.replace(",", "")) * (1000 if cheon else 1) if tail else 0)
            elif cheon or unit == "천호":
                v *= 1000
        except ValueError:
            continue
        unit = _UNIT_ALIAS.get(unit, unit)
        if unit in ("호", "개", "명") and v < 10:
            continue
        out.add(f"{v:g}{unit}")
    return out


def _longest_common(a: str, b: str) -> int:
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def cluster_news(items: list[dict], threshold: float = 0.3) -> list[list[dict]]:
    """같은 소식끼리 묶는다. items 순서(카테고리 우선순위·최신순)를 유지.

    유사도 = 글자 3-gram TF-IDF 코사인. 흔한 표현('1순위 청약')은 가중치가 낮고
    고유명사('천안라크원')는 높아서, 단어 목록 없이도 소식 단위로 묶인다.
    """
    n = len(items)
    norms = [_norm(it["title"]) for it in items]
    grams = [{s[i:i + 3] for i in range(len(s) - 2)} for s in norms]
    df = Counter(g for gs in grams for g in gs)
    vec = [{g: math.log(n / df[g]) for g in gs} for gs in grams]
    length = [math.sqrt(sum(w * w for w in v.values())) or 1.0 for v in vec]
    quoted = [_quoted(it["title"]) for it in items]
    nums = [_numtokens(it["title"]) for it in items]

    def cos(i: int, j: int) -> float:
        a, b = vec[i], vec[j]
        if len(a) > len(b):
            a, b = b, a
        return sum(w * b[g] for g, w in a.items() if g in b) / (length[i] * length[j])

    def name_match(i: int, j: int) -> bool:
        """한쪽의 따옴표 단지명이 다른 쪽 제목에 그대로 들어 있으면 같은 소식."""
        return any(len(x) >= 5 and x in norms[j] for x in quoted[i]) or             any(len(y) >= 5 and y in norms[i] for y in quoted[j])

    def same(i: int, j: int) -> bool:
        qi, qj = quoted[i], quoted[j]
        if name_match(i, j):
            return True
        if qi and qj:
            if qi & qj or any(len(x) >= 5 and len(y) >= 5 and (x in y or y in x) for x in qi for y in qj):
                return True  # 같은 단지명 ('청량리 롯데캐슬' ⊂ '청량리 롯데캐슬 하이루체')
            return False  # 서로 다른 단지명
        c = cos(i, j)
        if c >= threshold:
            return True
        # 같은 숫자(8.4억, 138세대, 0.35%p 등)를 2개 이상 공유하면 표현이 달라도 같은 소식
        return c >= 0.1 and len(nums[i] & nums[j]) >= 2

    # 1차: 대표(첫 기사)와 같거나, 구성원 2개 이상과 같을 때만 합류 → 연쇄 오병합 방지
    groups: list[list[int]] = []
    for i in range(n):
        for g in groups:
            if same(i, g[0]) or sum(same(i, j) for j in g[1:8]) >= 2:
                g.append(i)
                break
        else:
            groups.append([i])

    # 2차: 평균 유사도가 높은 그룹끼리 병합 (같은 소식이 두 그룹으로 갈라진 경우)
    def avg_cos(a: list[int], b: list[int]) -> float:
        pairs = [(i, j) for i in a[:6] for j in b[:6]]
        return sum(cos(i, j) for i, j in pairs) / len(pairs)

    merged = True
    while merged:
        merged = False
        for x in range(len(groups)):
            for y in range(x + 1, len(groups)):
                qa = set().union(*(quoted[i] for i in groups[x]))
                qb = set().union(*(quoted[i] for i in groups[y]))
                if qa and qb and not (qa & qb) and not any(x in y or y in x for x in qa for y in qb):
                    continue
                ac = avg_cos(groups[x], groups[y])
                num_link = any(len(nums[i] & nums[j]) >= 2 or (len(nums[i] & nums[j]) >= 1 and cos(i, j) >= 0.2)
                               for i in groups[x] for j in groups[y])
                names = any(name_match(i, j) for i in groups[x] for j in groups[y])
                if ac >= 0.25 or names or (ac >= 0.08 and num_link):
                    groups[x].extend(groups.pop(y))
                    merged = True
                    break
            if merged:
                break
    return [[items[i] for i in g] for g in groups]


# --------------------------------------------------------------------------- 추출

NUM = r"(\d+(?:[.,]\d+)?)"
WEEKDAY = "월화수목금토일"


def _f(x: str) -> float:
    return float(x.replace(",", ""))


def _fmt_eok(v: float) -> str:
    return f"{v:g}억"


def _resolve_day(month: int | None, day: int, base: dt.date) -> dt.date | None:
    try:
        if month:
            d = dt.date(base.year, month, day)
            if (base - d).days > 180:  # 연말에 1월 일정 언급
                d = dt.date(base.year + 1, month, day)
            return d
        d = dt.date(base.year, base.month, day)
        if (base - d).days > 15:  # '3일 접수'인데 기사일이 28일이면 다음 달
            m = base.month % 12 + 1
            d = dt.date(base.year + (base.month == 12), m, day)
        return d
    except ValueError:
        return None


_DATE_PATTERNS = [
    # 12월 9~10일 / 12월 9일 / 12/7)
    (re.compile(r"(\d{1,2})월\s*(\d{1,2})\s*(?:일)?\s*[~∼-]\s*(\d{1,2})일"), "range_md"),
    (re.compile(r"(\d{1,2})\s*[~∼-]\s*(\d{1,2})일"), "range_d"),
    (re.compile(r"(\d{1,2})월\s*(\d{1,2})일"), "md"),
    (re.compile(r"(?<![\d.])(\d{1,2})/(\d{1,2})\)"), "md"),
    (re.compile(r"(?:오늘|금일)\s*(?:\((\d{1,2})일\))?"), "today"),
    (re.compile(r"내달\s*(\d{1,2})일"), "next_month"),
    (re.compile(r"(?<![\d.~월])(\d{1,2})일"), "d"),
]
_EVENT_WORDS = {
    "winner": ("당첨자 발표", "당첨 발표", "당첨자발표"),
    "contract": ("계약",),
    "receipt": ("청약", "접수", "줍줍", "모집", "신청", "1순위", "2순위", "특별공급", "무순위"),
}


def _event_for(text: str, end: int) -> str | None:
    window = re.sub(r"계약\s*취소", "", text[end:end + 16])
    head = window.lstrip()
    if head.startswith("까지") or ("마감" in window and "청약" not in window and "순위" not in window):
        return "deadline"
    if head.startswith(("부터", "시행", "도입")):
        return "start"
    for ev in ("winner", "contract", "receipt"):
        if any(w in window for w in _EVENT_WORDS[ev]):
            return ev
    return None


def extract_dates(titles: list[tuple[str, dt.date]]) -> dict:
    """{'receipt': (start, end), 'winner': date} 중 발견된 것."""
    found: dict[str, list[tuple[dt.date, dt.date]]] = {}
    for text, base in titles:
        taken: list[tuple[int, int]] = []
        for rx, kind in _DATE_PATTERNS:
            for m in rx.finditer(text):
                if any(s <= m.start() < e for s, e in taken):
                    continue
                if kind == "today" and m.group(0).strip() in ("오늘", "금일") and not _event_for(text, m.end()):
                    continue
                ev = _event_for(text, m.end())
                if kind == "md" and ev is None and "/" in m.group(0):
                    ev = "receipt"  # '(’26. 12/2)' 형태는 대개 청약일
                if not ev:
                    continue
                g = m.groups()
                if kind == "range_md":
                    s, e = _resolve_day(int(g[0]), int(g[1]), base), _resolve_day(int(g[0]), int(g[2]), base)
                elif kind == "range_d":
                    s, e = _resolve_day(None, int(g[0]), base), _resolve_day(None, int(g[1]), base)
                elif kind == "md":
                    s = e = _resolve_day(int(g[0]), int(g[1]), base)
                elif kind == "today":
                    s = e = _resolve_day(None, int(g[0]), base) if g[0] else base
                elif kind == "next_month":
                    m2 = base.month % 12 + 1
                    s = e = _resolve_day(m2, int(g[0]), dt.date(base.year + (base.month == 12), m2, 1))
                else:
                    s = e = _resolve_day(None, int(g[0]), base)
                if s and e and s <= e and (e - s).days <= 31:
                    found.setdefault(ev, []).append((s, e))
                    taken.append((m.start(), m.end()))
    out = {}
    for ev, spans in found.items():
        # 가장 많이 언급된 날짜를 채택 (기사마다 다르게 적는 오타 방지)
        best = max(set(spans), key=lambda x: (spans.count(x), x[1] - x[0]))
        out[ev] = best
    return out


_GAIN_PATTERNS = [
    re.compile(NUM + r"\s*억\s*(?:원\s*)?(?:짜리\s*)?로또"),
    re.compile(r"차익\s*(?:만|은|이|도)?\s*(?:최대|약|무려)?\s*" + NUM + r"\s*억"),
    re.compile(r"(?:최대\s*)?" + NUM + r"\s*억\s*(?:원\s*)?(?:대\s*)?(?:의\s*)?(?:시세\s*)?차익"),
]
_PRICE_PATTERNS = [
    re.compile(r"분양가\s*(?:는|가)?\s*(?:약)?\s*" + NUM + r"\s*억"),
    re.compile(r"(?:가|에)\s*" + NUM + r"\s*억\s*원?\s*대?\s*(?:에|로)?\s*(?:나온|나와|공급|분양)"),
    re.compile(NUM + r"\s*억\s*원?\s*대\s*(?:무순위|줍줍|공급|분양|청약|에)"),
    re.compile(NUM + r"\s*억\s*원?\s*대?\s*(?:로|에)\s*(?:나온|나와|등장|공급)"),
    re.compile(r"(?:국평|전용\s*\d+㎡|\d+평)\s*" + NUM + r"\s*억\s*원?\s*대"),
]
_MARKET_PATTERNS = [
    re.compile(NUM + r"\s*억\s*(?:원\s*)?(?:대\s*)?(?:짜리\s*)?(?:아파트|신축)?\s*(?:가|이)\s*\d+(?:\.\d+)?\s*억"),
    re.compile(r"시세\s*(?:는|가)?\s*" + NUM + r"\s*억"),
]
_PAIR_RE = re.compile(NUM + r"\s*억\s*(?:원\s*)?(?:대\s*)?(?:짜리\s*)?(?:아파트|신축)?\s*(?:가|이)\s*" + NUM + r"\s*억")
_SUPPLY_RE = re.compile(r"(?<![\d.])(\d[\d,.]*\s*만?\s*\d*\s*천?)\s*(가구|세대|호)(?!\s*[가-힣]*(?:타운|선|점|기))")
_RATE_RE = re.compile(NUM + r"\s*(?:대\s*1|:\s*1)(?!\d)")
_AREA_RE = re.compile(r"(?:전용\s*)?(\d{2,3}(?:\.\d+)?)\s*㎡|(\d{2})\s*평(?!균)|(국평)")
_RENT_RE = re.compile(r"시세\s*(?:의\s*)?(\d{2})\s*(?:~|∼|-)\s*(\d{2})\s*%")
_RATE_CHANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*[pP]\s*(?:추가\s*)?(인하|인상|↓|↑|내|올)")
_DISCOUNT_RE = re.compile(r"(\d{1,3})\s*%\s*(?:할인|감면|깎|저렴)")
_MONEY_RE = re.compile(r"(?<![억\d,])(\d[\d,]*)\s*만\s*원")

ELIGIBILITY_KEYWORDS = [
    ("무주택", "무주택자"), ("유주택", "유주택자 가능"), ("누구나", "누구나 신청"), ("전국", "전국 거주자"),
    ("통장 없이", "청약통장 불필요"), ("통장 불필요", "청약통장 불필요"), ("거주자", "지역 거주 요건"),
    ("현금부자", "자금 여력 필요"), ("현금", "자금 여력 필요"), ("대출 불가", "대출 제한"),
    ("청년", "청년"), ("신혼부부", "신혼부부"), ("예비부부", "예비부부"), ("중장년", "중장년"),
    ("고령자", "고령자"), ("대학생", "대학생"), ("소득", "소득 기준"), ("자산", "자산 기준"),
    ("특별공급", "특별공급"), ("다자녀", "다자녀"), ("소상공인", "소상공인"), ("저소득", "저소득층"),
    ("선착순", "선착순"), ("동·호 지정", "동·호 지정 가능"),
]


def extract_facts(texts: list[tuple[str, dt.date]]) -> dict:
    joined = " ".join(t for t, _ in texts)
    facts: dict = {}

    dates = extract_dates(texts)
    for ev, (s, e) in dates.items():
        facts[ev] = [s.isoformat(), e.isoformat()]

    gains = [_f(m.group(1)) for rx in _GAIN_PATTERNS for m in rx.finditer(joined)]
    prices = [_f(m.group(1)) for rx in _PRICE_PATTERNS for m in rx.finditer(joined)]
    prices += [_f(m.group(2)) for m in _PAIR_RE.finditer(joined)]
    markets = [_f(m.group(1)) for rx in _MARKET_PATTERNS for m in rx.finditer(joined)]
    prices = [p for p in prices if 0.5 <= p <= 100]
    if prices:
        # 가장 구체적인 값(소수점 있는 값) 우선, 없으면 최빈값
        precise = [p for p in prices if p != int(p)]
        facts["price"] = _fmt_eok(max(precise, key=precise.count) if precise else max(prices, key=prices.count))
        facts["price_value"] = max(precise, key=precise.count) if precise else max(prices, key=prices.count)
    if markets:
        facts["market"] = _fmt_eok(max(markets))
    if gains:
        facts["gain"] = _fmt_eok(max(gains))
    elif markets and prices:
        diff = max(markets) - facts["price_value"]
        if diff > 0:
            facts["gain"] = _fmt_eok(round(diff, 1))
            facts["gain_estimated"] = True

    sup = _SUPPLY_RE.findall(joined)
    if sup:
        vals = [f"{n.strip()}{unit}" for n, unit in sup]
        facts["supply"] = max(set(vals), key=vals.count)
    rates = [_f(m.group(1)) for m in _RATE_RE.finditer(joined)]
    if rates:
        facts["competition"] = f"최고 {max(rates):g}:1"
    areas = []
    for m in _AREA_RE.finditer(joined):
        if m.group(1):
            areas.append(f"{float(m.group(1)):g}㎡")
        elif m.group(2):
            areas.append(f"{m.group(2)}평")
        else:
            areas.append("국민평형(84㎡)")
    if areas:
        facts["area"] = sorted(set(areas), key=areas.index)[:3]
    rent = _RENT_RE.search(joined)
    if rent:
        facts["rent"] = f"시세 {rent.group(1)}~{rent.group(2)}%"
    rate = _RATE_CHANGE_RE.search(joined)
    if rate:
        facts["rate_change"] = f"{rate.group(1)}%p {'인하' if rate.group(2) in ('인하', '↓', '내') else '인상'}"
    disc = [int(m.group(1)) for m in _DISCOUNT_RE.finditer(joined)]
    if disc:
        facts["discount"] = f"최대 {max(disc)}% 할인"
    money = [_f(m.group(1)) for m in _MONEY_RE.finditer(joined)]
    if money:
        facts["amount"] = f"{max(money):,.0f}만원"

    elig = []
    for kw, label in ELIGIBILITY_KEYWORDS:
        if kw in joined and label not in elig:
            elig.append(label)
    if elig:
        facts["eligibility"] = elig
    facts.pop("price_value", None)
    return facts


def match_guides(text: str, guides: list[dict]) -> list[dict]:
    """제목에 키워드가 들어간 기본 자격 안내(최대 2개)."""
    out = []
    for g in guides:
        if any(k in text for k in g.get("match", [])):
            out.append({"name": g["name"], "text": g["text"]})
        if len(out) >= 2:
            break
    return out


def score_title(title: str, facts_keys: int) -> tuple:
    """대표 기사 선택: 정보가 많고 군더더기 없는 제목 우선."""
    penalty = 1 if re.search(r"[｜|:]\s*\S+$|한눈에|총정리", title) else 0
    return (facts_keys, -penalty, -abs(len(title) - 40))


_AGGREGATOR_RE = re.compile(r"\d+\s*건|한눈에|총정리|일정 정리|모음")


def is_aggregator(title: str) -> bool:
    """'분양 공고 30건 일정 한눈에' 같은 모음 기사 (개별 일정으로 쓰지 않음)."""
    return bool(_AGGREGATOR_RE.search(title))


def short_label(title: str, limit: int = 28) -> str:
    """일정표용 짧은 이름: 첫 구분자(…, |, ,) 앞부분."""
    t = re.sub(r"^\s*\[[^\]]{1,20}\]\s*", "", title)
    t = re.sub(r"[‘’'\"“”]", "", re.split(r"[…⋯｜|]|\.\.\.", t)[0]).strip()
    return t if len(t) <= limit else t[:limit - 1] + "…"

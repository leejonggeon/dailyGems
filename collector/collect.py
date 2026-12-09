"""알짜정보 데일리 - 매일 실행되는 수집기.

1) 청약홈 분양정보 API(공공데이터포털)에서 무순위/잔여세대, APT, 오피스텔·도시형 공고 수집
   - 환경변수 DATA_GO_KR_KEY (또는 .env 파일)에 인증키가 있을 때만 동작
2) Google 뉴스 RSS로 카테고리별 생활정보 기사 수집 (키 불필요)

결과: data/data.json, data/data.js (file:// 에서도 열리도록), data/archive/YYYY-MM-DD.js
외부 패키지 없이 표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import digest  # noqa: E402
import market  # noqa: E402
import sentiment  # noqa: E402
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
SEEN_FILE = DATA_DIR / "seen.json"
KST = dt.timezone(dt.timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; alzza-daily/1.0)"

APPLYHOME_BASE = "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1/"
APPLYHOME_SOURCES = [
    # (endpoint, 구분 라벨)
    ("getRemndrLttotPblancDetail", "무순위·잔여세대"),
    ("getAPTLttotPblancDetail", "APT 분양"),
    ("getUrbtyOfctlLttotPblancDetail", "오피스텔·도시형·민간임대"),
    ("getPblPvtRentLttotPblancDetail", "공공지원 민간임대"),
    ("getOPTLttotPblancDetail", "임의공급"),
]


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def now_kst() -> dt.datetime:
    return dt.datetime.now(KST)


def http_get(url: str, timeout: int = 20, retries: int = 2) -> bytes:
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            # 4xx는 재시도해도 소용없음
            if 400 <= e.code < 500:
                raise
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise last  # type: ignore[misc]


def load_env_key() -> str | None:
    key = os.environ.get("DATA_GO_KR_KEY")
    if key:
        return key.strip()
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("DATA_GO_KR_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


def item_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- 청약홈 API

def _first(row: dict, *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


class ApplyhomeAuthError(Exception):
    pass


def _odcloud(endpoint: str, key: str, params: dict) -> list[dict]:
    q = dict(params, serviceKey=key)
    url = APPLYHOME_BASE + endpoint + "?" + urllib.parse.urlencode(q)
    try:
        return json.loads(http_get(url)).get("data") or []
    except urllib.error.HTTPError as e:
        if e.code == 401:
            try:
                msg = json.loads(e.read()).get("msg", "")
            except Exception:  # noqa: BLE001
                msg = ""
            raise ApplyhomeAuthError(msg or "인증 실패") from e
        raise


def _iso(v: str) -> str:
    """청약홈 일부 엔드포인트는 날짜를 YYYYMMDD로 준다 → YYYY-MM-DD로 통일."""
    v = (v or "").strip()
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if re.fullmatch(r"\d{8}", v) else v


def _to_int(v) -> int | None:
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return None


def fetch_models(key: str, endpoint: str, manage_no: str, pblanc_no: str) -> list[dict]:
    """주택형별 면적·공급세대·분양가(만원). 필드명이 유형별로 달라 후보를 순서대로 본다."""
    mdl_ep = endpoint.replace("Detail", "Mdl")
    params = {"page": 1, "perPage": 50, "cond[HOUSE_MANAGE_NO::EQ]": manage_no}
    if pblanc_no:
        params["cond[PBLANC_NO::EQ]"] = pblanc_no
    models = []
    for r in _odcloud(mdl_ep, key, params):
        models.append({
            "type": _first(r, "HOUSE_TY", "TP", "MODEL_NO"),
            "area": _first(r, "SUPLY_AR", "EXCLUSE_AR"),
            "count": _to_int(_first(r, "SUPLY_HSHLDCO")),
            "price": _to_int(_first(r, "LTTOT_TOP_AMOUNT", "SUPLY_AMOUNT")),  # 만원
        })
    return models


def fetch_applyhome(key: str, today: dt.date) -> tuple[list[dict], dict]:
    """(공고 목록, 상태) 반환. 상태: ok / invalid_key / error"""
    since = (today - dt.timedelta(days=45)).isoformat()
    out: list[dict] = []
    errors = []
    for endpoint, label in APPLYHOME_SOURCES:
        # 공공지원 민간임대·임의공급은 조회 조건도 YYYYMMDD여야 필터가 적용된다 (ISO면 무시되어 전체 반환)
        compact = endpoint in ("getPblPvtRentLttotPblancDetail", "getOPTLttotPblancDetail")
        params = {"page": 1, "perPage": 300, "cond[RCRIT_PBLANC_DE::GTE]": since.replace("-", "") if compact else since}
        try:
            rows = _odcloud(endpoint, key, params)
        except ApplyhomeAuthError as e:
            log(f"[청약홈] 인증키 오류: {e}")
            return [], {"state": "invalid_key", "message": str(e)}
        except Exception as e:  # noqa: BLE001
            log(f"[청약홈] {label} 실패: {e}")
            errors.append(label)
            continue
        log(f"[청약홈] {label}: {len(rows)}건")
        for row in rows:
            start = _iso(_first(row, "SUBSCRPT_RCEPT_BGNDE", "RCEPT_BGNDE", "GNRL_RCEPT_BGNDE"))
            end = _iso(_first(row, "SUBSCRPT_RCEPT_ENDDE", "RCEPT_ENDDE", "GNRL_RCEPT_ENDDE", "SUBSCRPT_RCEPT_BGNDE"))
            if end and end < today.isoformat():
                continue  # 이미 마감된 공고는 제외
            manage_no = _first(row, "HOUSE_MANAGE_NO")
            pblanc_no = _first(row, "PBLANC_NO")
            out.append({
                "id": item_id("ah", endpoint, manage_no, pblanc_no),
                "_endpoint": endpoint,
                "manage_no": manage_no,
                "pblanc_no": pblanc_no,
                "type": label,
                "name": _first(row, "HOUSE_NM"),
                "detail_type": _first(row, "HOUSE_DTL_SECD_NM", "HOUSE_SECD_NM"),
                "region": _first(row, "SUBSCRPT_AREA_CODE_NM"),
                "address": _first(row, "HSSPLY_ADRES"),
                "households": _first(row, "TOT_SUPLY_HSHLDCO"),
                "notice_date": _iso(_first(row, "RCRIT_PBLANC_DE")),
                "receipt_start": start,
                "receipt_end": end,
                "winner_date": _iso(_first(row, "PRZWNER_PRESNATN_DE")),
                "contract": " ~ ".join(x for x in (_iso(_first(row, "CNTRCT_CNCLS_BGNDE")), _iso(_first(row, "CNTRCT_CNCLS_ENDDE"))) if x),
                "move_in": _first(row, "MVN_PREARNGE_YM"),
                "builder": _first(row, "CNSTRCT_ENTRPS_NM", "BSNS_MBY_NM"),
                "phone": _first(row, "MDHS_TELNO"),
                "homepage": _first(row, "HMPG_ADRES"),
                "url": _first(row, "PBLANC_URL") or "https://www.applyhome.co.kr",
                "overheated": _first(row, "SPECLT_RDN_EARTH_AT") == "Y",
                "regulated": _first(row, "MDAT_TRGET_AREA_SECD") == "Y",
                "models": [],
            })

    out.sort(key=lambda x: (x["receipt_start"] or "9999", x["name"]))
    # 주택형별 분양가 (공고당 1회 호출, 과도한 호출 방지를 위해 상한)
    for s in out[:120]:
        try:
            s["models"] = fetch_models(key, s["_endpoint"], s["manage_no"], s["pblanc_no"])
        except Exception as e:  # noqa: BLE001
            log(f"[청약홈] 주택형 조회 실패 ({s['name']}): {e}")
        time.sleep(0.15)
    for s in out:
        s.pop("_endpoint", None)
        prices = [m["price"] for m in s["models"] if m.get("price")]
        s["price_min"] = min(prices) if prices else None
        s["price_max"] = max(prices) if prices else None

    out.sort(key=lambda x: (x["receipt_start"] or "9999", x["name"]))
    status = {"state": "ok" if not errors else "partial",
              "message": ("일부 실패: " + ", ".join(errors)) if errors else ""}
    return out, status


def previous_subscriptions(today: dt.date) -> list[dict]:
    """API 실패 시 마지막 성공 데이터에서 아직 마감 안 된 공고를 재사용."""
    f = DATA_DIR / "data.json"
    if not f.exists():
        return []
    try:
        prev = json.loads(f.read_text(encoding="utf-8")).get("subscriptions") or []
    except Exception:  # noqa: BLE001
        return []
    t = today.isoformat()
    return [s for s in prev if not s.get("receipt_end") or s["receipt_end"] >= t]


_NAME_TRIM_RE = re.compile(r"\(.*?\)|\[.*?\]|[\s'\"‘’“”·]")


def attach_related_news(subs: list[dict], stories: dict[str, list[dict]]) -> None:
    """단지명이 제목에 나오는 소식을 공고 카드에 연결하고, 기사에서 뽑은 시세·차익도 붙인다."""
    all_stories = [st for items in stories.values() for st in items]
    for s in subs:
        key = _NAME_TRIM_RE.sub("", s.get("name", ""))
        s["related"], s["news_facts"] = [], {}
        if len(key) < 4:
            continue
        for st in all_stories:
            titles = [st["title"]] + [o["title"] for o in st["others"]]
            if any(key in _NAME_TRIM_RE.sub("", t) for t in titles):
                s["related"].append({"title": st["title"], "url": st["url"], "source": st["source"],
                                     "count": 1 + len(st["others"])})
                for k in ("gain", "gain_estimated", "market", "competition"):
                    if k in st["facts"] and k not in s["news_facts"]:
                        s["news_facts"][k] = st["facts"][k]
        s["related"] = s["related"][:3]


# ---------------------------------------------------------------- 뉴스 RSS

_SUFFIX_RE = re.compile(r"\s+-\s+[^-]+$")
_NORM_RE = re.compile(r"[\W_]+", re.UNICODE)


def clean_title(title: str, source: str) -> str:
    title = html.unescape(title or "").strip()
    if source and title.endswith(" - " + source):
        return title[: -len(source) - 3].strip()
    return _SUFFIX_RE.sub("", title).strip()


def norm_key(title: str) -> str:
    return _NORM_RE.sub("", title.lower())[:40]


def fetch_news(query: str, days: int) -> list[dict]:
    q = f"{query} when:{days}d"
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q)
           + "&hl=ko&gl=KR&ceid=KR:ko")
    root = ET.fromstring(http_get(url))
    items = []
    for it in root.iter("item"):
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        try:
            pub = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(KST)
        except Exception:  # noqa: BLE001
            pub = None
        items.append({
            "title": clean_title(it.findtext("title") or "", source),
            "url": it.findtext("link") or "",
            "source": source,
            "published": pub.isoformat() if pub else "",
            "query": query,
        })
    return items


def collect_news(cfg: dict) -> dict[str, list[dict]]:
    days = int(cfg.get("news_days", 7))
    limit = int(cfg.get("max_items_per_category", 30))
    hot = cfg.get("hot_keywords", [])
    exclude = cfg.get("exclude_keywords", [])
    result: dict[str, list[dict]] = {}
    seen_global: set[str] = set()  # 카테고리 간 중복 제거 (앞 카테고리 우선)
    for cat in cfg["categories"]:
        must_any = cat.get("must_any") or []
        merged: dict[str, dict] = {}
        for q in cat["queries"]:
            try:
                news = fetch_news(q, days)
            except Exception as e:  # noqa: BLE001
                log(f"[뉴스] '{q}' 실패: {e}")
                continue
            for n in news:
                if not n["title"] or any(x in n["title"] for x in exclude):
                    continue
                if must_any and not any(x in n["title"] for x in must_any):
                    continue
                k = norm_key(n["title"])
                if k in seen_global or k in merged:
                    continue
                n["id"] = item_id("news", k)
                n["hot"] = [w for w in hot if w in n["title"]]
                merged[k] = n
            time.sleep(0.4)  # 과도한 요청 방지
        items = sorted(merged.values(), key=lambda x: x["published"], reverse=True)[:limit * 2]
        seen_global.update(norm_key(i["title"]) for i in items)
        result[cat["id"]] = items
        log(f"[뉴스] {cat['name']}: {len(items)}건")
    return result


# ---------------------------------------------------------------- 소식 묶기·요약

def build_stories(news: dict[str, list[dict]], cfg: dict) -> dict[str, list[dict]]:
    """카테고리별 기사 → 중복을 묶은 '소식' 목록. 각 소식에 핵심 요약(facts)과 기본 자격 안내를 붙인다."""
    order = [c["id"] for c in cfg["categories"]]
    flat = []
    for cid in order:
        for n in news.get(cid, []):
            flat.append(dict(n, cat=cid))
    guides = cfg.get("eligibility_guides", [])
    limit = int(cfg.get("max_items_per_category", 30))
    out: dict[str, list[dict]] = {cid: [] for cid in order}

    def base_date(n: dict) -> dt.date:
        return dt.date.fromisoformat(n["published"][:10]) if n.get("published") else now_kst().date()

    for group in digest.cluster_news(flat):
        # 대표 기사: 혼자서도 정보가 많은 제목 → 최신 순
        def rank(n):
            own = digest.extract_facts([(n["title"], base_date(n))])
            has_name = bool(digest._quoted(n["title"]))
            return (2 * has_name + len(own), digest.score_title(n["title"], 0), n["published"])
        group_sorted = sorted(group, key=rank, reverse=True)
        lead = group_sorted[0]
        cat = group[0]["cat"]  # 앞 카테고리 우선
        texts = [(n["title"], base_date(n)) for n in group]
        joined = " ".join(n["title"] for n in group)
        story = {
            "id": lead["id"],
            "title": lead["title"],
            "url": lead["url"],
            "source": lead["source"],
            "published": max(n["published"] for n in group),
            "hot": sorted({h for n in group for h in n.get("hot", [])}, key=lambda h: cfg.get("hot_keywords", []).index(h)
                          if h in cfg.get("hot_keywords", []) else 99),
            "is_new": all(n.get("is_new") for n in group),
            "facts": digest.extract_facts(texts),
            "guides": digest.match_guides(joined, guides),
            "others": [{"title": n["title"], "url": n["url"], "source": n["source"], "published": n["published"]}
                       for n in sorted(group_sorted[1:], key=lambda x: x["published"], reverse=True)],
        }
        # 단지명/사업명: 대표 기사 → 나머지 기사 순으로 따옴표 안 고유명사
        names = [m.strip() for n in [lead] + group for m in digest._QUOTED_RE.findall(n["title"])
                 if digest._squash(m) in digest._quoted(n["title"])]
        if names:
            story["name"] = names[0]
        out[cat].append(story)

    for cid in order:
        out[cid] = sorted(out[cid], key=lambda x: (len(x["others"]) >= 2, x["published"]), reverse=True)[:limit]
    return out


def build_schedule(subs: list[dict], stories: dict[str, list[dict]], today: dt.date, days: int = 21) -> list[dict]:
    """공식 공고 + 기사에서 뽑은 접수 일정 중 오늘~N일 이내. 같은 단지는 공식 일정 우선."""
    t, until = today.isoformat(), (today + dt.timedelta(days=days)).isoformat()
    sched, names = [], []
    for s in subs:
        if s.get("receipt_start") and s.get("receipt_end", s["receipt_start"]) >= t and s["receipt_start"] <= until:
            sched.append({"name": s["name"], "start": s["receipt_start"], "end": s.get("receipt_end") or s["receipt_start"],
                          "kind": s["type"], "origin": "공식", "ref": s["id"]})
            names.append(_NAME_TRIM_RE.sub("", s["name"]))
    for cid, items in stories.items():
        for st in items:
            r = st["facts"].get("receipt") or st["facts"].get("deadline")
            if not r or r[1] < t or r[0] > until:
                continue
            if digest.is_aggregator(st["title"]):
                continue
            label = st.get("name") or digest.short_label(st["title"])
            key = _NAME_TRIM_RE.sub("", label)
            dup = any(key and (key in n or n in key) for n in names) or any(
                x["start"] == r[0] and x["end"] == r[1] and digest._longest_common(key, _NAME_TRIM_RE.sub("", x["name"])) >= 4
                for x in sched)
            if dup:
                continue
            sched.append({"name": label, "start": r[0], "end": r[1], "kind": cid, "origin": "기사", "ref": st["id"]})
            names.append(key)
    return sorted(sched, key=lambda x: (x["start"], x["end"]))


# ---------------------------------------------------------------- 시장 관심도

INTEREST_CATS = ("musunwi", "schedule", "public")  # 단지·공고 단위 소식이 나오는 카테고리
GAIN_WORDS = ("로또", "시세차익", "시세 차익", "차익")


def looks_like_complex(name: str, hints: list[str]) -> bool:
    """'입주자 모집', '이게 텐배거' 같은 인용구를 빼고 단지·공고 이름만 남긴다."""
    if re.search(r"[,?!]", name) or len(name) > 25:
        return False
    return any(h in name for h in hints)


def _eok(v: str | None) -> float:
    try:
        return float(str(v).rstrip("억"))
    except (TypeError, ValueError):
        return 0.0


def build_interest(stories: dict[str, list[dict]], subs: list[dict], today: dt.date, hints: list[str],
                   max_targets: int = 25, days: int = 30) -> list[dict]:
    """단지별 기사량으로 '시장 관심도'를 계산한다.

    지표(모두 공개 데이터):
      - 보도 매체 수(30일): 보도자료 한 번에 기사가 몰리는 효과를 줄이기 위해 기사 수보다 비중을 크게
      - 최근 7일 기사 수
      - 모멘텀: 최근 3일 기사 비중
      - 차익 신호: 제목의 '로또·시세차익' 표현, 기사에서 추출한 예상 차익
    점수는 그날 추적 대상 안에서의 상대값(0~100)이다.
    """
    targets: dict[str, dict] = {}
    for s in subs:
        key = _NAME_TRIM_RE.sub("", s["name"])
        targets.setdefault(key, {"name": s["name"], "kind": s["type"], "ref": f"a-{s['id']}",
                                 "gain": _eok((s.get("news_facts") or {}).get("gain"))})
    for cid in INTEREST_CATS:
        for st in stories.get(cid, []):
            name = st.get("name")
            if not name:
                continue
            key = _NAME_TRIM_RE.sub("", name)
            if len(key) < 4 or not looks_like_complex(name, hints) or any(key in k or k in key for k in targets):
                continue
            targets[key] = {"name": name, "kind": cid, "ref": f"s-{st['id']}", "gain": _eok(st["facts"].get("gain"))}
    targets = dict(list(targets.items())[:max_targets])

    start14 = today - dt.timedelta(days=13)
    rows = []
    for key, t in targets.items():
        try:
            arts = fetch_news(f'"{t["name"]}"', days)
        except Exception as e:  # noqa: BLE001
            log(f"[관심도] '{t['name']}' 실패: {e}")
            continue
        time.sleep(0.4)
        stem = key[:6]  # '청량리 롯데캐슬'처럼 줄여 쓴 제목도 포함
        arts = [a for a in arts if stem in _NAME_TRIM_RE.sub("", a["title"])]  # 제목에 단지명이 있는 기사만
        if not arts:
            continue
        dates = [dt.date.fromisoformat(a["published"][:10]) for a in arts if a["published"]]
        daily = [sum(1 for d in dates if d == start14 + dt.timedelta(days=i)) for i in range(14)]
        recent7 = sum(daily[7:])
        recent3 = sum(daily[11:])
        gain_titles = sum(1 for a in arts if any(w in a["title"] for w in GAIN_WORDS))
        rows.append({
            "name": t["name"], "kind": t["kind"], "ref": t["ref"],
            "articles": len(arts), "sources": len({a["source"] for a in arts}),
            "recent7": recent7, "momentum": round(recent3 / max(1, sum(daily)), 2),
            "gain": t["gain"], "gain_titles": gain_titles, "daily": daily,
            "latest": max(a["published"] for a in arts),
        })
    if not rows:
        return []

    import math
    mx_src = max(math.log1p(r["sources"]) for r in rows) or 1
    mx_r7 = max(math.log1p(r["recent7"]) for r in rows) or 1
    for r in rows:
        signal = 1.0 if (r["gain"] >= 3 or r["gain_titles"] >= 2) else 0.5 if (r["gain"] > 0 or r["gain_titles"]) else 0.0
        parts = {
            "매체 수": 45 * math.log1p(r["sources"]) / mx_src,
            "최근 7일 기사": 25 * math.log1p(r["recent7"]) / mx_r7,
            "최근 3일 비중": 15 * r["momentum"] * min(1.0, r["recent7"] / 5),  # 기사 몇 건으로 생기는 착시 방지
            "차익 신호": 15 * signal,
        }
        r["parts"] = {k: round(v, 1) for k, v in parts.items()}
        r["score"] = round(sum(parts.values()))
    rows.sort(key=lambda r: r["score"], reverse=True)
    log(f"[관심도] {len(rows)}개 단지 계산")
    return rows


# ---------------------------------------------------------------- 저장

def mark_new(all_items: list[dict], today: str) -> None:
    """처음 본 날짜를 기록해 오늘 새로 등장한 항목에 is_new 표시."""
    seen = {}
    if SEEN_FILE.exists():
        try:
            seen = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            seen = {}
    # 최초 수집일에 본 항목은 전부 "새 항목"이므로 NEW 표시에서 제외 (같은 날 재실행 포함)
    init_date = seen.get("__init__") or today
    for it in all_items:
        first = seen.setdefault(it["id"], today)
        it["first_seen"] = first
        it["is_new"] = (first == today) and today != init_date
    # 60일 지난 기록은 정리
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=60)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    seen["__init__"] = init_date
    SEEN_FILE.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")


def write_js(path: Path, var: str, obj) -> None:
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    path.write_text(f"window.{var}={body};\n", encoding="utf-8")


def main() -> int:
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    DATA_DIR.mkdir(exist_ok=True)
    ARCHIVE_DIR.mkdir(exist_ok=True)
    now = now_kst()
    today = now.date()

    key = load_env_key()
    if key:
        subscriptions, ah_status = fetch_applyhome(key, today)
        if ah_status["state"] == "invalid_key":
            subscriptions = previous_subscriptions(today)
            ah_status["stale"] = bool(subscriptions)
    else:
        log("[청약홈] DATA_GO_KR_KEY 없음 → 공식 청약 일정 수집 생략 (뉴스만 수집)")
        subscriptions, ah_status = [], {"state": "no_key", "message": ""}

    news = collect_news(cfg)
    articles = [n for items in news.values() for n in items]
    mark_new(subscriptions + articles, today.isoformat())  # 기사 단위로 NEW 판정 후 묶기
    stories = build_stories(news, cfg)
    attach_related_news(subscriptions, stories)
    schedule = build_schedule(subscriptions, stories, today)
    interest = build_interest(stories, subscriptions, today, cfg.get("complex_name_hints", []))

    prev_market = None
    try:
        prev_market = json.loads((DATA_DIR / "data.json").read_text(encoding="utf-8")).get("market")
    except Exception:  # noqa: BLE001
        pass
    market_data = market.build_market(http_get, log, prev_market, key)

    prev_sent = None
    try:
        prev_sent = json.loads((DATA_DIR / "data.json").read_text(encoding="utf-8")).get("sentiment")
    except Exception:  # noqa: BLE001
        pass
    try:
        sentiment_data = sentiment.build_sentiment(fetch_news, log, cfg, today, prev_sent)
    except Exception as e:  # noqa: BLE001
        log(f"[심리] 계산 실패: {e}")
        sentiment_data = prev_sent

    data = {
        "site_title": cfg.get("site_title", "알짜정보 데일리"),
        "generated_at": now.isoformat(timespec="seconds"),
        "date": today.isoformat(),
        "applyhome_enabled": ah_status["state"] in ("ok", "partial") or bool(subscriptions),
        "applyhome_status": ah_status,
        "subscriptions": subscriptions,
        "schedule": schedule,
        "interest": interest,
        "market": market_data,
        "sentiment": sentiment_data,
        "categories": [
            {"id": c["id"], "name": c["name"], "icon": c.get("icon", ""), "items": stories.get(c["id"], [])}
            for c in cfg["categories"]
        ],
    }
    (DATA_DIR / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    write_js(DATA_DIR / "data.js", "SITE_DATA", data)
    write_js(ARCHIVE_DIR / f"{today.isoformat()}.js", "SITE_DATA", data)

    dates = sorted((p.stem for p in ARCHIVE_DIR.glob("????-??-??.js")), reverse=True)
    write_js(ARCHIVE_DIR / "index.js", "ARCHIVE_DATES", dates)

    total_news = len(articles)
    total_stories = sum(len(v) for v in stories.values())
    log(f"완료: 청약공고 {len(subscriptions)}건, 기사 {total_news}건 → 소식 {total_stories}건, 일정 {len(schedule)}건 → {DATA_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

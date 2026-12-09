"""부동산 심리(탐욕/공포) 지수 - 뉴스 제목 사전 점수 방식.

1) config.json 의 sentiment.queries 로 Google 뉴스 RSS 를 수집 (기존 fetch_news 재사용)
2) 제목마다 탐욕/공포 단어 가중치 합 → 기사 방향값 v = (g-f)/(g+f)  (-1 공포 ~ +1 탐욕)
3) 하루 점수 = 50 + 50 * Σv / (N + k)   (N: 단어가 잡힌 기사 수, k: 기사가 적은 날 중립으로 끌어당기는 값)
4) 화면 게이지는 최근 3일을 합쳐서 계산 (수집 시각에 따라 '오늘'치가 덜 모인 문제 완화)

과거 일별 값은 data.json 에 누적한다. RSS 가 최근 N일치만 주므로 시간이 갈수록 추이가 쌓인다.
외부 패키지 없음.
"""
from __future__ import annotations

import datetime as dt
import re
import time

SMOOTH_K = 3          # 기사 수가 적은 날을 중립(50)쪽으로 당기는 값
MIN_DAY_ARTICLES = 3  # 일별 점수를 내기 위한 최소 판정 기사 수
HEADLINE_DAYS = 3     # 게이지에 쓰는 최근 일수
FLIP_WINDOW = 8       # 단어 뒤 이 글자 수 안에 반전어가 있으면 그 단어는 무시
_NORM_RE = re.compile(r"[\W_]+", re.UNICODE)


def label(score: float) -> str:
    return ("극단적 공포" if score < 25 else "공포" if score < 45 else "중립" if score < 56
            else "탐욕" if score < 76 else "극단적 탐욕")


def _hits(title: str, lex: dict[str, float], flips: list[str]) -> list[tuple[str, float]]:
    found, covered = [], []
    for word in sorted(lex, key=len, reverse=True):  # 긴 단어 우선 ('거래절벽' 이 '절벽' 에 중복 집계되지 않게)
        start = 0
        while (i := title.find(word, start)) != -1:
            start = i + len(word)
            if any(a <= i < b for a, b in covered):
                continue
            covered.append((i, start))
            tail = title[start:start + FLIP_WINDOW]
            if any(f in tail for f in flips):  # '폭락 우려 해소' 처럼 뜻이 뒤집힌 표현
                continue
            found.append((word, float(lex[word])))
    return found


def score_title(title: str, cfg: dict) -> dict | None:
    """기사 하나의 탐욕/공포 판정. 사전에 걸리는 단어가 없으면 None(중립 제외)."""
    greed = _hits(title, cfg["greed"], cfg.get("flip", []))
    fear = _hits(title, cfg["fear"], cfg.get("flip", []))
    g, f = sum(w for _, w in greed), sum(w for _, w in fear)
    if g + f == 0:
        return None
    return {"v": (g - f) / (g + f), "g": g, "f": f, "words": [w for w, _ in greed + fear]}


def _index(vs: list[float]) -> int:
    return round(50 + 50 * sum(vs) / (len(vs) + SMOOTH_K))


def build_sentiment(fetch_news, log, cfg: dict, today: dt.date, prev: dict | None) -> dict | None:
    scfg = cfg.get("sentiment")
    if not scfg:
        return None
    days = int(scfg.get("days", 14))
    seen: set[str] = set()
    arts: list[dict] = []
    for q in scfg.get("queries", []):
        try:
            news = fetch_news(q, days)
        except Exception as e:  # noqa: BLE001
            log(f"[심리] '{q}' 실패: {e}")
            continue
        for n in news:
            k = _NORM_RE.sub("", n["title"].lower())[:40]
            if not n["title"] or not n["published"] or k in seen:
                continue
            seen.add(k)
            arts.append(n)
        time.sleep(0.4)
    if not arts:
        log("[심리] 수집된 기사 없음 → 이전 값 유지")
        return prev

    scored = []
    for a in arts:
        s = score_title(a["title"], scfg)
        if s:
            scored.append(dict(a, **s, date=a["published"][:10]))
    log(f"[심리] 기사 {len(arts)}건 중 판정 {len(scored)}건")

    # 일별 점수 (이전 기록 위에 이번에 계산한 날짜를 덮어씀)
    hist = {d: [sc, n] for d, sc, n in (prev or {}).get("history", [])}
    by_day: dict[str, list[float]] = {}
    for s in scored:
        by_day.setdefault(s["date"], []).append(s["v"])
    window_start = (today - dt.timedelta(days=days - 1)).isoformat()
    for d, vs in by_day.items():
        if d >= window_start and len(vs) >= MIN_DAY_ARTICLES:
            hist[d] = [_index(vs), len(vs)]
    history = [[d, *hist[d]] for d in sorted(hist)][-400:]

    # 게이지: 최근 N일 합산
    cut = (today - dt.timedelta(days=HEADLINE_DAYS - 1)).isoformat()
    recent = [s for s in scored if s["date"] >= cut]
    if len(recent) < MIN_DAY_ARTICLES:
        recent = scored  # 최근 기사가 너무 적으면 전체 구간으로
    score = _index([s["v"] for s in recent])

    greedy = sorted((s for s in recent if s["v"] > 0), key=lambda s: (s["g"] - s["f"], s["published"]), reverse=True)
    fearful = sorted((s for s in recent if s["v"] < 0), key=lambda s: (s["f"] - s["g"], s["published"]), reverse=True)
    pick = lambda xs: [{"title": s["title"], "url": s["url"], "source": s["source"],  # noqa: E731
                        "date": s["date"], "words": list(dict.fromkeys(s["words"]))} for s in xs[:5]]

    word_count: dict[str, int] = {}
    for s in recent:
        for w in set(s["words"]):
            word_count[w] = word_count.get(w, 0) + 1
    greed_words = {w for w in scfg["greed"]}
    top_words = sorted(word_count.items(), key=lambda kv: kv[1], reverse=True)[:8]

    return {
        "score": score,
        "label": label(score),
        "asof": today.isoformat(),
        "basis_days": HEADLINE_DAYS,
        "articles": len(arts),
        "scored": len(recent),
        "greed_n": sum(1 for s in recent if s["v"] > 0),
        "fear_n": sum(1 for s in recent if s["v"] < 0),
        "mixed_n": sum(1 for s in recent if s["v"] == 0),
        "top_words": [{"word": w, "n": n, "kind": "greed" if w in greed_words else "fear"} for w, n in top_words],
        "greed_top": pick(greedy),
        "fear_top": pick(fearful),
        "history": history,
    }

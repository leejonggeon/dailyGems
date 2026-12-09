"""시장 지표: 자체 산출 공포/탐욕 지수 (미국판, 한국판은 market_kr.py).

- 시세는 Yahoo Finance 차트 API(비공식, 키 불필요)에서 하루 1회 스냅샷으로 가져온다.
- 공포/탐욕 지수는 CNN 지수가 아니라, 공개 시세만으로 직접 계산한 6개 지표의 평균이다.
  (CNN 지수와 값이 다를 수 있으며 투자 판단용이 아닌 참고 지표다.)
- 항목별로 실패를 격리하고, 실패하면 직전 성공 값을 stale 표시와 함께 유지한다.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Callable

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
SYMBOLS = ("^GSPC", "^VIX", "TLT", "HYG", "LQD", "RSP", "SPY")
HISTORY_DAYS = 185      # 화면의 최대 조회 기간(6개월)보다 조금 길게
MIN_BARS = 252          # 52주 범위를 온전히 쓰기 위한 최소 거래일 수


def _chart(http_get: Callable, symbol: str, rng: str = "1y") -> dict:
    url = YAHOO + urllib.parse.quote(symbol, safe="") + f"?interval=1d&range={rng}"
    res = json.loads(http_get(url))["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = [(t, c) for t, c in zip(res.get("timestamp") or [], q.get("close") or []) if c is not None]
    dates = [dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat() for t, _ in rows]
    return {"meta": res["meta"], "ts": [t for t, _ in rows], "dates": dates, "close": [c for _, c in rows]}


# ---------------------------------------------------------------- 공포/탐욕 지수

def _scale(v: float, lo: float, hi: float) -> float:
    """lo → 0, hi → 100 으로 선형 환산 (범위 밖은 0/100 으로 자른다)."""
    return max(0.0, min(100.0, (v - lo) / (hi - lo) * 100))


def _ret(closes: list[float], n: int) -> float:
    return closes[-1] / closes[-1 - n] - 1


def fear_greed_label(score: float) -> str:
    return ("극단적 공포" if score < 25 else "공포" if score < 45 else "중립" if score < 56
            else "탐욕" if score < 76 else "극단적 탐욕")


def build_fear_greed(h: dict[str, list[float]]) -> dict:
    """h: 심볼 → 종가 배열(오래된 순). 각 지표 0(극단적 공포)~100(극단적 탐욕), 단순 평균."""
    sp, vix = h["^GSPC"], h["^VIX"]
    ma125 = sum(sp[-125:]) / 125
    vix50 = sum(vix[-50:]) / 50
    hi, lo = max(sp[-252:]), min(sp[-252:])
    parts = [
        ("모멘텀", _scale(sp[-1] / ma125 - 1, -0.05, 0.05),
         f"S&P500이 125일 평균 대비 {(sp[-1] / ma125 - 1) * 100:+.1f}%"),
        ("주가 강도", _scale(sp[-1] - lo, 0, hi - lo),
         f"52주 범위 내 위치 {(sp[-1] - lo) / (hi - lo) * 100:.0f}%"),
        ("변동성", 100 - _scale(vix[-1] / vix50, 0.7, 1.3),
         f"VIX {vix[-1]:.1f} (50일 평균 {vix50:.1f})"),
        ("안전자산 선호", _scale(_ret(sp, 20) - _ret(h["TLT"], 20), -0.06, 0.06),
         f"최근 20일 주식−장기국채 수익률 {(_ret(sp, 20) - _ret(h['TLT'], 20)) * 100:+.1f}%p"),
        ("정크본드 수요", _scale(_ret(h["HYG"], 20) - _ret(h["LQD"], 20), -0.02, 0.02),
         f"최근 20일 하이일드−투자등급 {(_ret(h['HYG'], 20) - _ret(h['LQD'], 20)) * 100:+.1f}%p"),
        ("시장 폭", _scale(_ret(h["RSP"], 20) - _ret(h["SPY"], 20), -0.03, 0.03),
         f"최근 20일 동일가중−시총가중 {(_ret(h['RSP'], 20) - _ret(h['SPY'], 20)) * 100:+.1f}%p"),
    ]
    score = round(sum(p[1] for p in parts) / len(parts))
    return {"score": score, "label": fear_greed_label(score),
            "parts": [{"name": n, "score": round(s), "detail": d} for n, s, d in parts]}


def _align(charts: dict[str, dict]) -> tuple[list[str], dict[str, list[float]]]:
    """모든 심볼에 공통으로 있는 거래일만 남겨 날짜를 맞춘다."""
    by_date = {sym: dict(zip(c["dates"], c["close"])) for sym, c in charts.items()}
    dates = sorted(set.intersection(*(set(d) for d in by_date.values())))
    return dates, {sym: [by_date[sym][d] for d in dates] for sym in charts}


def build_history(dates: list[str], aligned: dict[str, list[float]]) -> list[list]:
    """과거 각 거래일 시점까지의 데이터만으로 같은 공식을 적용한 [날짜, 점수] 목록."""
    cutoff = (dt.date.fromisoformat(dates[-1]) - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    out = []
    for k, d in enumerate(dates):
        if d < cutoff or k + 1 < MIN_BARS:
            continue
        out.append([d, build_fear_greed({sym: v[:k + 1] for sym, v in aligned.items()})["score"]])
    return out


# ---------------------------------------------------------------- 진입점

def build_market(http_get: Callable, log: Callable, previous: dict | None = None, key: str | None = None) -> dict:
    prev = previous or {}
    fg = None
    try:
        charts = {sym: _chart(http_get, sym, "2y") for sym in SYMBOLS}
        dates, aligned = _align(charts)
        fg = build_fear_greed(aligned)
        fg["history"] = build_history(dates, aligned)
        fg["asof"] = dates[-1]
        log(f"[시장] 공포/탐욕(자체): {fg['score']} {fg['label']} (이력 {len(fg['history'])}일, 기준 {fg['asof']})")
    except Exception as e:  # noqa: BLE001
        log(f"[시장] 공포/탐욕 계산 실패: {e}")
        if prev.get("fear_greed"):
            fg = dict(prev["fear_greed"], stale=True)
    kr = None
    if key:
        try:
            import market_kr
            kr = market_kr.build_fear_greed_kr(http_get, key)
            log(f"[시장] 공포/탐욕(한국): {kr['score']} {kr['label']} (이력 {len(kr['history'])}일, 기준 {kr['asof']})")
        except Exception as e:  # noqa: BLE001
            log(f"[시장] 한국 공포/탐욕 계산 실패: {type(e).__name__}: {e}")
            if prev.get("fear_greed_kr"):
                kr = dict(prev["fear_greed_kr"], stale=True)
    else:
        log("[시장] DATA_GO_KR_KEY 없음 → 한국 공포/탐욕 생략")
    return {"fear_greed": fg, "fear_greed_kr": kr}

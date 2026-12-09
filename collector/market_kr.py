"""한국 시장 공포/탐욕 지수 (자체 산출, 간이).

재료
- 금융위원회_지수시세정보(공공데이터포털): 코스피·코스닥 종가/거래대금, 코스피200 변동성지수(VKOSPI)
- Yahoo Finance: 원/달러 환율(KRW=X)
※ 금융위 API는 기준일 다음 영업일 오후에 갱신되므로 값은 '전 영업일 종가' 기준이다.
※ 상승·하락 종목 수, 신용융자 같은 지표는 구할 경로가 없어 빠져 있다.

각 지표는 최근 약 2년(500거래일) 자신의 분포에서 오늘 값이 어디쯤인지(백분위, 0~100)로 환산한다.
미국판처럼 환산 범위를 직접 정하지 않는 이유는 한국 시장의 변동 폭이 커서 고정 범위가 쉽게 포화되기 때문이다.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Callable

import market

FSC = "https://apis.data.go.kr/1160100/GetMarketIndexInfoService_V2/"
WINDOW = 500        # 백분위를 구하는 기준 기간(거래일)
MIN_WINDOW = 200    # 이보다 짧으면 점수를 내지 않는다


def _fsc_series(http_get: Callable, key: str, op: str, name: str) -> dict[str, dict]:
    """지수 이름 → {날짜(ISO): {close, value(거래대금)}}. 최근 1,000거래일."""
    q = urllib.parse.urlencode({"serviceKey": key, "resultType": "json", "pageNo": 1, "numOfRows": 1000, "idxNm": name})
    res = json.loads(http_get(FSC + op + "?" + q))["response"]
    if res["header"]["resultCode"] != "00":
        raise RuntimeError(f"{name}: {res['header']['resultMsg']}")
    items = (res["body"].get("items") or {}).get("item") or []
    if isinstance(items, dict):
        items = [items]
    out = {}
    for it in items:
        if it.get("idxNm") != name or not it.get("clpr"):
            continue
        d = it["basDt"]
        out[f"{d[:4]}-{d[4:6]}-{d[6:8]}"] = {"close": float(it["clpr"]), "value": float(it.get("trPrc") or 0)}
    if not out:
        raise RuntimeError(f"{name}: 데이터 없음")
    return out


def _pct(window: list[float], v: float) -> float:
    """window 안에서 v의 백분위(0~100). 같은 값은 절반으로 친다."""
    less = sum(1 for x in window if x < v)
    same = sum(1 for x in window if x == v)
    return (less + 0.5 * same) / len(window) * 100


def _mean(a: list[float]) -> float:
    return sum(a) / len(a)


def _metrics(k, kq, vk, tv, fx) -> dict[str, list]:
    """거래일별 원시 지표(계산 불가 구간은 None)."""
    n = len(k)
    none = lambda: [None] * n  # noqa: E731
    m = {key: none() for key in ("mom", "pos", "vol", "heat", "risk", "fx", "ret20")}
    for t in range(n):
        if t >= 124:
            m["mom"][t] = k[t] / _mean(k[t - 124:t + 1]) - 1
        if t >= 251:
            hi, lo = max(k[t - 251:t + 1]), min(k[t - 251:t + 1])
            m["pos"][t] = (k[t] - lo) / (hi - lo) * 100 if hi > lo else 50.0
        if t >= 49:
            m["vol"][t] = vk[t] / _mean(vk[t - 49:t + 1])
        if t >= 119:
            m["heat"][t] = _mean(tv[t - 19:t + 1]) / _mean(tv[t - 119:t + 1])
        if t >= 20:
            m["ret20"][t] = k[t] / k[t - 20] - 1
            m["risk"][t] = (kq[t] / kq[t - 20] - 1) - m["ret20"][t]
            m["fx"][t] = fx[t] / fx[t - 20] - 1
    return m


def _score_at(t: int, m: dict, raw: dict) -> list[tuple[str, float, str]] | None:
    """t일의 6개 지표 점수 [(이름, 점수, 설명)]. 기간이 부족하면 None."""
    def pct(name: str) -> float | None:
        win = [x for x in m[name][max(0, t - WINDOW + 1):t + 1] if x is not None]
        return _pct(win, m[name][t]) if len(win) >= MIN_WINDOW and m[name][t] is not None else None

    p = {name: pct(name) for name in ("mom", "vol", "heat", "risk", "fx")}
    if m["pos"][t] is None or any(v is None for v in p.values()) or m["ret20"][t] is None:
        return None
    up = m["ret20"][t] >= 0
    return [
        ("모멘텀", p["mom"], f"KOSPI가 125일 평균 대비 {m['mom'][t] * 100:+.1f}% (최근 2년 분포의 {p['mom']:.0f}번째 백분위)"),
        ("주가 강도", m["pos"][t], f"52주 범위 내 위치 {m['pos'][t]:.0f}%"),
        ("변동성", 100 - p["vol"], f"VKOSPI {raw['vk'][t]:.1f} (50일 평균 {_mean(raw['vk'][t - 49:t + 1]):.1f})"),
        ("시장 열기", p["heat"] if up else 100 - p["heat"],
         f"거래대금 20일/120일 평균 {m['heat'][t]:.2f}배 (최근 20일 KOSPI {m['ret20'][t] * 100:+.1f}%)"),
        ("위험 선호", p["risk"], f"최근 20일 코스닥−코스피 수익률 {m['risk'][t] * 100:+.1f}%p"),
        ("환율", 100 - p["fx"], f"원/달러 {raw['fx'][t]:,.0f}원, 최근 20일 {m['fx'][t] * 100:+.1f}%"),
    ]


def build_fear_greed_kr(http_get: Callable, key: str) -> dict:
    stock, deriv = "getStockMarketIndex_V2", "getDerivationProductMarketIndex_V2"
    kospi = _fsc_series(http_get, key, stock, "코스피")
    kosdaq = _fsc_series(http_get, key, stock, "코스닥")
    vk = _fsc_series(http_get, key, deriv, "코스피 200 변동성지수")
    fxc = market._chart(http_get, "KRW=X", "5y")
    # KRW=X 봉은 런던 자정(서머타임엔 UTC 전날 23시)에 찍혀 UTC 날짜가 하루 밀리므로 +12시간으로 보정한다
    fx_dates = [dt.datetime.fromtimestamp(t + 12 * 3600, dt.timezone.utc).date().isoformat() for t in fxc["ts"]]
    fxs = dict(zip(fx_dates, fxc["close"]))

    dates = sorted(set(kospi) & set(kosdaq) & set(vk) & set(fxs))
    raw = {"k": [kospi[d]["close"] for d in dates], "kq": [kosdaq[d]["close"] for d in dates],
           "vk": [vk[d]["close"] for d in dates], "tv": [kospi[d]["value"] for d in dates],
           "fx": [fxs[d] for d in dates]}
    m = _metrics(raw["k"], raw["kq"], raw["vk"], raw["tv"], raw["fx"])

    last = _score_at(len(dates) - 1, m, raw)
    if last is None:
        raise RuntimeError("이력이 부족해 점수를 계산할 수 없음")
    cutoff = (dt.date.fromisoformat(dates[-1]) - dt.timedelta(days=market.HISTORY_DAYS)).isoformat()
    history = []
    for t, d in enumerate(dates):
        if d < cutoff:
            continue
        s = _score_at(t, m, raw)
        if s:
            history.append([d, round(sum(x[1] for x in s) / len(s))])
    score = round(sum(x[1] for x in last) / len(last))
    return {"score": score, "label": market.fear_greed_label(score), "asof": dates[-1],
            "parts": [{"name": n, "score": round(s), "detail": d} for n, s, d in last],
            "history": history}

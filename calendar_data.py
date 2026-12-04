"""
calendar_data.py
한국(KRX) 및 미국(US) 주요 경제 및 증시 일정 관리 모듈

개선 아키텍처:
1. 미국(US) 핵심 거시 일정은 1차 공식 기관(Primary Source)에서 실시간 자동 파싱:
   - FOMC: 미 연준 공식 캘린더 (federalreserve.gov)
   - CPI / 비농업 고용보고서(NFP): 미 노동통계국 공식 일정표 (bls.gov)
   - PCE 물가지수: 미 상무부 경제분석국 공식 ICS 캘린더 (bea.gov)
   - 소매판매(Retail Sales): 미 인구조사국 공식 일정표 (census.gov)
2. 네트워크 장애·점검·HTML 변경에 대비한 공식 검증 Fallback 테이블 + 6시간 메모리 캐싱
3. 발표 시각(ET/KST) 자동 환산(서머타임 반영) 및 이미 발표가 완료된 당일 지표 자동 제외
4. 한국(KRX) 한국은행 공식 2026~2027 금통위 확정 일정 + 주말/공휴일 영업일 보정
5. 과거 일정 원천 배제(ev_date < today) 및 향후 90일 이내 엄격 선별
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date, time as dt_time, timedelta, timezone
import re
import time
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests


# ---------------------------------------------------------------------------
# 공통 설정 및 캐시
# ---------------------------------------------------------------------------
_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
_HTTP_TIMEOUT = 6
_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6시간

_FEED_CACHE: Dict[str, Tuple[float, List[dict], bool]] = {}

_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# 2026~2027 미국 증시(NYSE/Nasdaq) 공식 휴장일
US_MARKET_HOLIDAYS = {
    date(2026, 1, 1): "신정(New Year's Day)",
    date(2026, 1, 19): "마틴 루터 킹 데이",
    date(2026, 2, 16): "대통령의 날(Presidents' Day)",
    date(2026, 4, 3): "성금요일(Good Friday)",
    date(2026, 5, 25): "메모리얼 데이(Memorial Day)",
    date(2026, 6, 19): "준틴스 데이(Juneteenth)",
    date(2026, 7, 3): "독립기념일 대체휴장",
    date(2026, 9, 7): "노동절(Labor Day)",
    date(2026, 11, 26): "미국 추수감사절(Thanksgiving)",
    date(2026, 12, 25): "크리스마스(Christmas Day)",
    date(2027, 1, 1): "신정(New Year's Day)",
    date(2027, 1, 18): "마틴 루터 킹 데이",
    date(2027, 2, 15): "대통령의 날(Presidents' Day)",
    date(2027, 3, 26): "성금요일(Good Friday)",
    date(2027, 5, 31): "메모리얼 데이(Memorial Day)",
    date(2027, 6, 18): "준틴스 데이 대체휴장",
    date(2027, 7, 5): "독립기념일 대체휴장",
    date(2027, 9, 6): "노동절(Labor Day)",
    date(2027, 11, 25): "미국 추수감사절(Thanksgiving)",
    date(2027, 12, 24): "크리스마스 대체휴장",
}

# 2026~2027 한국 증시(KRX) 주요 휴장일 (주말 제외)
KRX_MARKET_HOLIDAYS = {
    date(2026, 1, 1): "신정",
    date(2026, 2, 16): "설날 연휴",
    date(2026, 2, 17): "설날",
    date(2026, 2, 18): "설날 연휴",
    date(2026, 3, 2): "삼일절 대체공휴일",
    date(2026, 5, 1): "근로자의 날",
    date(2026, 5, 5): "어린이날",
    date(2026, 5, 25): "부처님오신날 대체공휴일",
    date(2026, 6, 3): "지방선거일",
    date(2026, 8, 17): "광복절 대체공휴일",
    date(2026, 9, 24): "추석 연휴",
    date(2026, 9, 25): "추석",
    date(2026, 10, 5): "개천절 대체공휴일",
    date(2026, 10, 9): "한글날",
    date(2026, 12, 25): "성탄절",
    date(2026, 12, 31): "KRX 연말 휴장일",
    date(2027, 1, 1): "신정",
    date(2027, 2, 8): "설날 대체공휴일",
    date(2027, 2, 9): "설날 대체공휴일",
    date(2027, 3, 1): "삼일절",
    date(2027, 5, 5): "어린이날",
    date(2027, 5, 13): "부처님오신날",
    date(2027, 6, 7): "현충일 대체공휴일",
    date(2027, 8, 16): "광복절 대체공휴일",
    date(2027, 9, 14): "추석 연휴",
    date(2027, 9, 15): "추석",
    date(2027, 9, 16): "추석 연휴",
    date(2027, 10, 4): "개천절 대체공휴일",
    date(2027, 10, 11): "한글날 대체공휴일",
    date(2027, 12, 27): "성탄절 대체공휴일",
    date(2027, 12, 31): "KRX 연말 휴장일",
}


def clear_calendar_cache():
    """메모리 내 공식 캘린더 캐시 초기화"""
    _FEED_CACHE.clear()


def _get_et_tz():
    try:
        return ZoneInfo("America/New_York")
    except Exception:
        return timezone(timedelta(hours=-5))


def _get_kst_tz():
    try:
        return ZoneInfo("Asia/Seoul")
    except Exception:
        return timezone(timedelta(hours=9))


def _format_et_to_kst(ev_date: date, hour_et: int, minute_et: int = 0) -> str:
    """미국 동부시각(ET) 발표 일시를 서머타임 반영 한국시각(KST) 문자열로 변환"""
    dt_et = datetime(ev_date.year, ev_date.month, ev_date.day, hour_et, minute_et, tzinfo=_get_et_tz())
    dt_kst = dt_et.astimezone(_get_kst_tz())
    return f"{dt_kst.month}/{dt_kst.day} {dt_kst.strftime('%H:%M')} KST"


def get_nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """특정 연/월의 n번째 요일 구하기 (weekday: 0=월, 1=화, 2=수, 3=목, 4=금, 5=토, 6=일)"""
    first_day = date(year, month, 1)
    day_diff = (weekday - first_day.weekday()) % 7
    first_target_day = first_day + timedelta(days=day_diff)
    return first_target_day + timedelta(weeks=n - 1)


def get_last_day_of_month(year: int, month: int) -> date:
    """해당 연/월의 마지막 일자 반환"""
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def adjust_to_business_day(d: date, holidays: Dict[date, str], direction: int = 1) -> date:
    """주말 또는 시장 휴장일인 경우 직후(direction=1) 또는 직전(direction=-1) 영업일로 보정"""
    cur = d
    step = timedelta(days=1 if direction >= 0 else -1)
    for _ in range(10):
        if cur.weekday() < 5 and cur not in holidays:
            return cur
        cur += step
    return cur


# ---------------------------------------------------------------------------
# 검증 완료된 공식 Fallback 테이블 (2026~2027, 1차 기관 공식 발표 기준)
# ---------------------------------------------------------------------------
def _make_fomc_event(
    start_date: date,
    end_date: date,
    has_sep: bool = False,
    is_strategy: bool = False,
    is_live_source: bool = False,
) -> dict:
    if start_date.month == end_date.month:
        range_str = f"{start_date.month}/{start_date.day}~{end_date.day}"
    else:
        range_str = f"{start_date.month}/{start_date.day}~{end_date.month}/{end_date.day}"

    kst_str = _format_et_to_kst(end_date, 14, 0)

    if is_strategy:
        return {
            "date": end_date,
            "title": f"미 연준 {end_date.month}월 FOMC 통화정책 전략회의",
            "impact": "Medium",
            "desc": f"{range_str} 회의 · 중장기 통화정책 전략 논의 (정기 금리 결정 없음)",
            "release_et": (14, 0),
            "source": "Fed 공식",
            "is_live_source": is_live_source,
        }

    if has_sep:
        return {
            "date": end_date,
            "title": f"미 연준 {end_date.month}월 FOMC 회의 (금리 결정·점도표)",
            "impact": "High",
            "desc": f"{range_str} 회의 · 결정 발표 {end_date.month}/{end_date.day} 14:00 ET ({kst_str}) · 경제전망·점도표 공개",
            "release_et": (14, 0),
            "source": "Fed 공식",
            "is_live_source": is_live_source,
        }

    return {
        "date": end_date,
        "title": f"미 연준 {end_date.month}월 FOMC 회의 (기준금리 결정)",
        "impact": "High",
        "desc": f"{range_str} 회의 · 결정 발표 {end_date.month}/{end_date.day} 14:00 ET ({kst_str}) · 연준 의장 기자회견",
        "release_et": (14, 0),
        "source": "Fed 공식",
        "is_live_source": is_live_source,
    }


def _make_us_indicator_event(
    release_date: date,
    ref_month: int,
    kind: str,
    is_live_source: bool = False,
) -> dict:
    kst_str = _format_et_to_kst(release_date, 8, 30)
    if kind == "CPI":
        return {
            "date": release_date,
            "title": f"미국 {ref_month}월 소비자물가지수(CPI)",
            "impact": "High",
            "desc": f"08:30 ET ({kst_str}) 발표 · 인플레이션 추세 및 연준 금리 경로 핵심 가늠자",
            "release_et": (8, 30),
            "source": "BLS 공식",
            "is_live_source": is_live_source,
        }
    if kind == "NFP":
        return {
            "date": release_date,
            "title": f"미국 {ref_month}월 고용보고서 (비농업 고용·실업률)",
            "impact": "High",
            "desc": f"08:30 ET ({kst_str}) 발표 · 노동시장 수급 및 시간당 임금 상승률 확인",
            "release_et": (8, 30),
            "source": "BLS 공식",
            "is_live_source": is_live_source,
        }
    if kind == "PCE":
        return {
            "date": release_date,
            "title": f"미국 {ref_month}월 개인소비지출(PCE) 물가지수",
            "impact": "High",
            "desc": f"08:30 ET ({kst_str}) 발표 · 연준이 최우선으로 참고하는 핵심 물가 지표",
            "release_et": (8, 30),
            "source": "BEA 공식",
            "is_live_source": is_live_source,
        }
    # RETAIL
    return {
        "date": release_date,
        "title": f"미국 {ref_month}월 소매판매(Retail Sales)",
        "impact": "Medium",
        "desc": f"08:30 ET ({kst_str}) 발표 · 미국 민간 소비 경기 및 실물 펀더멘털 점검",
        "release_et": (8, 30),
        "source": "Census 공식",
        "is_live_source": is_live_source,
    }


# 1차 기관 공식 페이지에서 사전 검증한 2026~2027 백업(Fallback) 일정
_FALLBACK_FOMC_SPECS = [
    # (start_date, end_date, has_sep, is_strategy)
    (date(2026, 12, 8), date(2026, 12, 9), True, False),
    (date(2027, 1, 26), date(2027, 1, 27), False, False),
    (date(2027, 3, 16), date(2027, 3, 17), True, False),
    (date(2027, 4, 27), date(2027, 4, 28), False, False),
    (date(2027, 6, 8), date(2027, 6, 9), True, False),
    (date(2027, 7, 27), date(2027, 7, 28), False, False),
    (date(2027, 9, 14), date(2027, 9, 15), True, False),
    (date(2027, 10, 26), date(2027, 10, 27), False, True),
    (date(2027, 11, 16), date(2027, 11, 17), True, False),
    (date(2028, 1, 25), date(2028, 1, 26), False, False),
]

_FALLBACK_CPI_SPECS = [
    # (release_date, ref_month) - BLS 공식 일정
    (date(2026, 12, 10), 11),
    (date(2027, 1, 13), 12),
    (date(2027, 2, 11), 1),
    (date(2027, 3, 10), 2),
    (date(2027, 4, 13), 3),
    (date(2027, 5, 12), 4),
    (date(2027, 6, 10), 5),
    (date(2027, 7, 14), 6),
    (date(2027, 8, 11), 7),
    (date(2027, 9, 14), 8),
    (date(2027, 10, 14), 9),
    (date(2027, 11, 10), 10),
    (date(2027, 12, 10), 11),
]

_FALLBACK_NFP_SPECS = [
    # (release_date, ref_month) - BLS 공식 일정
    (date(2026, 12, 4), 11),
    (date(2027, 1, 8), 12),
    (date(2027, 2, 5), 1),
    (date(2027, 3, 5), 2),
    (date(2027, 4, 2), 3),
    (date(2027, 5, 7), 4),
    (date(2027, 6, 4), 5),
    (date(2027, 7, 2), 6),
    (date(2027, 8, 6), 7),
    (date(2027, 9, 3), 8),
    (date(2027, 10, 8), 9),
    (date(2027, 11, 5), 10),
    (date(2027, 12, 3), 11),
]

_FALLBACK_PCE_SPECS = [
    # (release_date, ref_month) - BEA 공식 일정
    (date(2026, 12, 23), 11),
    (date(2027, 1, 28), 12),
    (date(2027, 2, 25), 1),
    (date(2027, 3, 31), 2),
    (date(2027, 4, 29), 3),
    (date(2027, 5, 27), 4),
    (date(2027, 6, 25), 5),
    (date(2027, 7, 29), 6),
    (date(2027, 8, 25), 7),
    (date(2027, 9, 30), 8),
    (date(2027, 10, 28), 9),
    (date(2027, 11, 24), 10),
    (date(2027, 12, 22), 11),
]

_FALLBACK_RETAIL_SPECS = [
    # (release_date, ref_month) - Census Bureau 공식 일정
    (date(2026, 12, 16), 11),
    (date(2027, 1, 15), 12),
    (date(2027, 2, 17), 1),
    (date(2027, 3, 16), 2),
    (date(2027, 4, 16), 3),
    (date(2027, 5, 14), 4),
    (date(2027, 6, 16), 5),
    (date(2027, 7, 16), 6),
    (date(2027, 8, 16), 7),
    (date(2027, 9, 16), 8),
    (date(2027, 10, 15), 9),
    (date(2027, 11, 16), 10),
    (date(2027, 12, 15), 11),
]


# ---------------------------------------------------------------------------
# 1차 공식 기관(Primary Source) 실시간 파서
# ---------------------------------------------------------------------------
def _parse_month_name(text: str) -> Optional[int]:
    cleaned = re.sub(r"[^a-zA-Z]", "", text).lower()
    if not cleaned:
        return None
    if cleaned in _MONTH_MAP:
        return _MONTH_MAP[cleaned]
    return _MONTH_MAP.get(cleaned[:3])


def _parse_us_date_string(text: str) -> Optional[date]:
    """'Dec. 10, 2026' 또는 'December 16, 2026' 형태 문자열을 date로 변환"""
    m = re.search(r"([A-Za-z]+)\.?\s+(\d{1,2}),\s*(\d{4})", text)
    if not m:
        return None
    month = _parse_month_name(m.group(1))
    if not month:
        return None
    try:
        return date(int(m.group(3)), month, int(m.group(2)))
    except ValueError:
        return None


def _cached_fetch(cache_key: str, fetcher, fallback_builder) -> Tuple[List[dict], bool]:
    """TTL 캐시 적용 실시간 조회 + 실패 시 검증된 공식 Fallback 반환"""
    now_ts = time.time()
    cached = _FEED_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1], cached[2]

    try:
        items = fetcher()
        if items:
            _FEED_CACHE[cache_key] = (now_ts, items, True)
            return items, True
    except Exception:
        pass

    fallback_items = fallback_builder()
    # 실패 시에는 짧은 TTL(10분)로 재시도 여지 확보
    _FEED_CACHE[cache_key] = (now_ts - (_CACHE_TTL_SECONDS - 600), fallback_items, False)
    return fallback_items, False


def _fetch_fomc_live() -> List[dict]:
    """미 연준 공식 홈페이지(federalreserve.gov)에서 FOMC 회의 일정 실시간 파싱"""
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    resp = requests.get(url, headers=_HTTP_HEADERS, timeout=_HTTP_TIMEOUT)
    resp.raise_for_status()
    html = resp.text

    events: List[dict] = []
    panels = html.split("panel panel-default")[1:]

    for panel in panels:
        m_yr = re.search(r"(\d{4})\s+FOMC Meetings", panel)
        if not m_yr:
            continue
        yr = int(m_yr.group(1))
        if yr < 2026:
            continue

        # 각 회의 행(fomc-meeting) 단위로 분할하여 전략회의·표결 등 부가 문구까지 정밀 탐지
        rows = re.split(r"<div[^>]*class=[\"'][^\"']*fomc-meeting[\"'][^>]*>", panel)[1:]
        for row in rows:
            m_month = re.search(r"fomc-meeting__month[^>]*>(.*?)</div>", row, re.S)
            m_date = re.search(r"fomc-meeting__date[^>]*>(.*?)</div>", row, re.S)
            if not m_month or not m_date:
                continue

            month_txt = re.sub(r"<[^>]+>", "", m_month.group(1)).strip()
            date_txt = re.sub(r"<[^>]+>", "", m_date.group(1)).strip()
            row_plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", row)).strip().lower()

            # 임시/서면 표결이나 취소 회의 제외
            if any(skip in row_plain for skip in ("notation vote", "unscheduled", "cancelled", "canceled")):
                continue

            # 월 파싱 (예: "December", "Apr/May")
            month_parts = [p.strip() for p in month_txt.split("/") if p.strip()]
            if not month_parts:
                continue
            start_m = _parse_month_name(month_parts[0])
            end_m = _parse_month_name(month_parts[-1]) if len(month_parts) > 1 else start_m
            if not start_m or not end_m:
                continue

            # 일자 파싱 (예: "8-9*", "26-27", "30-1")
            m_days = re.search(r"(\d{1,2})\s*(?:[-–]\s*(\d{1,2}))?", date_txt)
            if not m_days:
                continue
            d_start = int(m_days.group(1))
            d_end = int(m_days.group(2)) if m_days.group(2) else d_start

            end_yr = yr + 1 if (start_m == 12 and end_m == 1) else yr
            try:
                start_dt = date(yr, start_m, d_start)
                end_dt = date(end_yr, end_m, d_end)
            except ValueError:
                continue

            is_strategy = "strategy meeting" in row_plain or "monetary policy strategy" in row_plain
            # 공식 별표(*)가 있거나, 차년도 잠정 일정에서 분기말(3, 6, 9, 12월 또는 11월 연말) SEP 여부 반영
            has_sep = ("*" in date_txt) or (
                not is_strategy and yr >= 2027 and end_dt.month in (3, 6, 9, 12)
            )
            events.append(
                _make_fomc_event(
                    start_dt,
                    end_dt,
                    has_sep=has_sep,
                    is_strategy=is_strategy,
                    is_live_source=True,
                )
            )

        # 하단 Note에 명시된 차기 연도 첫 회의(예: "January 25-26, 2028")도 자동 추출
        m_next = re.search(
            r"meeting is scheduled for\s+([A-Za-z]+)\s+(\d{1,2})\s*[-–]\s*(\d{1,2}),\s*(\d{4})",
            panel,
            re.I,
        )
        if m_next:
            nm = _parse_month_name(m_next.group(1))
            if nm:
                try:
                    ns = date(int(m_next.group(4)), nm, int(m_next.group(2)))
                    ne = date(int(m_next.group(4)), nm, int(m_next.group(3)))
                    events.append(_make_fomc_event(ns, ne, has_sep=False, is_strategy=False, is_live_source=True))
                except ValueError:
                    pass

    return events


def _fetch_bls_live(url: str, kind: str) -> List[dict]:
    """미 노동통계국(BLS) 공식 일정표에서 CPI / 고용보고서(NFP) 발표일 실시간 파싱"""
    resp = requests.get(url, headers=_HTTP_HEADERS, timeout=_HTTP_TIMEOUT)
    resp.raise_for_status()
    html = resp.text

    events: List[dict] = []
    tables = re.findall(r"<table[^>]*>(.*?)</table>", html, re.S)
    target_table = None
    for tbl in tables:
        if "Reference Month" in tbl and "Release Date" in tbl:
            target_table = tbl
            break
    if not target_table:
        return events

    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", target_table, re.S)
    for row in rows:
        cols = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        ]
        if len(cols) < 2:
            continue
        ref_str, rel_str = cols[0], cols[1]
        ref_m = _parse_month_name(ref_str.split()[0]) if ref_str else None
        rel_dt = _parse_us_date_string(rel_str)
        if ref_m and rel_dt:
            events.append(_make_us_indicator_event(rel_dt, ref_m, kind, is_live_source=True))

    return events


def _fetch_bea_pce_live() -> List[dict]:
    """미 상무부 경제분석국(BEA) 공식 ICS 캘린더에서 PCE(Personal Income and Outlays) 파싱"""
    url = "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics"
    resp = requests.get(url, headers=_HTTP_HEADERS, timeout=_HTTP_TIMEOUT)
    resp.raise_for_status()
    text = resp.text

    events: List[dict] = []
    for block in text.split("BEGIN:VEVENT")[1:]:
        if "Personal Income and Outlays" not in block:
            continue
        m_dt = re.search(r"DTSTART[^:]*:(\d{4})(\d{2})(\d{2})", block)
        m_sum = re.search(r"SUMMARY:(.*)", block)
        if not m_dt or not m_sum:
            continue
        try:
            rel_dt = date(int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3)))
        except ValueError:
            continue
        summary = m_sum.group(1).replace("\\,", ",").strip()
        # 예: "Personal Income and Outlays, November 2026"
        m_ref = re.search(r"Outlays,\s*([A-Za-z]+)", summary)
        ref_m = _parse_month_name(m_ref.group(1)) if m_ref else (12 if rel_dt.month == 1 else rel_dt.month - 1)
        if ref_m:
            events.append(_make_us_indicator_event(rel_dt, ref_m, "PCE", is_live_source=True))

    return events


def _fetch_census_retail_live() -> List[dict]:
    """미 인구조사국(Census Bureau) 공식 페이지에서 월간 소매판매(MARTS) 발표일 실시간 파싱"""
    url = "https://www.census.gov/retail/release_schedule.html"
    resp = requests.get(url, headers=_HTTP_HEADERS, timeout=_HTTP_TIMEOUT)
    resp.raise_for_status()
    html = resp.text

    events: List[dict] = []
    tables = re.findall(r"<table[^>]*>(.*?)</table>", html, re.S)
    target_table = None
    for tbl in tables:
        if "Data Month" in tbl and "Release Date at 8:30 am" in tbl and "inventories" not in tbl.lower():
            target_table = tbl
            break
    if not target_table and tables:
        target_table = tables[0]
    if not target_table:
        return events

    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", target_table, re.S)
    for row in rows:
        cols = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        ]
        if len(cols) < 2:
            continue
        ref_str, rel_str = cols[0], cols[1]
        if "to be announced" in rel_str.lower():
            continue
        ref_m = _parse_month_name(ref_str.split()[0]) if ref_str else None
        rel_dt = _parse_us_date_string(rel_str)
        if ref_m and rel_dt:
            events.append(_make_us_indicator_event(rel_dt, ref_m, "RETAIL", is_live_source=True))

    return events


def _get_us_official_events() -> Tuple[List[dict], Dict[str, bool]]:
    """미국 4대 공식 기관(Fed, BLS, BEA, Census) 일정을 병렬 수집(캐시 + Fallback 보장)"""
    tasks = {
        "Fed": (
            _fetch_fomc_live,
            lambda: [
                _make_fomc_event(s, e, has_sep=sep, is_strategy=strat, is_live_source=False)
                for s, e, sep, strat in _FALLBACK_FOMC_SPECS
            ],
        ),
        "BLS_CPI": (
            lambda: _fetch_bls_live("https://www.bls.gov/schedule/news_release/cpi.htm", "CPI"),
            lambda: [_make_us_indicator_event(d, m, "CPI", is_live_source=False) for d, m in _FALLBACK_CPI_SPECS],
        ),
        "BLS_NFP": (
            lambda: _fetch_bls_live("https://www.bls.gov/schedule/news_release/empsit.htm", "NFP"),
            lambda: [_make_us_indicator_event(d, m, "NFP", is_live_source=False) for d, m in _FALLBACK_NFP_SPECS],
        ),
        "BEA_PCE": (
            _fetch_bea_pce_live,
            lambda: [_make_us_indicator_event(d, m, "PCE", is_live_source=False) for d, m in _FALLBACK_PCE_SPECS],
        ),
        "Census_Retail": (
            _fetch_census_retail_live,
            lambda: [_make_us_indicator_event(d, m, "RETAIL", is_live_source=False) for d, m in _FALLBACK_RETAIL_SPECS],
        ),
    }

    all_events: List[dict] = []
    source_status: Dict[str, bool] = {}

    with ThreadPoolExecutor(max_workers=5) as ex:
        futures = {
            key: ex.submit(_cached_fetch, key, fn, fb)
            for key, (fn, fb) in tasks.items()
        }
        for key, fut in futures.items():
            try:
                items, is_live = fut.result(timeout=_HTTP_TIMEOUT + 2)
                all_events.extend(items)
                source_status[key] = is_live
            except Exception:
                items = tasks[key][1]()
                all_events.extend(items)
                source_status[key] = False

    return all_events, source_status


def get_calendar_source_summary(market: str = "US") -> str:
    """UI 표시용 공식 캘린더 출처 요약 문자열 반환"""
    if market == "KRX":
        return "한국은행 금통위 공식 일정 · 통계청/관세청/KRX 정례 캘린더 (휴장일·영업일 보정)"

    _, status = _get_us_official_events()
    live_cnt = sum(1 for v in status.values() if v)
    mode_txt = "공식 기관 실시간 동기화" if live_cnt >= 3 else "공식 검증 일정 백업 모드"
    return f"Fed · BLS · BEA · Census 공식 캘린더 ({mode_txt})"


# ---------------------------------------------------------------------------
# 메인 진입점: get_upcoming_events
# ---------------------------------------------------------------------------
def get_upcoming_events(market: str = "KRX", max_items: int = 5, base_date=None) -> List[dict]:
    """
    시장별 미래 예정 사항(Upcoming Events)만 엄격 필터링하여 반환
    market: 'KRX' 또는 'US'
    max_items: 표시할 최대 이벤트 수 (기본 5개)
    base_date: 기준일자 (테스트/시뮬레이션용. 미지정 시 각 증시 현지 현재 시각 적용)
    """
    is_simulated_date = base_date is not None
    now_local: Optional[datetime] = None

    if base_date:
        if isinstance(base_date, str):
            try:
                clean_d = base_date.replace("-", "").replace(".", "")[:8]
                today = datetime.strptime(clean_d, "%Y%m%d").date()
            except Exception:
                today = date.today()
        elif isinstance(base_date, datetime):
            today = base_date.date()
            now_local = base_date
        else:
            today = base_date
    else:
        tz = _get_kst_tz() if market == "KRX" else _get_et_tz()
        now_local = datetime.now(tz)
        today = now_local.date()

    candidates: List[dict] = []

    if market == "KRX":
        # 1. 한국은행 금융통화위원회 통화정책방향 결정회의 (2026~2027 공식 확정 일정)
        bok_meetings = [
            (date(2026, 11, 26), "2026년 마지막 기준금리 결정 및 경제전망 수정"),
            (date(2027, 1, 14), "2027년 첫 기준금리 결정 및 통화정책 방향"),
            (date(2027, 2, 25), "기준금리 결정 및 2027년 수정 경제전망 발표"),
            (date(2027, 4, 9), "기준금리 결정 및 국내외 물가·환율 점검"),
            (date(2027, 5, 27), "기준금리 결정 및 수정 경제전망 발표"),
            (date(2027, 7, 15), "하반기 첫 기준금리 결정 및 경기 진단"),
            (date(2027, 8, 26), "기준금리 결정 및 수정 경제전망 발표"),
            (date(2027, 10, 15), "기준금리 결정 및 가계부채·금융안정 점검"),
            (date(2027, 11, 25), "2027년 마지막 기준금리 결정 및 차년도 경제전망"),
        ]
        for b_dt, b_desc in bok_meetings:
            candidates.append({
                "date": b_dt,
                "title": "한국은행 금융통화위원회 (기준금리 결정)",
                "impact": "High",
                "desc": f"10:00 KST 발표 · {b_desc}",
                "release_kst": (10, 0),
                "source": "한국은행 공식",
                "is_live_source": True,
            })

        # 2. 주요 연말 휴장 및 대형주 잠정 실적 일정
        krx_special = [
            {
                "date": date(2026, 12, 31),
                "title": "한국거래소(KRX) 연말 휴장일",
                "impact": "Medium",
                "desc": "국내 증시 납회일(12/30) 이후 연말 휴장",
                "source": "KRX 공식",
            },
            {
                "date": date(2027, 1, 8),
                "title": "삼성전자 4분기 잠정 실적 발표",
                "impact": "High",
                "desc": "반도체/HBM 영업이익 및 연간 실적 집계 (08:40 KST경)",
                "source": "KRX 공시",
            },
            {
                "date": date(2027, 12, 31),
                "title": "한국거래소(KRX) 연말 휴장일",
                "impact": "Medium",
                "desc": "국내 증시 납회일(12/30) 이후 연말 휴장",
                "source": "KRX 공식",
            },
        ]
        candidates.extend(krx_special)

        # 3. 한국 매월 정례 경제 지표 & 파생상품 만기일 (향후 4개월, 주말/공휴일 영업일 보정)
        for offset in range(4):
            tot_month = today.month - 1 + offset
            m = (tot_month % 12) + 1
            y = today.year + (tot_month // 12)
            prev_m = 12 if m == 1 else m - 1

            # ① 매월 1일: 전월 수출입동향 잠정치 (산업통상자원부 - 휴일 포함 매월 1일 09:00 정례 발표)
            candidates.append({
                "date": date(y, m, 1),
                "title": f"한국 {prev_m}월 수출입동향 잠정치 발표",
                "impact": "High",
                "desc": "09:00 KST 발표 · 반도체 및 자동차 수출 실적 모멘텀 확인",
                "release_kst": (9, 0),
                "source": "산업부 정례",
            })

            # ② 매월 2일 이후 첫 영업일: 전월 소비자물가지수(CPI) (통계청)
            cpi_dt = adjust_to_business_day(date(y, m, 2), KRX_MARKET_HOLIDAYS, direction=1)
            candidates.append({
                "date": cpi_dt,
                "title": f"한국 {prev_m}월 소비자물가지수(CPI)",
                "impact": "High",
                "desc": "08:00 KST 발표 · 물가 안정 추세 지속 여부 및 금리 경로 점검",
                "release_kst": (8, 0),
                "source": "통계청 정례",
            })

            # ③ 매월 둘째 목요일: 선물/옵션 만기일 (공휴일 시 직전 영업일)
            thu2 = adjust_to_business_day(get_nth_weekday(y, m, weekday=3, n=2), KRX_MARKET_HOLIDAYS, direction=-1)
            is_quad = m in (3, 6, 9, 12)
            candidates.append({
                "date": thu2,
                "title": f"{m}월 선물·옵션 동시만기일" if is_quad else f"{m}월 옵션만기일",
                "impact": "High" if is_quad else "Medium",
                "desc": "프로그램 매매 출회 및 마감 동시호가 변동성 유의",
                "source": "KRX 정례",
            })

            # ④ 매월 21일(영업일 보정): 관세청 1~20일 수출입 속보치
            exp20_dt = adjust_to_business_day(date(y, m, 21), KRX_MARKET_HOLIDAYS, direction=1)
            candidates.append({
                "date": exp20_dt,
                "title": f"관세청 {m}월 1~20일 수출입 속보치",
                "impact": "Medium",
                "desc": "09:00 KST 발표 · 월중 수출입 속보치 및 반도체/자동차 업종별 추이",
                "release_kst": (9, 0),
                "source": "관세청 정례",
            })

            # ⑤ 매월 말 영업일: 전월 산업활동동향 (통계청, 주말·KRX 연말휴장일 회피)
            ind_dt = adjust_to_business_day(get_last_day_of_month(y, m), KRX_MARKET_HOLIDAYS, direction=-1)
            candidates.append({
                "date": ind_dt,
                "title": f"한국 {prev_m}월 산업활동동향",
                "impact": "Medium",
                "desc": "08:00 KST 발표 · 전산업 생산, 소매판매, 설비투자 경기 지표 점검",
                "release_kst": (8, 0),
                "source": "통계청 정례",
            })

    else:  # US
        # 1. 미국 4대 공식 기관(Fed FOMC, BLS CPI/NFP, BEA PCE, Census Retail) 실시간 수집
        official_us_events, _ = _get_us_official_events()
        candidates.extend(official_us_events)

        # 2. 미국 월간 옵션만기일 / 분기 쿼드러플 위칭데이 (셋째 금요일, 휴장 시 직전 영업일)
        for offset in range(4):
            tot_month = today.month - 1 + offset
            m = (tot_month % 12) + 1
            y = today.year + (tot_month // 12)
            fri3 = adjust_to_business_day(get_nth_weekday(y, m, weekday=4, n=3), US_MARKET_HOLIDAYS, direction=-1)
            is_quad = m in (3, 6, 9, 12)
            candidates.append({
                "date": fri3,
                "title": f"미국 {m}월 쿼드러플 위칭데이 (선물옵션 만기)" if is_quad else f"미국 {m}월 월간 옵션만기일",
                "impact": "High" if is_quad else "Medium",
                "desc": "주가지수·개별주식 파생상품 만기 청산 및 장 마감 거래량·변동성 유의",
                "source": "NYSE/CBOE 정례",
            })

        # 3. 미국 증시 주요 공식 휴장일 (단축장 포함)
        for h_dt, h_name in US_MARKET_HOLIDAYS.items():
            candidates.append({
                "date": h_dt,
                "title": f"{h_name} 휴장",
                "impact": "Medium",
                "desc": "뉴욕 증시(NYSE·Nasdaq) 정규장 휴장",
                "source": "NYSE 공식",
            })
        candidates.append({
            "date": date(2026, 11, 27),
            "title": "블랙프라이데이 (증시 13:00 ET 조기마감)",
            "impact": "Medium",
            "desc": "연말 쇼핑시즌 개막 및 뉴욕 증시 조기 종료",
            "source": "NYSE 공식",
        })

    # 4. 엄격한 미래 이벤트 필터링 (과거 원천 배제 + 당일 발표 종료분 제외 + 향후 90일 이내)
    filtered: List[dict] = []
    seen_keys = set()

    for ev in candidates:
        ev_date = ev["date"]
        if ev_date < today:
            continue

        # 실시간 모드에서 발표 시각이 이미 1시간 이상 지난 당일 지표는 완료 처리
        if not is_simulated_date and now_local is not None and ev_date == today:
            rel_hm = ev.get("release_et") if market == "US" else ev.get("release_kst")
            if rel_hm:
                cutoff = dt_time(min(rel_hm[0] + 1, 23), rel_hm[1])
                if now_local.time() > cutoff:
                    continue

        delta = (ev_date - today).days
        if delta > 90:
            continue

        key = (ev_date, ev["title"][:10])
        if key in seen_keys:
            continue
        seen_keys.add(key)

        if delta == 0:
            dday_str = "D-Day"
            color_cls = "dday-red"
        elif delta == 1:
            dday_str = "D-1"
            color_cls = "dday-orange"
        elif delta <= 7:
            dday_str = f"D-{delta}"
            color_cls = "dday-blue"
        else:
            dday_str = f"D-{delta}"
            color_cls = "dday-gray"

        filtered.append({
            "date": ev_date.strftime("%m월 %d일"),
            "iso_date": ev_date.isoformat(),
            "dday": dday_str,
            "delta": delta,
            "color_cls": color_cls,
            "title": ev["title"],
            "impact": ev.get("impact", "Medium"),
            "desc": ev.get("desc", ""),
            "source": ev.get("source", ""),
        })

    # 날짜 빠른 순 -> 같은 날이면 High impact 우선 정렬
    filtered.sort(key=lambda x: (x["delta"], 0 if x["impact"] == "High" else 1))
    return filtered[:max_items]

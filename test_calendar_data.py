"""
test_calendar_data.py
공식 1차 기관 캘린더 파싱 및 일정 무결성 자동 검증 테스트
"""

from datetime import date
import unittest
from unittest.mock import patch

import calendar_data


class TestCalendarDataIntegrity(unittest.TestCase):
    def setUp(self):
        calendar_data.clear_calendar_cache()

    def test_live_official_us_feeds_parse_accurately(self):
        """Fed, BLS(CPI/NFP), BEA(PCE), Census(Retail) 공식 파서가 정상 동작하고 2026년 12월 FOMC를 12/9로 추출하는지 검증"""
        events, status = calendar_data._get_us_official_events()
        self.assertGreater(len(events), 20, "공식 US 캘린더 이벤트 수가 비정상적으로 적습니다.")

        # 5개 공식 소스 모두 실시간 수집 성공 확인
        for src_name, is_live in status.items():
            self.assertTrue(is_live, f"{src_name} 공식 사이트 실시간 파싱 실패")

        # 2026년 12월 FOMC가 12월 9일(수)로 정확히 파싱되었는지 확인 (기존 오기입 12/16 배제)
        fomc_dec_2026 = [
            e for e in events
            if "FOMC" in e["title"] and e["date"].year == 2026 and e["date"].month == 12
        ]
        self.assertEqual(len(fomc_dec_2026), 1)
        self.assertEqual(fomc_dec_2026[0]["date"], date(2026, 12, 9))
        self.assertIn("점도표", fomc_dec_2026[0]["title"])
        self.assertIn("12/8~9", fomc_dec_2026[0]["desc"])

        # 2026년 11월 CPI가 12월 10일(목)인지 확인 (기존 토요일 12/12 오류 수정 확인)
        cpi_dec_2026 = [
            e for e in events
            if "CPI" in e["title"] and e["date"].year == 2026 and e["date"].month == 12
        ]
        self.assertEqual(len(cpi_dec_2026), 1)
        self.assertEqual(cpi_dec_2026[0]["date"], date(2026, 12, 10))

        # 2026년 11월 PCE가 12월 23일(수)인지 확인 (기존 크리스마스 12/25 오류 수정 확인)
        pce_dec_2026 = [
            e for e in events
            if "PCE" in e["title"] and e["date"].year == 2026 and e["date"].month == 12
        ]
        self.assertEqual(len(pce_dec_2026), 1)
        self.assertEqual(pce_dec_2026[0]["date"], date(2026, 12, 23))

        # 2026년 12월 고용보고서(NFP)가 2027년 1월 8일(금)인지 확인 (기존 신정 1/1 오류 수정 확인)
        nfp_jan_2027 = [
            e for e in events
            if "고용보고서" in e["title"] and e["date"].year == 2027 and e["date"].month == 1
        ]
        self.assertEqual(len(nfp_jan_2027), 1)
        self.assertEqual(nfp_jan_2027[0]["date"], date(2027, 1, 8))

    def test_no_us_macro_indicator_on_weekend_or_holiday(self):
        """미국 핵심 거시 지표(FOMC/CPI/NFP/PCE/소매판매)가 주말이나 미국 공식 휴장일에 배정되지 않았는지 검증"""
        events, _ = calendar_data._get_us_official_events()
        for e in events:
            d = e["date"]
            self.assertLess(d.weekday(), 5, f"주말에 미국 지표가 배정됨: {e['title']} ({d})")
            self.assertNotIn(
                d,
                calendar_data.US_MARKET_HOLIDAYS,
                f"미국 휴장일에 지표가 배정됨: {e['title']} ({d})",
            )

    def test_fallback_works_when_network_fails(self):
        """외부 공식 사이트 전체 네트워크 장애 시에도 검증된 공식 Fallback 일정으로 정상 반환되는지 검증"""
        calendar_data.clear_calendar_cache()
        with patch("calendar_data.requests.get", side_effect=ConnectionError("offline")):
            us_events = calendar_data.get_upcoming_events("US", max_items=5, base_date=date(2026, 12, 5))
            self.assertEqual(len(us_events), 5)
            # 첫 번째 일정이 12/09 FOMC인지 확인
            self.assertEqual(us_events[0]["iso_date"], "2026-12-09")
            self.assertIn("FOMC", us_events[0]["title"])
            # 두 번째 일정이 12/10 CPI인지 확인
            self.assertEqual(us_events[1]["iso_date"], "2026-12-10")
            self.assertIn("CPI", us_events[1]["title"])

    def test_strict_future_only_and_krx_business_day_adjustment(self):
        """다양한 기준일에서 과거 일정이 0건이고, KRX 정례 지표(CPI/산업활동동향/만기일)가 주말·휴장일을 피하는지 검증"""
        test_dates = [
            date(2026, 12, 5),
            date(2026, 12, 20),
            date(2027, 1, 1),
            date(2027, 3, 10),
            date(2027, 6, 1),
        ]
        for base_d in test_dates:
            for market in ("KRX", "US"):
                evs = calendar_data.get_upcoming_events(market, max_items=5, base_date=base_d)
                self.assertGreater(len(evs), 0, f"{market} {base_d} 일정 비어 있음")
                for e in evs:
                    ev_d = date.fromisoformat(e["iso_date"])
                    self.assertGreaterEqual(ev_d, base_d, f"과거 일정 노출: {market} {e}")
                    self.assertLessEqual((ev_d - base_d).days, 90, f"90일 초과 일정 노출: {market} {e}")

        # 2026년 12월 한국 산업활동동향이 KRX 연말휴장일(12/31)이 아닌 12/30으로 보정되었는지 검증
        krx_dec = calendar_data.get_upcoming_events("KRX", max_items=10, base_date=date(2026, 12, 5))
        ind_events = [e for e in krx_dec if "산업활동동향" in e["title"]]
        self.assertTrue(ind_events)
        self.assertEqual(ind_events[0]["iso_date"], "2026-12-30")


if __name__ == "__main__":
    unittest.main(verbosity=2)

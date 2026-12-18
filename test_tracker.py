"""Unit tests for Thailand flight tracker."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tracker


class TrackerTests(unittest.TestCase):
    def test_build_search_specs_has_all_8_open_jaw_combinations(self) -> None:
        specs = tracker.build_search_specs()
        self.assertEqual(len(specs), 8)
        for s in specs:
            self.assertEqual(s.out_from, "IST")
            self.assertEqual(s.ret_to, "IST")
            self.assertNotEqual(s.out_to, s.ret_from)
            if s.out_date == "2027-03-05":
                self.assertEqual(s.out_times, "22,23")
                self.assertEqual(s.min_dep_hour, 22)
            else:
                self.assertEqual(s.out_date, "2027-03-06")
                self.assertEqual(s.min_dep_hour, 0)

    def test_layover_and_departure_hour_filters(self) -> None:
        valid_opt = {
            "price": 38500,
            "total_duration": 1019,  # 16h 59m (allowed)
            "layovers": [{"duration": 300, "id": "DOH"}],
            "flights": [{"departure_airport": {"time": "2027-03-05 22:15"}}],
        }
        too_early_opt = {
            "price": 35000,
            "total_duration": 840,
            "layovers": [{"duration": 180, "id": "DOH"}],
            "flights": [{"departure_airport": {"time": "2027-03-05 21:50"}}],
        }
        long_layover_opt = {
            "price": 34000,
            "total_duration": 1000,
            "layovers": [{"duration": 1020, "id": "AUH"}],  # 17 hours layover
            "flights": [{"departure_airport": {"time": "2027-03-05 23:10"}}],
        }
        exactly_17h_opt = {
            "price": 33000,
            "total_duration": 1020,  # 17h 00m (rejected: 17h and above)
            "layovers": [{"duration": 300, "id": "AUH"}],
            "flights": [{"departure_airport": {"time": "2027-03-05 23:10"}}],
        }
        self.assertTrue(
            tracker.is_valid_option(
                valid_opt, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22
            )
        )
        self.assertFalse(
            tracker.is_valid_option(
                too_early_opt, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22
            )
        )
        self.assertFalse(
            tracker.is_valid_option(
                long_layover_opt, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22
            )
        )
        self.assertFalse(
            tracker.is_valid_option(
                exactly_17h_opt, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22
            )
        )

    def test_pick_best_candidate_resolves_return_and_baggage(self) -> None:
        spec = tracker.build_search_specs()[0]
        initial = {
            "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights?q=init"},
            "best_flights": [
                {
                    "price": 39500,
                    "departure_token": "dep_tok_1",
                    "layovers": [{"duration": 120, "id": "DOH"}],
                    "flights": [
                        {
                            "airline": "Qatar Airways",
                            "departure_airport": {"id": "IST", "time": "2027-03-05 23:05"},
                            "arrival_airport": {"id": "DOH", "time": "2027-03-06 03:20"},
                        },
                        {
                            "airline": "Qatar Airways",
                            "departure_airport": {"id": "DOH", "time": "2027-03-06 05:20"},
                            "arrival_airport": {"id": "BKK", "time": "2027-03-06 16:00"},
                        },
                    ],
                }
            ],
        }

        def fake_fetch(_url: str, params: dict) -> dict:
            if params.get("departure_token") == "dep_tok_1":
                return {
                    "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights?q=final"},
                    "best_flights": [
                        {
                            "price": 38900,
                            "booking_token": "book_tok_1",
                            "layovers": [{"duration": 180, "id": "DOH"}],
                            "flights": [
                                {
                                    "airline": "Qatar Airways",
                                    "departure_airport": {"id": "HKT", "time": "2027-03-13 09:00"},
                                    "arrival_airport": {"id": "IST", "time": "2027-03-13 19:30"},
                                }
                            ],
                        }
                    ],
                }
            if params.get("booking_token") == "book_tok_1":
                return {
                    "booking_options": [
                        {
                            "together": {
                                "book_with": "Qatar Airways",
                                "price": 38900,
                                "baggage_prices": ["1 free carry-on", "25kg checked bag included"],
                            }
                        }
                    ]
                }
            raise AssertionError(f"Unexpected params: {params}")

        budget = [4]
        picked = tracker.pick_best_candidate(
            spec,
            initial,
            api_key="test",
            max_layover_minutes=900,
            max_price_try=40000,
            drilldown_budget=budget,
            fetch_fn=fake_fetch,
        )
        self.assertIsNotNone(picked)
        assert picked is not None
        self.assertEqual(picked["price_try"], 38900)
        self.assertEqual(picked["return_leg"]["route"], "HKT→IST")
        self.assertTrue(any("25kg checked bag" in b for b in picked["baggage"]))
        self.assertEqual(budget[0], 2)

        msg = tracker.format_result_block(picked)
        self.assertIn("38.900 TL", msg)
        self.assertIn("25kg checked bag included", msg)

    def test_monthly_quota_guard_skips_when_exhausted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            month_key = tracker.now_trt().strftime("%Y-%m")
            (tmp_dir / ".env").write_text(
                "SERPAPI_API_KEY=real_key\nMONTHLY_API_LIMIT=245\n",
                encoding="utf-8",
            )
            (tmp_dir / "history.json").write_text(
                json.dumps({"monthly_api_calls": {month_key: 240}}),
                encoding="utf-8",
            )
            with patch.object(tracker, "BASE_DIR", tmp_dir), patch.object(
                tracker, "http_get_json"
            ) as mock_get:
                rc = tracker.run_tracker(dry_run=False, force_summary=False)
            self.assertEqual(rc, 0)
            mock_get.assert_not_called()

    def test_daily_summary_sent_only_once_per_day_above_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            (tmp_dir / ".env").write_text(
                "SERPAPI_API_KEY=real_key\nTELEGRAM_BOT_TOKEN=tok\nTELEGRAM_CHAT_ID=123\nMAX_PRICE_TRY=40000\n",
                encoding="utf-8",
            )
            sample_resp = {
                "best_flights": [
                    {
                        "price": 45000,
                        "layovers": [{"duration": 120}],
                        "flights": [
                            {
                                "airline": "TK",
                                "departure_airport": {"id": "IST", "time": "2027-03-05 23:30"},
                                "arrival_airport": {"id": "BKK", "time": "2027-03-06 14:00"},
                            }
                        ],
                    }
                ]
            }
            with patch.object(tracker, "BASE_DIR", tmp_dir), patch.object(
                tracker, "http_get_json", return_value=sample_resp
            ), patch.object(tracker, "send_telegram") as mock_tg:
                tracker.run_tracker(dry_run=False, force_summary=False)
                tracker.run_tracker(dry_run=False, force_summary=False)
            self.assertEqual(mock_tg.call_count, 1)

    def test_fast_flights_leg_duration_and_open_jaw_pairing(self) -> None:
        def _seg(frm, to, dep_d, dep_t, arr_d, arr_t, dur):
            return SimpleNamespace(
                from_airport=SimpleNamespace(code=frm),
                to_airport=SimpleNamespace(code=to),
                departure=SimpleNamespace(date=dep_d, time=dep_t),
                arrival=SimpleNamespace(date=arr_d, time=arr_t),
                duration=dur,
            )

        # Valid outbound: 2027-03-05 22:30 -> 04:00 (+1) -> 06:00 -> 14:00 (2h layover + 11h fly = 780m)
        good_out = SimpleNamespace(
            price=18000,
            airlines=["Air Astana"],
            flights=[
                _seg("IST", "ALA", (2027, 3, 5), (22, 30), (2027, 3, 6), (4, 0), 330),
                _seg("ALA", "BKK", (2027, 3, 6), (6, 0), (2027, 3, 6), (14, 0), 330),
            ],
        )
        # Invalid return: 16h Delhi layover -> 1765m total (> 1019m)
        long_ret = SimpleNamespace(
            price=19000,
            airlines=["IndiGo"],
            flights=[
                _seg("HKT", "DEL", (2027, 3, 13), (11, 50), (2027, 3, 13), (15, 20), 270),
                _seg("DEL", "IST", (2027, 3, 14), (7, 20), (2027, 3, 14), (13, 15), 535),
            ],
        )
        # Valid return: 5h 05m layover + 710m fly = 1015m (<= 1019m)
        good_ret = SimpleNamespace(
            price=21500,
            airlines=["THAI"],
            flights=[
                _seg("HKT", "BKK", (2027, 3, 13), (17, 10), (2027, 3, 13), (18, 40), 90),
                _seg("BKK", "IST", (2027, 3, 13), (23, 45), (2027, 3, 14), (6, 5), 620),
            ],
        )

        parsed_out = tracker.parse_fast_flight(good_out, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22)
        self.assertIsNotNone(parsed_out)
        assert parsed_out is not None
        self.assertEqual(parsed_out["total_duration_min"], 780)
        self.assertEqual(parsed_out["max_layover_min"], 120)

        self.assertIsNone(
            tracker.parse_fast_flight(long_ret, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=0)
        )
        parsed_ret = tracker.parse_fast_flight(good_ret, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=0)
        self.assertIsNotNone(parsed_ret)
        assert parsed_ret is not None
        self.assertEqual(parsed_ret["total_duration_min"], 1015)

        spec = tracker.build_search_specs()[0]  # IST->BKK 03-05 / HKT->IST 03-13
        combined = tracker.combine_fast_pair(spec, parsed_out, parsed_ret)
        self.assertEqual(combined["price_try"], 39500)
        self.assertEqual(combined["outbound"]["route"], "IST→BKK")
        self.assertEqual(combined["return_leg"]["route"], "HKT→IST")
        self.assertIn("2x tek yön", tracker.format_result_block(combined))

        zero_price = SimpleNamespace(price=0, airlines=["X"], flights=good_out.flights)
        self.assertIsNone(tracker.parse_fast_flight(zero_price, 900, 1019, 0))

    def test_fetch_fast_flights_deduplicates_8_legs_and_isolates_history(self) -> None:
        calls: list[tuple[str, str, str]] = []

        def fake_leg_fetcher(frm, to, date_str, min_dep, max_lay, max_dur):
            calls.append((frm, to, date_str))
            return {
                "price_try": 18000 if frm == "IST" else 20000,
                "route": f"{frm}→{to}",
                "dep": f"{date_str} 22:30",
                "arr": f"{date_str} 14:00",
                "airlines": "TestAir",
                "stops": 1,
                "max_layover_min": 120,
                "total_duration_min": 780,
            }

        specs = tracker.build_search_specs()
        errors: list[str] = []
        results = tracker.fetch_fast_flights_results(
            specs, 900, 1019, errors, leg_fetcher=fake_leg_fetcher, leg_delay_seconds=0.0
        )
        self.assertEqual(len(calls), 8)
        self.assertEqual(len(results), 8)
        self.assertEqual(errors, [])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            (tmp_dir / ".env").write_text(
                "SERPAPI_API_KEY=real_key\nTELEGRAM_BOT_TOKEN=bot_tok\nTELEGRAM_CHAT_ID=123\nMAX_PRICE_TRY=40000\n",
                encoding="utf-8",
            )
            serp_resp = {
                "best_flights": [
                    {
                        "price": 36000,
                        "total_duration": 840,
                        "layovers": [{"duration": 120, "id": "DOH"}],
                        "flights": [
                            {"airline": "Qatar", "departure_airport": {"id": "IST", "time": "2027-03-05 22:15"}, "arrival_airport": {"id": "BKK", "time": "2027-03-06 14:15"}},
                        ],
                    }
                ]
            }
            high_fast_leg = {
                "price_try": 22000,
                "route": "IST→BKK",
                "dep": "2027-03-05 22:30",
                "arr": "2027-03-06 14:00",
                "airlines": "TestAir",
                "stops": 1,
                "max_layover_min": 120,
                "total_duration_min": 780,
            }
            with patch.object(tracker, "BASE_DIR", tmp_dir), patch.object(
                tracker, "http_get_json", return_value=serp_resp
            ), patch.object(tracker, "_query_fast_flights_leg", return_value=high_fast_leg), patch.object(
                tracker, "send_telegram"
            ) as mock_tg:
                tracker.run_tracker(dry_run=False, force_summary=False, source="serpapi")
                tracker.run_tracker(dry_run=False, force_summary=False, source="fast")

            history = tracker.load_history(tmp_dir / "history.json")
            self.assertIn(specs[0].key, history["last_alerted_price"])
            self.assertEqual(history["last_alerted_price"][specs[0].key], 36000)
            self.assertEqual(mock_tg.call_count, 2)

    def test_telegram_failure_does_not_commit_alert_or_summary_and_errors_do_not_silence_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            (tmp_dir / ".env").write_text(
                "SERPAPI_API_KEY=real_key\nTELEGRAM_BOT_TOKEN=bot_tok\nTELEGRAM_CHAT_ID=123\nMAX_PRICE_TRY=40000\n",
                encoding="utf-8",
            )
            high_fast_leg = {
                "price_try": 22000,
                "route": "IST→BKK",
                "dep": "2027-03-05 22:30",
                "arr": "2027-03-06 14:00",
                "airlines": "TestAir",
                "stops": 1,
                "max_layover_min": 120,
                "total_duration_min": 780,
            }
            with patch.object(tracker, "BASE_DIR", tmp_dir), patch.object(
                tracker, "_query_fast_flights_leg", return_value=high_fast_leg
            ), patch.object(tracker, "send_telegram", side_effect=RuntimeError("tg down")):
                tracker.run_tracker(dry_run=False, force_summary=False, source="fast")

            history = tracker.load_history(tmp_dir / "history.json")
            self.assertNotIn("fast", history["last_summary_dates"])
            self.assertTrue(any("telegram_send" in e for e in history["runs"][-1]["errors"]))

            with patch.object(tracker, "BASE_DIR", tmp_dir), patch.object(
                tracker, "_query_fast_flights_leg", side_effect=RuntimeError("rate limit")
            ), patch.object(tracker, "send_telegram") as mock_tg:
                tracker.run_tracker(dry_run=False, force_summary=False, source="fast")

            history2 = tracker.load_history(tmp_dir / "history.json")
            self.assertNotIn("fast", history2["last_summary_dates"])
            self.assertEqual(mock_tg.call_count, 1)

    def test_parse_searchapi_flight_filters_and_formats(self) -> None:
        seg1 = SimpleNamespace(
            departure=SimpleNamespace(code="IST", date="2027-03-05", time="22:30"),
            arrival=SimpleNamespace(code="DOH", date="2027-03-06", time="02:30"),
        )
        seg2 = SimpleNamespace(
            departure=SimpleNamespace(code="DOH", date="2027-03-06", time="05:00"),
            arrival=SimpleNamespace(code="BKK", date="2027-03-06", time="15:00"),
        )
        good = SimpleNamespace(
            price=19500,
            airlines="Qatar Airways",
            duration_min=750,
            segments=[seg1, seg2],
            layovers=[SimpleNamespace(duration_min=150)],
        )
        parsed = tracker.parse_searchapi_flight(good, max_layover_minutes=900, max_total_duration_minutes=1019, min_dep_hour=22)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["price_try"], 19500)
        self.assertEqual(parsed["route"], "IST→BKK")
        self.assertEqual(parsed["max_layover_min"], 150)

        short_layover = SimpleNamespace(
            price=18000,
            airlines="X",
            duration_min=600,
            segments=[seg1, seg2],
            layovers=[SimpleNamespace(duration_min=30)],
        )
        self.assertIsNone(tracker.parse_searchapi_flight(short_layover, 900, 1019, 22))


if __name__ == "__main__":
    unittest.main()

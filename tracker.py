"""Thailand open-jaw flight price tracker using SerpApi Google Flights and Telegram."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception

BASE_DIR = Path(__file__).resolve().parent
SERPAPI_URL = "https://serpapi.com/search.json"
TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"

OUTBOUND_WINDOWS = (
    ("2027-03-05", "22,23", 22),  # 5 Mart 22:00+ TRT
    ("2027-03-06", "0,23", 0),    # 6 Mart tum gun
)
RETURN_DATES = ("2027-03-13", "2027-03-14")
OPEN_JAW_ROUTES = (
    ("IST", "BKK", "HKT", "IST", "İstanbul → Bangkok / Phuket → İstanbul"),
    ("IST", "HKT", "BKK", "IST", "İstanbul → Phuket / Bangkok → İstanbul"),
)


@dataclass(frozen=True)
class SearchSpec:
    label: str
    out_from: str
    out_to: str
    out_date: str
    out_times: str
    min_dep_hour: int
    ret_from: str
    ret_to: str
    ret_date: str

    @property
    def key(self) -> str:
        return f"{self.out_from}->{self.out_to}@{self.out_date}|{self.ret_from}->{self.ret_to}@{self.ret_date}"


def load_env(env_path: Path) -> dict[str, str]:
    """Load key=value pairs from .env without overriding existing environment vars."""
    values = dict(os.environ)
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values.setdefault(key.strip(), val.strip().strip('"').strip("'"))
    return values


def build_search_specs() -> list[SearchSpec]:
    """Generate all 8 open-jaw outbound/return date combinations."""
    specs: list[SearchSpec] = []
    for out_from, out_to, ret_from, ret_to, label in OPEN_JAW_ROUTES:
        for out_date, out_times, min_hour in OUTBOUND_WINDOWS:
            for ret_date in RETURN_DATES:
                specs.append(
                    SearchSpec(
                        label=label,
                        out_from=out_from,
                        out_to=out_to,
                        out_date=out_date,
                        out_times=out_times,
                        min_dep_hour=min_hour,
                        ret_from=ret_from,
                        ret_to=ret_to,
                        ret_date=ret_date,
                    )
                )
    return specs


def http_get_json(url: str, params: dict[str, str], timeout: int = 30) -> dict:
    """Perform a GET request and return parsed JSON."""
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{query}", method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_json(url: str, payload: dict, timeout: int = 20) -> dict:
    """Perform a JSON POST request and return parsed JSON."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_serpapi_params(
    spec: SearchSpec,
    api_key: str,
    max_layover_minutes: int,
    max_total_duration_minutes: int = 1019,
) -> dict[str, str]:
    """Build SerpApi multi-city Google Flights query parameters."""
    legs = [
        {
            "departure_id": spec.out_from,
            "arrival_id": spec.out_to,
            "date": spec.out_date,
            "times": spec.out_times,
        },
        {
            "departure_id": spec.ret_from,
            "arrival_id": spec.ret_to,
            "date": spec.ret_date,
        },
    ]
    return {
        "engine": "google_flights",
        "type": "3",
        "multi_city_json": json.dumps(legs, separators=(",", ":")),
        "currency": "TRY",
        "hl": "tr",
        "gl": "tr",
        "adults": "1",
        "bags": "1",
        "layover_duration": f"45,{max_layover_minutes}",
        "max_duration": str(max_total_duration_minutes),
        "api_key": api_key,
    }


def _parse_hour(time_str: str) -> int | None:
    """Extract hour (0-23) from Google Flights timestamp like '2027-03-05 23:15'."""
    if not time_str:
        return None
    parts = time_str.strip().split()
    hhmm = parts[-1] if parts else ""
    try:
        return int(hhmm.split(":")[0])
    except (ValueError, IndexError):
        return None


def is_valid_option(
    option: dict,
    max_layover_minutes: int,
    min_dep_hour: int = 0,
    check_dep_hour: bool = True,
    max_total_duration_minutes: int = 1019,
) -> bool:
    """Check total journey duration, layover durations, and optional minimum departure hour."""
    price = option.get("price")
    if not isinstance(price, (int, float)) or price <= 0:
        return False

    total_duration = option.get("total_duration")
    if isinstance(total_duration, (int, float)) and total_duration > max_total_duration_minutes:
        return False

    for layover in option.get("layovers") or []:
        duration = layover.get("duration")
        if isinstance(duration, (int, float)) and duration > max_layover_minutes:
            return False

    flights = option.get("flights") or []
    if check_dep_hour and min_dep_hour > 0 and flights:
        dep_time = (flights[0].get("departure_airport") or {}).get("time", "")
        dep_hour = _parse_hour(dep_time)
        if dep_hour is not None and dep_hour < min_dep_hour:
            return False

    return True


def summarize_leg(flights: list[dict], layovers: list[dict], total_duration: int | None = None) -> dict:
    """Extract compact route, airline, timing, total duration, and max-layover summary for a leg."""
    if not flights:
        return {
            "route": "?",
            "airlines": "?",
            "dep": "?",
            "arr": "?",
            "max_layover_min": 0,
            "total_duration_min": 0,
        }
    first_dep = flights[0].get("departure_airport") or {}
    last_arr = flights[-1].get("arrival_airport") or {}
    airlines = sorted({f.get("airline", "") for f in flights if f.get("airline")})
    max_layover = max(
        (int(l["duration"]) for l in (layovers or []) if isinstance(l.get("duration"), (int, float))),
        default=0,
    )
    return {
        "route": f"{first_dep.get('id', '?')}→{last_arr.get('id', '?')}",
        "dep": first_dep.get("time", "?"),
        "arr": last_arr.get("time", "?"),
        "airlines": ", ".join(airlines) or "?",
        "stops": len(layovers or []),
        "max_layover_min": max_layover,
        "total_duration_min": int(total_duration) if isinstance(total_duration, (int, float)) else 0,
    }


def extract_baggage_info(booking_response: dict) -> list[str]:
    """Extract concise vendor/baggage lines from SerpApi booking_options response."""
    notes: list[str] = []
    for item in (booking_response.get("booking_options") or [])[:3]:
        block = item.get("together") or item.get("departing") or {}
        vendor = block.get("book_with")
        price = block.get("price")
        bags = block.get("baggage_prices") or []
        if vendor and bags:
            price_txt = f" ({price:,} TL)".replace(",", ".") if isinstance(price, (int, float)) else ""
            notes.append(f"{vendor}{price_txt}: {', '.join(bags)}")
    return notes


def pick_best_candidate(
    spec: SearchSpec,
    initial_data: dict,
    api_key: str,
    max_layover_minutes: int,
    max_price_try: int,
    drilldown_budget: list[int],
    fetch_fn=http_get_json,
    max_total_duration_minutes: int = 1019,
) -> dict | None:
    """Select cheapest valid itinerary for a SearchSpec, optionally resolving return leg and baggage."""
    options = (initial_data.get("best_flights") or []) + (initial_data.get("other_flights") or [])
    valid = [
        opt for opt in options
        if is_valid_option(
            opt,
            max_layover_minutes,
            spec.min_dep_hour,
            check_dep_hour=True,
            max_total_duration_minutes=max_total_duration_minutes,
        )
    ]
    if not valid:
        return None

    valid.sort(key=lambda o: o["price"])
    google_url = (initial_data.get("search_metadata") or {}).get("google_flights_url", "")

    best = None
    outbound_summary = None
    return_summary = None
    final_price = 0
    booking_token = None

    for candidate in valid[:3]:
        cand_price = int(candidate["price"])
        cand_out = summarize_leg(
            candidate.get("flights") or [],
            candidate.get("layovers") or [],
            candidate.get("total_duration"),
        )
        cand_booking = candidate.get("booking_token")
        dep_token = candidate.get("departure_token")

        # Multi-city responses often return departure_token on leg 1; resolve leg 2 only for promising fares.
        if dep_token and cand_price <= max_price_try + 3000 and drilldown_budget[0] > 0:
            drilldown_budget[0] -= 1
            ret_params = build_serpapi_params(
                spec, api_key, max_layover_minutes, max_total_duration_minutes
            )
            ret_params["departure_token"] = dep_token
            ret_data = fetch_fn(SERPAPI_URL, ret_params)
            ret_options = (ret_data.get("best_flights") or []) + (ret_data.get("other_flights") or [])
            valid_ret = [
                opt for opt in ret_options
                if is_valid_option(
                    opt,
                    max_layover_minutes,
                    check_dep_hour=False,
                    max_total_duration_minutes=max_total_duration_minutes,
                )
            ]
            if not valid_ret:
                continue
            valid_ret.sort(key=lambda o: o["price"])
            chosen_ret = valid_ret[0]
            best = candidate
            outbound_summary = cand_out
            return_summary = summarize_leg(
                chosen_ret.get("flights") or [],
                chosen_ret.get("layovers") or [],
                chosen_ret.get("total_duration"),
            )
            final_price = int(chosen_ret["price"])
            booking_token = chosen_ret.get("booking_token") or cand_booking
            google_url = (ret_data.get("search_metadata") or {}).get("google_flights_url", google_url)
            break

        best = candidate
        outbound_summary = cand_out
        final_price = cand_price
        booking_token = cand_booking
        break

    if best is None or outbound_summary is None:
        return None

    baggage_notes: list[str] = []
    if booking_token and final_price <= max_price_try and drilldown_budget[0] > 0:
        drilldown_budget[0] -= 1
        book_data = fetch_fn(
            SERPAPI_URL,
            {
                "engine": "google_flights",
                "booking_token": booking_token,
                "currency": "TRY",
                "hl": "tr",
                "gl": "tr",
                "api_key": api_key,
            },
        )
        baggage_notes = extract_baggage_info(book_data)

    return {
        "key": spec.key,
        "label": spec.label,
        "out_date": spec.out_date,
        "ret_date": spec.ret_date,
        "price_try": final_price,
        "outbound": outbound_summary,
        "return_leg": return_summary,
        "baggage": baggage_notes,
        "url": google_url,
    }


def _count_calls(drilldown_budget: list[int], initial_budget: int, base_calls: int) -> int:
    return base_calls + max(0, initial_budget - drilldown_budget[0])


def now_trt() -> datetime:
    """Return current time in Europe/Istanbul (UTC+3)."""
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo("Europe/Istanbul"))
        except ZoneInfoNotFoundError:
            pass
    return datetime.now(timezone(timedelta(hours=3)))


def _fmt_dt(date_tuple: tuple[int, int, int], time_tuple: tuple[int, int]) -> str:
    return f"{date_tuple[0]:04d}-{date_tuple[1]:02d}-{date_tuple[2]:02d} {time_tuple[0]:02d}:{time_tuple[1]:02d}"


def parse_fast_flight(
    flight_obj,
    max_layover_minutes: int,
    max_total_duration_minutes: int,
    min_dep_hour: int = 0,
    min_layover_minutes: int = 0,
) -> dict | None:
    """Validate and summarize a fast-flights one-way Flights object."""
    price = getattr(flight_obj, "price", None)
    if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
        return None

    segments = getattr(flight_obj, "flights", None) or []
    if not segments:
        return None

    try:
        first_dep = segments[0].departure
        if min_dep_hour > 0 and first_dep.time[0] < min_dep_hour:
            return None

        fly_minutes = 0
        layovers: list[int] = []
        for idx, seg in enumerate(segments):
            dur = getattr(seg, "duration", 0)
            if isinstance(dur, bool) or not isinstance(dur, (int, float)) or dur <= 0:
                return None
            fly_minutes += int(dur)
            if idx + 1 < len(segments):
                prev_arr = datetime(*seg.arrival.date, *seg.arrival.time)
                next_dep = datetime(*segments[idx + 1].departure.date, *segments[idx + 1].departure.time)
                layover_min = int((next_dep - prev_arr).total_seconds() // 60)
                if layover_min < min_layover_minutes or layover_min > max_layover_minutes:
                    return None
                layovers.append(layover_min)

        total_duration_min = fly_minutes + sum(layovers)
        if total_duration_min > max_total_duration_minutes:
            return None

        last_arr = segments[-1].arrival
        route = f"{segments[0].from_airport.code}→{segments[-1].to_airport.code}"
        dep_str = _fmt_dt(first_dep.date, first_dep.time)
        arr_str = _fmt_dt(last_arr.date, last_arr.time)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None

    airlines = sorted({a for a in (getattr(flight_obj, "airlines", None) or []) if a})
    return {
        "price_try": int(price),
        "route": route,
        "dep": dep_str,
        "arr": arr_str,
        "airlines": ", ".join(airlines) or "?",
        "stops": max(0, len(segments) - 1),
        "max_layover_min": max(layovers, default=0),
        "total_duration_min": total_duration_min,
    }


def combine_fast_pair(spec: SearchSpec, outbound: dict, return_leg: dict, url: str = "") -> dict:
    """Combine one-way outbound and return summaries into an open-jaw result."""
    return {
        "key": f"fast:{spec.key}",
        "source": "fast",
        "label": spec.label,
        "out_date": spec.out_date,
        "ret_date": spec.ret_date,
        "price_try": int(outbound["price_try"]) + int(return_leg["price_try"]),
        "outbound": outbound,
        "return_leg": return_leg,
        "baggage": [],
        "url": url,
    }


def _describe_google_page(html_text: str) -> str:
    """Short diagnostic of what Google returned (consent wall, captcha, empty...)."""
    if not html_text:
        return "page=empty"
    lower = html_text.lower()
    title = ""
    if "<title>" in lower:
        start = lower.index("<title>") + 7
        title = html_text[start : lower.find("</title>", start)][:60]
    markers = [m for m in ("consent.google", "unusual traffic", "captcha", "ds:1") if m in lower]
    return f"page_len={len(html_text)} title={title!r} markers={markers}"


def _query_fast_flights_leg(
    from_airport: str,
    to_airport: str,
    date_str: str,
    min_dep_hour: int,
    max_layover: int,
    max_total_duration: int,
) -> dict | None:
    from fast_flights import FlightQuery, Passengers, create_query, fetch_flights_html
    from fast_flights.parser import parse

    query = create_query(
        flights=[FlightQuery(date=date_str, from_airport=from_airport, to_airport=to_airport)],
        trip="one-way",
        passengers=Passengers(adults=1),
        language="en",
        currency="TRY",
    )
    res = None
    last_exc: Exception | None = None
    for attempt in range(2):
        html_text = ""
        try:
            html_text = fetch_flights_html(query)
            res = parse(html_text)
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = RuntimeError(f"{type(exc).__name__}: {exc} | {_describe_google_page(html_text)}")
            if attempt == 0:
                time.sleep(2.0)
    if res is None:
        assert last_exc is not None
        raise last_exc
    valid = []
    for flight_obj in res:
        parsed = parse_fast_flight(
            flight_obj,
            max_layover_minutes=max_layover,
            max_total_duration_minutes=max_total_duration,
            min_dep_hour=min_dep_hour,
            min_layover_minutes=45,
        )
        if parsed is not None:
            valid.append(parsed)
    if not valid:
        return None
    valid.sort(key=lambda x: x["price_try"])
    return valid[0]


def parse_searchapi_flight(
    flight_obj,
    max_layover_minutes: int,
    max_total_duration_minutes: int,
    min_dep_hour: int = 0,
    min_layover_minutes: int = 45,
) -> dict | None:
    """Validate and summarize a fast-flights SearchApi Flight object."""
    price = getattr(flight_obj, "price", None)
    if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
        return None

    segments = getattr(flight_obj, "segments", None) or []
    if not segments:
        return None

    try:
        dep_time = segments[0].departure.time
        dep_hour = int(dep_time.split(":")[0])
        if min_dep_hour > 0 and dep_hour < min_dep_hour:
            return None

        total_duration_min = int(getattr(flight_obj, "duration_min", 0) or 0)
        if total_duration_min <= 0 or total_duration_min > max_total_duration_minutes:
            return None

        layovers = getattr(flight_obj, "layovers", None) or []
        layover_mins = [int(getattr(lv, "duration_min", 0) or 0) for lv in layovers]
        if any(m < min_layover_minutes or m > max_layover_minutes for m in layover_mins):
            return None

        first_dep = segments[0].departure
        last_arr = segments[-1].arrival
        route = f"{first_dep.code}→{last_arr.code}"
        dep_str = f"{first_dep.date} {first_dep.time}"
        arr_str = f"{last_arr.date} {last_arr.time}"
    except (AttributeError, IndexError, TypeError, ValueError):
        return None

    return {
        "price_try": int(price),
        "route": route,
        "dep": dep_str,
        "arr": arr_str,
        "airlines": getattr(flight_obj, "airlines", "") or "?",
        "stops": len(layovers),
        "max_layover_min": max(layover_mins, default=0),
        "total_duration_min": total_duration_min,
    }


def _query_searchapi_leg(
    from_airport: str,
    to_airport: str,
    date_str: str,
    min_dep_hour: int,
    max_layover: int,
    max_total_duration: int,
    api_key: str,
) -> dict | None:
    from fast_flights import FlightQuery, Passengers, create_query, get_flights
    from fast_flights.integrations.searchapi import SearchApi

    query = create_query(
        flights=[FlightQuery(date=date_str, from_airport=from_airport, to_airport=to_airport)],
        trip="one-way",
        passengers=Passengers(adults=1),
        language="en",
        currency="TRY",
    )
    res = get_flights(query, integration=SearchApi(api_key=api_key))
    valid = []
    for flight_obj in res.flights:
        parsed = parse_searchapi_flight(
            flight_obj,
            max_layover_minutes=max_layover,
            max_total_duration_minutes=max_total_duration,
            min_dep_hour=min_dep_hour,
            min_layover_minutes=45,
        )
        if parsed is not None:
            valid.append(parsed)
    if not valid:
        return None
    valid.sort(key=lambda x: x["price_try"])
    return valid[0]


def fetch_fast_flights_results(
    specs: list[SearchSpec],
    max_layover: int,
    max_total_duration: int,
    errors: list[str],
    leg_fetcher=None,
    leg_delay_seconds: float = 1.0,
) -> list[dict]:
    """Fetch unique one-way legs via fast-flights and pair them into open-jaw results."""
    fetcher = leg_fetcher or _query_fast_flights_leg
    outbound_cache: dict[tuple[str, str, str, int], dict | None] = {}
    return_cache: dict[tuple[str, str, str], dict | None] = {}

    for spec in specs:
        out_key = (spec.out_from, spec.out_to, spec.out_date, spec.min_dep_hour)
        if out_key not in outbound_cache:
            if (outbound_cache or return_cache) and leg_delay_seconds > 0:
                time.sleep(leg_delay_seconds)
            try:
                outbound_cache[out_key] = fetcher(
                    spec.out_from, spec.out_to, spec.out_date, spec.min_dep_hour, max_layover, max_total_duration
                )
            except Exception as exc:  # noqa: BLE001 - network/parser errors shouldn't abort remaining legs
                errors.append(f"fast:{spec.out_from}->{spec.out_to}@{spec.out_date}: {exc}")
                outbound_cache[out_key] = None

        ret_key = (spec.ret_from, spec.ret_to, spec.ret_date)
        if ret_key not in return_cache:
            if (outbound_cache or return_cache) and leg_delay_seconds > 0:
                time.sleep(leg_delay_seconds)
            try:
                return_cache[ret_key] = fetcher(
                    spec.ret_from, spec.ret_to, spec.ret_date, 0, max_layover, max_total_duration
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"fast:{spec.ret_from}->{spec.ret_to}@{spec.ret_date}: {exc}")
                return_cache[ret_key] = None

    results: list[dict] = []
    for spec in specs:
        out_leg = outbound_cache.get((spec.out_from, spec.out_to, spec.out_date, spec.min_dep_hour))
        ret_leg = return_cache.get((spec.ret_from, spec.ret_to, spec.ret_date))
        if out_leg and ret_leg:
            results.append(combine_fast_pair(spec, out_leg, ret_leg))
    return results


def _fmt_layover(minutes: int) -> str:
    if minutes <= 0:
        return "Aktarmasız"
    h, m = divmod(minutes, 60)
    return f"{h}s {m}dk"


def _fmt_duration(minutes: int) -> str:
    if minutes <= 0:
        return "?"
    h, m = divmod(minutes, 60)
    return f"{h}s {m}dk"


def format_result_block(item: dict) -> str:
    """Format a single flight deal for Telegram HTML mode."""
    price_str = f"{item['price_try']:,} TL".replace(",", ".")
    out = item["outbound"]
    out_total = f" | Toplam: {_fmt_duration(out.get('total_duration_min', 0))}" if out.get("total_duration_min") else ""
    price_note = "2x tek yön, bagaj hariç olabilir" if item.get("source") in ("fast", "searchapi") else "Kabin bagajı dahil"
    lines = [
        f"• <b>{html.escape(item['label'])}</b> ({html.escape(item['out_date'])} → {html.escape(item['ret_date'])})",
        f"  Fiyat: <b>{price_str}</b> ({price_note})",
        (
            f"  Gidiş: <code>{html.escape(out['route'])}</code> | "
            f"{html.escape(out['dep'])} → {html.escape(out['arr'])} | "
            f"{html.escape(out['airlines'])}{out_total} | Aktarma: {_fmt_layover(out['max_layover_min'])}"
        ),
    ]
    if item.get("return_leg"):
        ret = item["return_leg"]
        ret_total = f" | Toplam: {_fmt_duration(ret.get('total_duration_min', 0))}" if ret.get("total_duration_min") else ""
        lines.append(
            f"  Dönüş: <code>{html.escape(ret['route'])}</code> | "
            f"{html.escape(ret['dep'])} → {html.escape(ret['arr'])} | "
            f"{html.escape(ret['airlines'])}{ret_total} | Aktarma: {_fmt_layover(ret['max_layover_min'])}"
        )
    if item.get("baggage"):
        bag_txt = " ; ".join(html.escape(b) for b in item["baggage"][:2])
        lines.append(f"  Bagaj/Satıcı: {bag_txt}")
    if item.get("url"):
        lines.append(f'  <a href="{html.escape(item["url"], quote=True)}">Google Flights\'ta Aç</a>')
    return "\n".join(lines)


def send_telegram(bot_token: str, chat_id: str, text: str) -> None:
    """Send an HTML message to Telegram (chunks if over 3900 chars)."""
    url = TELEGRAM_API_URL.format(token=bot_token)
    for i in range(0, len(text), 3900):
        http_post_json(
            url,
            {
                "chat_id": chat_id,
                "text": text[i : i + 3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )


def load_history(path: Path) -> dict:
    default = {
        "last_alerted_price": {},
        "monthly_api_calls": {},
        "last_summary_date": "",
        "last_summary_dates": {},
        "runs": [],
    }
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for k, v in default.items():
            data.setdefault(k, v)
        if data["last_summary_date"] and "serpapi" not in data["last_summary_dates"]:
            data["last_summary_dates"]["serpapi"] = data["last_summary_date"]
        return data
    except json.JSONDecodeError:
        return default


def _run_serpapi_source(
    specs: list[SearchSpec],
    api_key: str,
    max_layover: int,
    max_total_duration: int,
    max_price: int,
    initial_drilldown_budget: int,
    monthly_api_limit: int,
    history: dict,
    month_key: str,
    errors: list[str],
) -> tuple[list[dict], int, str | None]:
    """Run SerpApi multi-city checks respecting monthly quota. Returns (results, calls_used, quota_msg)."""
    used_this_month = int(history["monthly_api_calls"].get(month_key, 0))
    remaining_quota = monthly_api_limit - used_this_month

    if remaining_quota < len(specs):
        msg = f"⚠️ Aylık SerpApi güvenlik limiti doldu ({used_this_month}/{monthly_api_limit} arama). Bu çalıştırma atlandı."
        print(msg)
        return [], 0, msg

    drilldown_budget = [min(initial_drilldown_budget, max(0, remaining_quota - len(specs)))]
    budget_start = drilldown_budget[0]
    base_calls = 0
    results: list[dict] = []

    for spec in specs:
        try:
            base_calls += 1
            data = http_get_json(
                SERPAPI_URL,
                build_serpapi_params(spec, api_key, max_layover, max_total_duration),
            )
            if "error" in data:
                errors.append(f"{spec.key}: {data['error']}")
                continue
            item = pick_best_candidate(
                spec,
                data,
                api_key,
                max_layover,
                max_price,
                drilldown_budget,
                max_total_duration_minutes=max_total_duration,
            )
            if item:
                item.setdefault("source", "serpapi")
                results.append(item)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            errors.append(f"{spec.key}: {exc}")

    calls_used_now = _count_calls(drilldown_budget, budget_start, base_calls)
    history["monthly_api_calls"][month_key] = used_this_month + calls_used_now
    return results, calls_used_now, None


def _collect_messages_for_source(
    source_name: str,
    results: list[dict],
    history: dict,
    max_price: int,
    send_daily_summary: bool,
    force_summary: bool,
    now_dt: datetime,
    quota_label: str = "",
    has_errors: bool = False,
) -> tuple[list[str], dict[str, int], bool]:
    """Build Telegram messages and return (messages, pending_alert_updates, mark_summary_sent)."""
    results.sort(key=lambda r: r["price_try"])
    last_alerted = history["last_alerted_price"]
    today_str = now_dt.strftime("%Y-%m-%d")

    for r in results:
        if r["price_try"] > max_price:
            last_alerted.pop(r["key"], None)

    deals = [r for r in results if r["price_try"] <= max_price]
    new_or_cheaper_deals = [
        d for d in deals
        if d["price_try"] < last_alerted.get(d["key"], float("inf"))
    ]

    summary_dates = history.setdefault("last_summary_dates", {})
    already_summarized_today = summary_dates.get(source_name) == today_str
    should_send_summary = send_daily_summary and (force_summary or not already_summarized_today)
    source_tag = {
        "fast": "fast-flights (2x Tek Yön)",
        "searchapi": "SearchApi.io (2x Tek Yön)",
        "serpapi": "SerpApi (Tek Bilet)",
    }.get(source_name, source_name)

    messages: list[str] = []
    pending_alerts: dict[str, int] = {}
    mark_summary_sent = False

    if new_or_cheaper_deals:
        for d in new_or_cheaper_deals:
            pending_alerts[d["key"]] = d["price_try"]
        header = f"🔥 <b>TAYLAND UÇAK FİYAT ALARMI [{source_tag}] (≤ {max_price:,} TL)</b>\n".replace(",", ".")
        messages.append(header + "\n\n".join(format_result_block(d) for d in new_or_cheaper_deals))
    elif should_send_summary and results:
        top3 = results[:3]
        quota_part = f" | {quota_label}" if quota_label else ""
        header = (
            f"✈️ <b>Tayland Fiyat Özeti [{source_tag}]</b> ({now_dt.strftime('%d.%m.%Y %H:%M')})\n"
            f"Hedef: ≤ {max_price:,} TL{quota_part} | En ucuz 3:\n\n"
        ).replace(",", ".")
        messages.append(header + "\n\n".join(format_result_block(r) for r in top3))
        mark_summary_sent = True
    elif should_send_summary and not results:
        if has_errors:
            messages.append(f"⚠️ [{source_tag}] Tüm sorgular hata verdi; geçici bir erişim sorunu olabilir.")
        else:
            messages.append(f"⚠️ [{source_tag}] Tayland uçuş taramasında kriterlere uygun uçuş bulunamadı.")
            mark_summary_sent = True
    return messages, pending_alerts, mark_summary_sent


def run_tracker(dry_run: bool = False, force_summary: bool = False, source: str = "serpapi") -> int:
    env = load_env(BASE_DIR / ".env")
    api_key = env.get("SERPAPI_API_KEY", "")
    searchapi_key = env.get("SEARCHAPI_API_KEY", "") or env.get("SEARCHAPI_KEY", "")
    bot_token = env.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = env.get("TELEGRAM_CHAT_ID", "")
    max_price = int(env.get("MAX_PRICE_TRY", "40000"))
    max_layover = int(env.get("MAX_LAYOVER_MINUTES", "900"))
    max_total_duration = int(env.get("MAX_TOTAL_DURATION_MINUTES", "1019"))
    send_daily_summary = force_summary or env.get("SEND_DAILY_SUMMARY", "true").lower() == "true"
    initial_drilldown_budget = int(env.get("MAX_DRILLDOWNS_PER_RUN", "2"))
    monthly_api_limit = int(env.get("MONTHLY_API_LIMIT", "245"))

    use_serpapi = source in ("serpapi", "both")
    use_fast = source in ("fast", "both")
    use_searchapi = source == "searchapi"

    if not dry_run and use_serpapi and (not api_key or "your_" in api_key):
        print("HATA: .env icinde SERPAPI_API_KEY tanimli degil.", file=sys.stderr)
        return 1

    if not dry_run and use_searchapi and (not searchapi_key or "your_" in searchapi_key):
        print("HATA: .env / Secrets icinde SEARCHAPI_API_KEY tanimli degil.", file=sys.stderr)
        return 1

    specs = build_search_specs()
    if dry_run:
        print(f"[DRY-RUN | source={source}] {len(specs)} kombinasyon hazir:")
        for s in specs:
            print(f"  - {s.label} | {s.out_date} ({s.out_times}) -> {s.ret_date}")
        return 0

    now_dt = now_trt()
    month_key = now_dt.strftime("%Y-%m")
    today_str = now_dt.strftime("%Y-%m-%d")
    history_path = BASE_DIR / "history.json"
    history = load_history(history_path)
    errors: list[str] = []
    pending_dispatches: list[tuple[str, str, dict[str, int], bool]] = []
    all_results: list[dict] = []
    calls_used_now = 0

    if use_serpapi:
        serp_errors_start = len(errors)
        serp_results, calls_used_now, quota_msg = _run_serpapi_source(
            specs=specs,
            api_key=api_key,
            max_layover=max_layover,
            max_total_duration=max_total_duration,
            max_price=max_price,
            initial_drilldown_budget=initial_drilldown_budget,
            monthly_api_limit=monthly_api_limit,
            history=history,
            month_key=month_key,
            errors=errors,
        )
        if quota_msg is not None:
            if bot_token and chat_id and "your_" not in bot_token and history.get("last_quota_warn_month") != month_key:
                try:
                    send_telegram(bot_token, chat_id, quota_msg)
                    history["last_quota_warn_month"] = month_key
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"telegram_quota_warn: {exc}")
            if not use_fast:
                history_path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
                if errors:
                    print("Uyarilar:", "; ".join(errors), file=sys.stderr)
                return 0
        else:
            all_results.extend(serp_results)
            quota_label = f"Ay kotası: {history['monthly_api_calls'][month_key]}/{monthly_api_limit}"
            msgs, alerts, mark_sum = _collect_messages_for_source(
                "serpapi",
                serp_results,
                history,
                max_price,
                send_daily_summary,
                force_summary,
                now_dt,
                quota_label,
                has_errors=len(errors) > serp_errors_start,
            )
            for m in msgs:
                pending_dispatches.append(("serpapi", m, alerts, mark_sum))

    if use_fast:
        fast_errors_start = len(errors)
        fast_results = fetch_fast_flights_results(specs, max_layover, max_total_duration, errors)
        all_results.extend(fast_results)
        msgs, alerts, mark_sum = _collect_messages_for_source(
            "fast",
            fast_results,
            history,
            max_price,
            send_daily_summary,
            force_summary,
            now_dt,
            has_errors=len(errors) > fast_errors_start,
        )
        for m in msgs:
            pending_dispatches.append(("fast", m, alerts, mark_sum))

    if use_searchapi:
        sapi_errors_start = len(errors)
        sapi_results = fetch_fast_flights_results(
            specs,
            max_layover,
            max_total_duration,
            errors,
            leg_fetcher=lambda f, t, d, mh, ml, md: _query_searchapi_leg(
                f, t, d, mh, ml, md, searchapi_key
            ),
            leg_delay_seconds=0.0,
        )
        for item in sapi_results:
            item["source"] = "searchapi"
            item["key"] = item["key"].replace("fast:", "searchapi:", 1)
        all_results.extend(sapi_results)
        msgs, alerts, mark_sum = _collect_messages_for_source(
            "searchapi",
            sapi_results,
            history,
            max_price,
            send_daily_summary,
            force_summary,
            now_dt,
            has_errors=len(errors) > sapi_errors_start,
        )
        for m in msgs:
            pending_dispatches.append(("searchapi", m, alerts, mark_sum))

    for src_name, msg, alerts, mark_sum in pending_dispatches:
        delivered = False
        if bot_token and chat_id and "your_" not in bot_token:
            try:
                send_telegram(bot_token, chat_id, msg)
                delivered = True
            except Exception as exc:  # noqa: BLE001
                errors.append(f"telegram_send: {exc}")
        else:
            print(msg)
            delivered = True

        if delivered:
            history["last_alerted_price"].update(alerts)
            if mark_sum:
                history.setdefault("last_summary_dates", {})[src_name] = today_str
                if src_name == "serpapi":
                    history["last_summary_date"] = today_str

    all_results.sort(key=lambda r: r["price_try"])
    history["runs"].append(
        {
            "timestamp": now_dt.isoformat(timespec="seconds"),
            "source": source,
            "checked": len(specs),
            "api_calls": calls_used_now,
            "found": len(all_results),
            "cheapest_try": all_results[0]["price_try"] if all_results else None,
            "errors": errors,
        }
    )
    history["runs"] = history["runs"][-60:]
    history_path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    if errors:
        print("Uyarilar:", "; ".join(errors), file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Tayland 2027 ucus fiyat takip sistemi")
    parser.add_argument("--dry-run", action="store_true", help="API cagrisi yapmadan kombinasyonlari listele")
    parser.add_argument("--summary", action="store_true", help="Esik altinda olmasa bile Telegram ozeti gonder")
    parser.add_argument(
        "--source",
        choices=("serpapi", "fast", "searchapi", "both"),
        default="serpapi",
        help="Veri kaynagi: serpapi (tek bilet), fast (kotasiz one-way), searchapi (SearchApi.io one-way), both (hibrit)",
    )
    args = parser.parse_args()
    return run_tracker(dry_run=args.dry_run, force_summary=args.summary, source=args.source)


if __name__ == "__main__":
    raise SystemExit(main())

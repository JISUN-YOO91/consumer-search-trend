"""소비자 검색 트렌드 데이터 수집 엔진 (Google Trends KR RSS + NAVER API HUB 데이터랩·블로그·뉴스)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import logging
import re
from typing import Any
import xml.etree.ElementTree as ET

import requests

KST = timezone(timedelta(hours=9))
HTML_TAG_RE = re.compile(r"<[^>]+>")

GOOGLE_TRENDS_KR_RSS = "https://trends.google.com/trending/rss?geo=KR"
NAVER_API_HUB_BASE = "https://naverapihub.apigw.ntruss.com"
NAVER_SEARCH_TREND_URL = f"{NAVER_API_HUB_BASE}/search-trend/v1/search"
NAVER_SHOPPING_CATEGORIES_URL = f"{NAVER_API_HUB_BASE}/shopping/v1/categories"
NAVER_SHOPPING_KEYWORDS_URL = f"{NAVER_API_HUB_BASE}/shopping/v1/category/keywords"
NAVER_NEWS_SEARCH_URL = f"{NAVER_API_HUB_BASE}/search/v1/news"
NAVER_BLOG_SEARCH_URL = f"{NAVER_API_HUB_BASE}/search/v1/blog"

# 검색어 트렌드 API 연령 코드("1"~"11") <-> 쇼핑인사이트 연령 코드("10"~"60") 매핑
AGE_LABELS: dict[str, str] = {
    "10대": "10",
    "20대": "20",
    "30대": "30",
    "40대": "40",
    "50대": "50",
    "60대+": "60",
}
SHOPPING_AGE_TO_SEARCH_AGES: dict[str, list[str]] = {
    "10": ["2"],
    "20": ["3", "4"],
    "30": ["5", "6"],
    "40": ["7", "8"],
    "50": ["9", "10"],
    "60": ["11"],
}

logger = logging.getLogger("trend_clients")


class TrendAPIError(RuntimeError):
    """트렌드 API 요청 중 발생한 오류."""


def clean_html(text: str) -> str:
    if not text:
        return ""
    stripped = HTML_TAG_RE.sub("", text)
    unescaped = html.unescape(stripped)
    return re.sub(r"\s+", " ", unescaped).strip()


def parse_traffic_number(raw: str) -> int:
    """'2,000+' 또는 '500+' 문자열을 정수로 변환한다."""
    digits = re.sub(r"[^0-9]", "", raw or "")
    return int(digits) if digits else 0


def format_rss_pubdate(raw_date: str) -> str:
    if not raw_date:
        return ""
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return raw_date.strip()


def classify_momentum(change_pct: float) -> str:
    if change_pct >= 15.0:
        return "🔥 급상승"
    if change_pct >= 5.0:
        return "📈 상승"
    if change_pct <= -15.0:
        return "❄️ 급락"
    if change_pct <= -5.0:
        return "📉 하락"
    return "➡️ 보합"


@dataclass
class RelatedNewsItem:
    title: str
    url: str
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GoogleTrendItem:
    rank: int
    keyword: str
    approx_traffic: str
    traffic_num: int
    pub_date: str
    picture: str = ""
    news_items: list[RelatedNewsItem] = field(default_factory=list)
    naver_news_total: int = 0
    naver_blog_total: int = 0
    naver_top_headline: str = ""
    naver_top_url: str = ""

    @property
    def primary_headline(self) -> str:
        if self.news_items and self.news_items[0].title:
            return self.news_items[0].title
        return self.naver_top_headline

    @property
    def primary_url(self) -> str:
        if self.news_items and self.news_items[0].url:
            return self.news_items[0].url
        return self.naver_top_url or f"https://trends.google.com/trending?geo=KR"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["news_items"] = [item.to_dict() for item in self.news_items]
        return data


@dataclass
class TrendSeriesItem:
    """네이버 데이터랩 / 쇼핑인사이트 시계열 1개 그룹 요약."""

    name: str
    keywords: list[str]
    source: str  # "naver_shopping_insight" | "naver_search_trend" | "naver_search_trend_fallback"
    latest_date: str
    latest_ratio: float
    recent_avg: float
    prev_avg: float
    change_pct: float
    peak_date: str
    peak_ratio: float
    momentum: str
    points: list[dict[str, Any]] = field(default_factory=list)
    blog_total: int = 0
    news_total: int = 0
    top_buzz_title: str = ""
    top_buzz_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TrendReport:
    """하루치 소비자 검색 트렌드 종합 리포트."""

    collected_at: str
    report_date: str
    start_date: str
    end_date: str
    lookback_days: int
    device: str = ""
    gender: str = ""
    ages: list[str] = field(default_factory=list)
    google_trends: list[GoogleTrendItem] = field(default_factory=list)
    shopping_categories: list[TrendSeriesItem] = field(default_factory=list)
    shopping_source_note: str = ""
    watchlist_trends: list[TrendSeriesItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "collected_at": self.collected_at,
            "report_date": self.report_date,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "lookback_days": self.lookback_days,
            "device": self.device,
            "gender": self.gender,
            "ages": self.ages,
            "google_trends": [g.to_dict() for g in self.google_trends],
            "shopping_categories": [s.to_dict() for s in self.shopping_categories],
            "shopping_source_note": self.shopping_source_note,
            "watchlist_trends": [w.to_dict() for w in self.watchlist_trends],
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> TrendReport:
        google_items: list[GoogleTrendItem] = []
        for g in payload.get("google_trends", []):
            news = [RelatedNewsItem(**n) for n in g.get("news_items", []) if isinstance(n, dict)]
            g_copy = {k: v for k, v in g.items() if k != "news_items"}
            google_items.append(GoogleTrendItem(**g_copy, news_items=news))

        shop_items = [
            TrendSeriesItem(**s)
            for s in payload.get("shopping_categories", [])
            if isinstance(s, dict)
        ]
        watch_items = [
            TrendSeriesItem(**w)
            for w in payload.get("watchlist_trends", [])
            if isinstance(w, dict)
        ]
        return cls(
            collected_at=str(payload.get("collected_at", "")),
            report_date=str(payload.get("report_date", "")),
            start_date=str(payload.get("start_date", "")),
            end_date=str(payload.get("end_date", "")),
            lookback_days=int(payload.get("lookback_days", 14)),
            device=str(payload.get("device", "")),
            gender=str(payload.get("gender", "")),
            ages=list(payload.get("ages", [])),
            google_trends=google_items,
            shopping_categories=shop_items,
            shopping_source_note=str(payload.get("shopping_source_note", "")),
            watchlist_trends=watch_items,
            warnings=list(payload.get("warnings", [])),
        )


def compute_series_stats(
    name: str,
    keywords: list[str],
    raw_points: list[dict[str, Any]],
    source: str,
) -> TrendSeriesItem:
    """네이버 데이터랩 시계열(period, ratio)에서 최근 추세 및 증감률을 계산한다."""
    points = [
        {"period": str(p.get("period", "")), "ratio": round(float(p.get("ratio", 0.0)), 2)}
        for p in raw_points
        if p.get("period") is not None
    ]
    points.sort(key=lambda p: p["period"])

    if not points:
        return TrendSeriesItem(
            name=name,
            keywords=keywords,
            source=source,
            latest_date="",
            latest_ratio=0.0,
            recent_avg=0.0,
            prev_avg=0.0,
            change_pct=0.0,
            peak_date="",
            peak_ratio=0.0,
            momentum="➡️ 보합",
            points=[],
        )

    ratios = [p["ratio"] for p in points]
    latest = points[-1]
    peak = max(points, key=lambda p: p["ratio"])

    recent_window = min(3, max(1, len(ratios) // 3))
    recent_slice = ratios[-recent_window:]
    prev_slice = ratios[:-recent_window] if len(ratios) > recent_window else ratios

    recent_avg = sum(recent_slice) / len(recent_slice)
    prev_avg = sum(prev_slice) / len(prev_slice)

    if prev_avg > 0.01:
        change_pct = ((recent_avg - prev_avg) / prev_avg) * 100.0
    elif recent_avg > 0.01:
        change_pct = 100.0
    else:
        change_pct = 0.0

    return TrendSeriesItem(
        name=name,
        keywords=keywords,
        source=source,
        latest_date=latest["period"],
        latest_ratio=round(latest["ratio"], 2),
        recent_avg=round(recent_avg, 2),
        prev_avg=round(prev_avg, 2),
        change_pct=round(change_pct, 1),
        peak_date=peak["period"],
        peak_ratio=round(peak["ratio"], 2),
        momentum=classify_momentum(change_pct),
        points=points,
    )


class GoogleTrendsClient:
    """Google Trends 대한민국 실시간 급상승 검색어 RSS 클라이언트."""

    def __init__(self, timeout: int = 12, session: requests.Session | None = None) -> None:
        self.timeout = timeout
        self.session = session or requests.Session()

    def fetch_daily_trends(self, limit: int = 10, geo: str = "KR") -> list[GoogleTrendItem]:
        url = f"https://trends.google.com/trending/rss?geo={geo}"
        try:
            response = self.session.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise TrendAPIError(f"Google Trends RSS 요청 실패: {exc}") from exc

        if response.status_code != 200:
            raise TrendAPIError(f"Google Trends RSS 오류 (HTTP {response.status_code})")

        try:
            root = ET.fromstring(response.text)
        except ET.ParseError as exc:
            raise TrendAPIError(f"Google Trends RSS XML 파싱 실패: {exc}") from exc

        ns = {"ht": "https://trends.google.com/trending/rss"}
        items: list[GoogleTrendItem] = []

        for idx, elem in enumerate(root.findall(".//item")[:limit], start=1):
            keyword = clean_html(elem.findtext("title") or "")
            if not keyword:
                continue
            traffic_str = (elem.findtext("ht:approx_traffic", default="", namespaces=ns) or "").strip()
            pub_date = format_rss_pubdate(elem.findtext("pubDate") or "")
            picture = (elem.findtext("ht:picture", default="", namespaces=ns) or "").strip()

            related: list[RelatedNewsItem] = []
            for news_el in elem.findall("ht:news_item", namespaces=ns):
                n_title = clean_html(news_el.findtext("ht:news_item_title", default="", namespaces=ns) or "")
                n_url = (news_el.findtext("ht:news_item_url", default="", namespaces=ns) or "").strip()
                n_src = clean_html(news_el.findtext("ht:news_item_source", default="", namespaces=ns) or "")
                if n_title:
                    related.append(RelatedNewsItem(title=n_title, url=n_url, source=n_src))

            items.append(
                GoogleTrendItem(
                    rank=idx,
                    keyword=keyword,
                    approx_traffic=traffic_str or "-",
                    traffic_num=parse_traffic_number(traffic_str),
                    pub_date=pub_date,
                    picture=picture,
                    news_items=related,
                )
            )

        return items


class NaverTrendClient:
    """NAVER API HUB 통합 검색어 트렌드 · 쇼핑인사이트 · 블로그/뉴스 반응 클라이언트."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        timeout: int = 12,
        session: requests.Session | None = None,
    ) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.timeout = timeout
        self.session = session or requests.Session()

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _headers(self, json_body: bool = False) -> dict[str, str]:
        headers = {
            "X-NCP-APIGW-API-KEY-ID": self.client_id,
            "X-NCP-APIGW-API-KEY": self.client_secret,
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _convert_ages_for_search_trend(self, ages: list[str] | None) -> list[str]:
        if not ages:
            return []
        result: list[str] = []
        for code in ages:
            c = str(code).strip()
            if c in SHOPPING_AGE_TO_SEARCH_AGES:
                for mapped in SHOPPING_AGE_TO_SEARCH_AGES[c]:
                    if mapped not in result:
                        result.append(mapped)
            elif c.isdigit() and 1 <= int(c) <= 11:
                if c not in result:
                    result.append(c)
        return result

    def fetch_search_trends(
        self,
        keyword_groups: list[dict[str, Any]],
        start_date: str,
        end_date: str,
        time_unit: str = "date",
        device: str = "",
        gender: str = "",
        ages: list[str] | None = None,
        source_label: str = "naver_search_trend",
    ) -> list[TrendSeriesItem]:
        """통합 검색어 트렌드 API 호출 (5개 초과 그룹은 기준 그룹을 공유해 자동 배치 정규화)."""
        if not self.is_configured:
            raise TrendAPIError("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET이 설정되지 않았습니다.")

        valid_groups = [
            {
                "groupName": str(g.get("group_name") or g.get("name") or "").strip(),
                "keywords": [str(k).strip() for k in g.get("keywords", []) if str(k).strip()][:20],
            }
            for g in keyword_groups
            if str(g.get("group_name") or g.get("name") or "").strip() and g.get("keywords")
        ]
        if not valid_groups:
            return []

        search_ages = self._convert_ages_for_search_trend(ages)
        all_items: list[TrendSeriesItem] = []

        # 최대 5개씩 호출 (5개 초과 시 첫 번째 그룹을 기준 앵커로 포함해 스케일 유지)
        batches: list[list[dict[str, Any]]] = []
        if len(valid_groups) <= 5:
            batches.append(valid_groups)
        else:
            anchor = valid_groups[0]
            batches.append(valid_groups[:5])
            rest = valid_groups[5:]
            for i in range(0, len(rest), 4):
                batches.append([anchor, *rest[i : i + 4]])

        seen_names: set[str] = set()
        anchor_scale_ref: float | None = None

        for batch_idx, batch in enumerate(batches):
            body: dict[str, Any] = {
                "startDate": start_date,
                "endDate": end_date,
                "timeUnit": time_unit,
                "keywordGroups": batch,
            }
            if device in {"pc", "mo"}:
                body["device"] = device
            if gender in {"m", "f"}:
                body["gender"] = gender
            if search_ages:
                body["ages"] = search_ages

            try:
                response = self.session.post(
                    NAVER_SEARCH_TREND_URL,
                    headers=self._headers(json_body=True),
                    json=body,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise TrendAPIError(f"네이버 검색어 트렌드 요청 오류: {exc}") from exc

            if response.status_code != 200:
                raise TrendAPIError(
                    f"네이버 검색어 트렌드 API 실패 (HTTP {response.status_code}): {response.text.strip()[:220]}"
                )

            results = response.json().get("results", [])
            scale_factor = 1.0
            if batch_idx == 0 and results:
                first_ratios = [float(p.get("ratio", 0.0)) for p in results[0].get("data", [])]
                anchor_scale_ref = (sum(first_ratios) / len(first_ratios)) if first_ratios else None
            elif batch_idx > 0 and results and anchor_scale_ref and anchor_scale_ref > 0:
                cur_ratios = [float(p.get("ratio", 0.0)) for p in results[0].get("data", [])]
                cur_avg = (sum(cur_ratios) / len(cur_ratios)) if cur_ratios else 0.0
                if cur_avg > 0:
                    scale_factor = anchor_scale_ref / cur_avg

            for entry in results:
                title = str(entry.get("title", "")).strip()
                if not title or title in seen_names:
                    continue
                seen_names.add(title)
                raw_data = entry.get("data", [])
                if scale_factor != 1.0:
                    raw_data = [
                        {"period": p.get("period"), "ratio": float(p.get("ratio", 0.0)) * scale_factor}
                        for p in raw_data
                    ]
                keywords = [str(k) for k in entry.get("keywords", [])]
                all_items.append(
                    compute_series_stats(
                        name=title,
                        keywords=keywords,
                        raw_points=raw_data,
                        source=source_label,
                    )
                )

        return all_items

    def fetch_shopping_category_trends(
        self,
        categories: list[dict[str, Any]],
        start_date: str,
        end_date: str,
        time_unit: str = "date",
        device: str = "",
        gender: str = "",
        ages: list[str] | None = None,
    ) -> tuple[list[TrendSeriesItem], str]:
        """네이버 쇼핑인사이트 분야별 트렌드 조회.

        쇼핑인사이트 API가 NCP 콘솔에서 미활성화(401)인 경우, 통합 검색어 트렌드로 자동 대체하여
        동일한 소비 분야 트렌드를 공백 없이 제공한다.
        """
        enabled_cats = [c for c in categories if c.get("enabled", True)]
        if not enabled_cats:
            return [], "선택된 소비 분야가 없습니다."

        if not self.is_configured:
            raise TrendAPIError("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET이 설정되지 않았습니다.")

        # 1) 쇼핑인사이트 공식 API 시도 (1회 최대 3개 카테고리 제한)
        shopping_ages = [str(a) for a in (ages or []) if str(a) in {"10", "20", "30", "40", "50", "60"}]
        items: list[TrendSeriesItem] = []
        fallback_needed = False
        fallback_reason = ""

        # 최대 3개씩 묶되 첫 카테고리를 앵커로 공유
        batches: list[list[dict[str, Any]]] = []
        if len(enabled_cats) <= 3:
            batches.append(enabled_cats)
        else:
            anchor = enabled_cats[0]
            batches.append(enabled_cats[:3])
            rest = enabled_cats[3:]
            for i in range(0, len(rest), 2):
                batches.append([anchor, *rest[i : i + 2]])

        seen: set[str] = set()
        anchor_ref: float | None = None

        for batch_idx, batch in enumerate(batches):
            body: dict[str, Any] = {
                "startDate": start_date,
                "endDate": end_date,
                "timeUnit": time_unit,
                "category": [{"name": c["name"], "param": [str(c["cid"])]} for c in batch],
            }
            if device in {"pc", "mo"}:
                body["device"] = device
            if gender in {"m", "f"}:
                body["gender"] = gender
            if shopping_ages:
                body["ages"] = shopping_ages

            try:
                response = self.session.post(
                    NAVER_SHOPPING_CATEGORIES_URL,
                    headers=self._headers(json_body=True),
                    json=body,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                fallback_needed = True
                fallback_reason = f"쇼핑인사이트 네트워크 오류({exc})"
                break

            if response.status_code in {401, 403, 404}:
                fallback_needed = True
                fallback_reason = (
                    "NCP 콘솔에서 '데이터랩(쇼핑인사이트)' API 미활성화 → "
                    "통합 검색어 트렌드 기반 소비 분야 분석으로 자동 전환"
                )
                break

            if response.status_code != 200:
                fallback_needed = True
                fallback_reason = f"쇼핑인사이트 API 오류(HTTP {response.status_code})"
                break

            results = response.json().get("results", [])
            scale = 1.0
            if batch_idx == 0 and results:
                first_r = [float(p.get("ratio", 0.0)) for p in results[0].get("data", [])]
                anchor_ref = (sum(first_r) / len(first_r)) if first_r else None
            elif batch_idx > 0 and results and anchor_ref and anchor_ref > 0:
                cur_r = [float(p.get("ratio", 0.0)) for p in results[0].get("data", [])]
                cur_avg = (sum(cur_r) / len(cur_r)) if cur_r else 0.0
                if cur_avg > 0:
                    scale = anchor_ref / cur_avg

            cat_kw_map = {c["name"]: c.get("keywords", []) for c in enabled_cats}
            for entry in results:
                title = str(entry.get("title", "")).strip()
                if not title or title in seen:
                    continue
                seen.add(title)
                raw_data = entry.get("data", [])
                if scale != 1.0:
                    raw_data = [
                        {"period": p.get("period"), "ratio": float(p.get("ratio", 0.0)) * scale}
                        for p in raw_data
                    ]
                items.append(
                    compute_series_stats(
                        name=title,
                        keywords=list(cat_kw_map.get(title, [])),
                        raw_points=raw_data,
                        source="naver_shopping_insight",
                    )
                )

        if not fallback_needed and items:
            items.sort(key=lambda x: x.change_pct, reverse=True)
            return items, "네이버 쇼핑인사이트 공식 API (실제 쇼핑 클릭 지수)"

        # 2) 자동 대체: 통합 검색어 트렌드 API로 각 소비 분야 핵심 구매 키워드군 측정
        fallback_groups = [
            {"group_name": c["name"], "keywords": c.get("keywords") or [c["name"]]}
            for c in enabled_cats
        ]
        fallback_items = self.fetch_search_trends(
            keyword_groups=fallback_groups,
            start_date=start_date,
            end_date=end_date,
            time_unit=time_unit,
            device=device,
            gender=gender,
            ages=ages,
            source_label="naver_search_trend_fallback",
        )
        fallback_items.sort(key=lambda x: x.change_pct, reverse=True)
        return fallback_items, fallback_reason

    def fetch_buzz(self, keyword: str, kind: str = "blog", display: int = 3) -> dict[str, Any]:
        """네이버 블로그 또는 뉴스 검색 API로 특정 키워드의 소비자 언급량과 최신 제목을 조회한다."""
        if not self.is_configured or not keyword.strip():
            return {"total": 0, "items": []}

        url = NAVER_BLOG_SEARCH_URL if kind == "blog" else NAVER_NEWS_SEARCH_URL
        sort_order = "sim" if kind == "blog" else "date"
        params = {"query": keyword.strip(), "display": display, "sort": sort_order, "format": "json"}
        try:
            response = self.session.get(
                url,
                headers=self._headers(json_body=False),
                params=params,
                timeout=self.timeout,
            )
            if response.status_code != 200:
                return {"total": 0, "items": []}
            data = response.json()
            parsed_items = [
                {
                    "title": clean_html(it.get("title", "")),
                    "description": clean_html(it.get("description", "")),
                    "link": (it.get("link") or it.get("originallink") or "").strip(),
                }
                for it in data.get("items", [])
            ]
            return {"total": int(data.get("total", 0)), "items": parsed_items}
        except (requests.RequestException, ValueError):
            return {"total": 0, "items": []}


def collect_consumer_trend_report(
    *,
    naver_client_id: str,
    naver_client_secret: str,
    config: dict[str, Any],
    lookback_days: int | None = None,
    device: str | None = None,
    gender: str | None = None,
    ages: list[str] | None = None,
) -> TrendReport:
    """Google Trends + 네이버 쇼핑 분야 + 관심 키워드 + 블로그/뉴스 반응을 통합 수집해 리포트를 반환한다."""
    now_kst = datetime.now(KST)
    days = max(3, int(lookback_days or config.get("lookback_days", 14)))
    end_d = now_kst.date()
    start_d = end_d - timedelta(days=days)

    use_device = config.get("device", "") if device is None else device
    use_gender = config.get("gender", "") if gender is None else gender
    use_ages = list(config.get("ages", [])) if ages is None else list(ages)

    warnings: list[str] = []
    google_client = GoogleTrendsClient()
    naver_client = NaverTrendClient(naver_client_id, naver_client_secret)

    # 1. Google Trends 대한민국 실시간 급상승 검색어
    google_limit = int(config.get("google_trends_limit", 10))
    google_items: list[GoogleTrendItem] = []
    try:
        google_items = google_client.fetch_daily_trends(limit=google_limit, geo="KR")
    except TrendAPIError as exc:
        warnings.append(str(exc))

    # 상위 Google Trend 키워드에 네이버 블로그/뉴스 소비자 반응 보강
    enrich_n = int(config.get("enrich_buzz_top_n", 5))
    if naver_client.is_configured and google_items:
        for item in google_items[:enrich_n]:
            blog_res = naver_client.fetch_buzz(item.keyword, kind="blog", display=2)
            news_res = naver_client.fetch_buzz(item.keyword, kind="news", display=2)
            item.naver_blog_total = blog_res["total"]
            item.naver_news_total = news_res["total"]
            if news_res["items"]:
                item.naver_top_headline = news_res["items"][0]["title"]
                item.naver_top_url = news_res["items"][0]["link"]
            elif blog_res["items"]:
                item.naver_top_headline = blog_res["items"][0]["title"]
                item.naver_top_url = blog_res["items"][0]["link"]

    # 2. 네이버 쇼핑인사이트 / 소비 분야별 트렌드
    shopping_items: list[TrendSeriesItem] = []
    shopping_note = ""
    if naver_client.is_configured:
        try:
            shopping_items, shopping_note = naver_client.fetch_shopping_category_trends(
                categories=config.get("shopping_categories", []),
                start_date=start_d.isoformat(),
                end_date=end_d.isoformat(),
                time_unit="date",
                device=use_device,
                gender=use_gender,
                ages=use_ages,
            )
            # 상위 3개 소비 분야의 대표 키워드로 최신 소비자 버즈 조회
            for s_item in shopping_items[:3]:
                probe_kw = s_item.keywords[0] if s_item.keywords else s_item.name
                blog_res = naver_client.fetch_buzz(probe_kw, kind="blog", display=2)
                s_item.blog_total = blog_res["total"]
                if blog_res["items"]:
                    s_item.top_buzz_title = blog_res["items"][0]["title"]
                    s_item.top_buzz_url = blog_res["items"][0]["link"]
        except TrendAPIError as exc:
            warnings.append(str(exc))
    else:
        warnings.append("NAVER API 키가 설정되지 않아 소비 분야 및 관심 키워드 트렌드를 건너뛰었습니다.")

    # 3. 관심 키워드·브랜드 그룹 비교 (네이버 데이터랩 통합 검색어 트렌드)
    watchlist_items: list[TrendSeriesItem] = []
    if naver_client.is_configured:
        try:
            watchlist_items = naver_client.fetch_search_trends(
                keyword_groups=config.get("watchlist_groups", []),
                start_date=start_d.isoformat(),
                end_date=end_d.isoformat(),
                time_unit="date",
                device=use_device,
                gender=use_gender,
                ages=use_ages,
                source_label="naver_search_trend",
            )
            watchlist_items.sort(key=lambda x: x.change_pct, reverse=True)
            for w_item in watchlist_items[:3]:
                probe_kw = w_item.keywords[0] if w_item.keywords else w_item.name
                blog_res = naver_client.fetch_buzz(probe_kw, kind="blog", display=2)
                news_res = naver_client.fetch_buzz(probe_kw, kind="news", display=2)
                w_item.blog_total = blog_res["total"]
                w_item.news_total = news_res["total"]
                if news_res["items"]:
                    w_item.top_buzz_title = news_res["items"][0]["title"]
                    w_item.top_buzz_url = news_res["items"][0]["link"]
                elif blog_res["items"]:
                    w_item.top_buzz_title = blog_res["items"][0]["title"]
                    w_item.top_buzz_url = blog_res["items"][0]["link"]
        except TrendAPIError as exc:
            warnings.append(str(exc))

    return TrendReport(
        collected_at=now_kst.strftime("%Y-%m-%d %H:%M:%S"),
        report_date=end_d.isoformat(),
        start_date=start_d.isoformat(),
        end_date=end_d.isoformat(),
        lookback_days=days,
        device=use_device,
        gender=use_gender,
        ages=use_ages,
        google_trends=google_items,
        shopping_categories=shopping_items,
        shopping_source_note=shopping_note,
        watchlist_trends=watchlist_items,
        warnings=warnings,
    )

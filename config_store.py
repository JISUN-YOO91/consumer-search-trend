"""소비자 검색 Trend 설정(trend_config.json) 로드·저장 및 기본 카테고리/관심 키워드 관리."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "trend_config.json"

DEFAULT_SHOPPING_CATEGORIES: list[dict[str, Any]] = [
    {
        "name": "패션/의류",
        "cid": "50000000",
        "keywords": ["패션 트렌드", "아우터 추천", "코디 추천", "패딩", "니트"],
        "enabled": True,
    },
    {
        "name": "화장품/뷰티",
        "cid": "50000002",
        "keywords": ["올리브영 추천", "스킨케어", "선크림", "화장품 추천", "뷰티 디바이스"],
        "enabled": True,
    },
    {
        "name": "디지털/가전",
        "cid": "50000003",
        "keywords": ["로봇청소기", "가전 추천", "무선 이어폰", "노트북 추천", "공기청정기"],
        "enabled": True,
    },
    {
        "name": "식품/F&B",
        "cid": "50000006",
        "keywords": ["밀키트 추천", "다이어트 식품", "제로음료", "맛집 추천", "디저트"],
        "enabled": True,
    },
    {
        "name": "생활/건강",
        "cid": "50000008",
        "keywords": ["영양제 추천", "유산균", "수면템", "생활꿀템", "다이소 추천템"],
        "enabled": True,
    },
    {
        "name": "스포츠/레저",
        "cid": "50000007",
        "keywords": ["러닝화 추천", "캠핑용품", "홈트레이닝", "등산복", "골프용품"],
        "enabled": True,
    },
    {
        "name": "가구/인테리어",
        "cid": "50000004",
        "keywords": ["인테리어 소품", "침대 매트리스", "조명 추천", "원룸 꾸미기", "정리수납"],
        "enabled": True,
    },
    {
        "name": "출산/육아",
        "cid": "50000005",
        "keywords": ["유모차 추천", "육아템", "아기 간식", "기저귀 추천", "어린이 영양제"],
        "enabled": True,
    },
]

DEFAULT_WATCHLIST_GROUPS: list[dict[str, Any]] = [
    {
        "group_name": "AI·테크 소비",
        "keywords": ["AI 가전", "챗GPT", "AI 노트북", "스마트글래스"],
    },
    {
        "group_name": "헬시플레저·건강",
        "keywords": ["저속노화", "혈당관리", "단백질 쉐이크", "제로슈거"],
    },
    {
        "group_name": "가성비·다이소·편의점",
        "keywords": ["다이소 추천템", "편의점 신상", "가성비 뷰티", "듀프 화장품"],
    },
    {
        "group_name": "홈뷰티·셀프케어",
        "keywords": ["뷰티 디바이스", "PDRN", "두피케어", "홈에스테틱"],
    },
    {
        "group_name": "시즌·선물·여행",
        "keywords": ["겨울 여행", "연말 선물", "호캉스", "크리스마스 케이크"],
    },
]

DEFAULT_CONFIG: dict[str, Any] = {
    "schedule_time": "00:00",
    "lookback_days": 14,
    "google_trends_limit": 10,
    "enrich_buzz_top_n": 5,
    "device": "",  # "", "pc", "mo"
    "gender": "",  # "", "m", "f"
    "ages": [],  # ["1","2",...] (search-trend) or ["10","20",...] (shopping)
    "kakao": {
        "mode": "me",  # "me" | "friends" | "both"
        "default_url": "https://news.naver.com",
        "include_google_trends": True,
        "include_shopping_categories": True,
        "include_watchlist": True,
        "google_top_n": 5,
        "refresh_token_issued_at": "",
        "plain_template_id": None,
    },
    "shopping_categories": DEFAULT_SHOPPING_CATEGORIES,
    "watchlist_groups": DEFAULT_WATCHLIST_GROUPS,
}


def _deep_merge_defaults(default_val: Any, loaded_val: Any) -> Any:
    if isinstance(default_val, dict) and isinstance(loaded_val, dict):
        merged = deepcopy(default_val)
        for key, val in loaded_val.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(val, dict):
                merged[key] = _deep_merge_defaults(merged[key], val)
            else:
                merged[key] = val
        return merged
    return loaded_val


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """trend_config.json을 로드한다. 파일이 없으면 기본 설정으로 생성한다."""
    cfg_path = Path(path)
    if not cfg_path.exists():
        cfg = deepcopy(DEFAULT_CONFIG)
        save_config(cfg, cfg_path)
        return cfg

    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            loaded = {}
    except (OSError, ValueError):
        loaded = {}

    return _deep_merge_defaults(DEFAULT_CONFIG, loaded)


def save_config(config: dict[str, Any], path: str | Path = DEFAULT_CONFIG_PATH) -> Path:
    """설정을 JSON 파일로 저장한다."""
    cfg_path = Path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return cfg_path

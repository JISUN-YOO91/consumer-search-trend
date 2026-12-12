"""카카오톡 '나에게 보내기' / '친구에게 보내기' REST API 연동 및 소비자 검색 Trend 브리핑 메시지 빌더.

D:\\Agent AI\\News Scrab\\kakao_notifier.py 구조를 참고하여 토큰 자동 갱신·다중 전송 모드를 계승하고,
소비자 검색 트렌드 브리핑(구글 실시간 급상승 + 네이버 소비 분야 + 관심 키워드)에 최적화하였다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

import requests

from trend_clients import TrendReport

KST = timezone(timedelta(hours=9))
KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
KAKAO_MEMO_SEND_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
KAKAO_MEMO_CUSTOM_SEND_URL = "https://kapi.kakao.com/v2/api/talk/memo/send"
KAKAO_FRIENDS_URL = "https://kapi.kakao.com/v1/api/talk/friends"
KAKAO_FRIENDS_SEND_URL = "https://kapi.kakao.com/v1/api/talk/friends/message/default/send"
KAKAO_FRIENDS_CUSTOM_SEND_URL = "https://kapi.kakao.com/v1/api/talk/friends/message/send"

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_TOKEN_PATH = BASE_DIR / ".kakao_tokens.json"
DEFAULT_CONFIG_PATH = BASE_DIR / "trend_config.json"
NEWS_SCRAB_DIR = BASE_DIR.parent / "News Scrab"

MAX_TEXT_LENGTH = 200
MAX_FRIENDS_PER_CALL = 5
VALID_KAKAO_MODES = {"me", "friends", "both"}


class KakaoNotifierError(RuntimeError):
    """카카오톡 메시지 전송 또는 토큰 갱신 중 발생한 오류."""


@dataclass
class KakaoFriend:
    """카카오톡 친구 정보."""

    uuid: str
    nickname: str
    allowed_msg: bool = True


@dataclass
class KakaoMessagePayload:
    """카카오톡 텍스트 템플릿 1건 (최대 200자)."""

    label: str
    text: str
    url: str
    button_title: str = "트렌드 보기"
    section: str = ""

    def to_template_object(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "object_type": "text",
            "text": self.text[:MAX_TEXT_LENGTH],
            "link": (
                {
                    "web_url": self.url,
                    "mobile_web_url": self.url,
                }
                if self.url
                else {}
            ),
        }
        if self.button_title:
            payload["button_title"] = self.button_title
        return payload


def _truncate(text: str, limit: int) -> str:
    cleaned = " ".join((text or "").split())
    if limit <= 0:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 1:
        return cleaned[:limit]
    return cleaned[: limit - 1].rstrip() + "…"


def _format_ratio(val: float) -> str:
    return f"{val:.1f}" if val < 10 else f"{val:.0f}"


def _format_pct(change_pct: float) -> str:
    sign = "+" if change_pct > 0 else ""
    return f"{sign}{change_pct:.1f}%"


def _short_momentum_icon(change_pct: float) -> str:
    if change_pct >= 15.0:
        return "🔥"
    if change_pct >= 5.0:
        return "📈"
    if change_pct <= -15.0:
        return "❄️"
    if change_pct <= -5.0:
        return "📉"
    return "➡️"


def _fit_lines(header: str, lines: list[str], footer: str = "", limit: int = MAX_TEXT_LENGTH) -> str:
    """헤더 + 본문 줄 + 푸터가 카카오톡 200자 제한을 넘지 않도록 깔끔하게 조합한다."""
    parts: list[str] = [header]
    footer_len = (len(footer) + 1) if footer else 0
    for line in lines:
        candidate = "\n".join([*parts, line])
        if len(candidate) + footer_len <= limit:
            parts.append(line)
        else:
            break
    if footer:
        candidate_with_footer = "\n".join([*parts, footer])
        if len(candidate_with_footer) <= limit:
            parts.append(footer)
    return "\n".join(parts)[:limit]


def sync_tokens_from_news_scrab(
    target_token_path: Path = DEFAULT_TOKEN_PATH,
    source_dir: Path = NEWS_SCRAB_DIR,
) -> tuple[bool, str]:
    """News Scrab 폴더의 .kakao_tokens.json을 현재 폴더로 복사 동기화한다."""
    src = source_dir / ".kakao_tokens.json"
    if not src.exists():
        return False, f"원본 토큰 파일이 없습니다: {src}"
    try:
        shutil.copy2(src, target_token_path)
        return True, f"News Scrab 토큰 동기화 완료 -> {target_token_path.name}"
    except OSError as exc:
        return False, f"토큰 동기화 실패: {exc}"


def build_trend_kakao_messages(
    report: TrendReport,
    *,
    default_url: str | None = None,
    include_google: bool = True,
    include_shopping: bool = True,
    include_watchlist: bool = True,
    google_top_n: int = 5,
) -> list[KakaoMessagePayload]:
    """TrendReport를 카카오톡 텍스트 카드(각 200자 이내) 목록으로 변환한다."""
    safe_url = (default_url or os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com")).strip()
    if not safe_url:
        safe_url = "https://news.naver.com"

    short_date = report.report_date[5:].replace("-", "/") if len(report.report_date) >= 10 else report.report_date
    messages: list[KakaoMessagePayload] = []

    # 1) 헤더 종합 요약 카드
    top_google_kw = report.google_trends[0].keyword if report.google_trends else "-"
    top_shop = report.shopping_categories[0] if report.shopping_categories else None
    top_watch = report.watchlist_trends[0] if report.watchlist_trends else None

    header_lines = [
        f"📊 [{short_date} 소비자 검색 Trend]",
        f"기간: 최근 {report.lookback_days}일 ({report.start_date[5:]}~{report.end_date[5:]})",
        f"🔥 실시간 1위: {_truncate(top_google_kw, 18)}",
    ]
    if top_shop:
        header_lines.append(
            f"🛒 소비분야 1위: {top_shop.name} ({_format_pct(top_shop.change_pct)})"
        )
    if top_watch:
        header_lines.append(
            f"🎯 관심급상승: {_truncate(top_watch.name, 14)} ({_format_pct(top_watch.change_pct)})"
        )

    messages.append(
        KakaoMessagePayload(
            label="종합 브리핑",
            section="header",
            text="\n".join(header_lines)[:MAX_TEXT_LENGTH],
            url=safe_url,
            button_title="트렌드 확인",
        )
    )

    # 2) Google Trends 대한민국 실시간 급상승 검색어
    if include_google and report.google_trends:
        top_items = report.google_trends[: max(1, google_top_n)]
        lines: list[str] = []
        for item in top_items:
            kw = _truncate(item.keyword, 15)
            traffic = f"({item.approx_traffic})" if item.approx_traffic and item.approx_traffic != "-" else ""
            headline = _truncate(item.primary_headline, 24) if item.primary_headline else ""
            if headline:
                lines.append(f"{item.rank}.{kw}{traffic} - {headline}")
            else:
                lines.append(f"{item.rank}.{kw}{traffic}")

        # 200자 안에 깔끔하게 들어가도록 필요 시 2장으로 분할
        first_chunk = lines[:3]
        second_chunk = lines[3:]

        card1_text = _fit_lines(f"[🔥 실시간 급상승 TOP {len(top_items)}]", first_chunk)
        messages.append(
            KakaoMessagePayload(
                label="실시간 급상승 (1~3위)",
                section="google",
                text=card1_text,
                url=safe_url,
                button_title="관련 이슈 보기",
            )
        )
        if second_chunk:
            card2_text = _fit_lines(f"[🔥 실시간 급상승 (4~{len(top_items)}위)]", second_chunk)
            messages.append(
                KakaoMessagePayload(
                    label=f"실시간 급상승 (4~{len(top_items)}위)",
                    section="google",
                    text=card2_text,
                    url=safe_url,
                    button_title="관련 이슈 보기",
                )
            )

    # 3) 소비 분야별 검색 트렌드 (상승률 순)
    if include_shopping and report.shopping_categories:
        shop_lines: list[str] = []
        for idx, cat in enumerate(report.shopping_categories[:6], start=1):
            icon = _short_momentum_icon(cat.change_pct)
            shop_lines.append(
                f"{idx}.{cat.name} {icon}{_format_pct(cat.change_pct)} (지수 {_format_ratio(cat.latest_ratio)})"
            )
        top_buzz = report.shopping_categories[0].top_buzz_title
        footer = f"💡인기글: {_truncate(top_buzz, 28)}" if top_buzz else ""
        shop_text = _fit_lines("[🛒 소비 분야별 검색 추세]", shop_lines, footer=footer)
        messages.append(
            KakaoMessagePayload(
                label="소비 분야 트렌드",
                section="shopping",
                text=shop_text,
                url=safe_url,
                button_title="네이버 확인",
            )
        )

    # 4) 지정 관심 키워드·브랜드 비교
    if include_watchlist and report.watchlist_trends:
        watch_lines: list[str] = []
        for idx, item in enumerate(report.watchlist_trends[:5], start=1):
            icon = _short_momentum_icon(item.change_pct)
            name = _truncate(item.name, 14)
            watch_lines.append(
                f"{idx}.{name} {icon}{_format_pct(item.change_pct)} (최근 {_format_ratio(item.recent_avg)})"
            )
        lead = report.watchlist_trends[0]
        lead_buzz = f"📌이슈: {_truncate(lead.top_buzz_title, 28)}" if lead.top_buzz_title else ""
        watch_text = _fit_lines("[🎯 관심 키워드 검색 추이]", watch_lines, footer=lead_buzz)
        messages.append(
            KakaoMessagePayload(
                label="관심 키워드 추이",
                section="watchlist",
                text=watch_text,
                url=safe_url,
                button_title="키워드 보기",
            )
        )

    return messages


class KakaoNotifier:
    """카카오톡 전송기 ('나에게 보내기' 기본 · '친구에게 보내기' 지원 · 토큰 자동 갱신)."""

    def __init__(
        self,
        rest_api_key: str = "",
        client_secret: str = "",
        access_token: str = "",
        refresh_token: str = "",
        receiver_uuids: list[str] | None = None,
        receiver_names: list[str] | None = None,
        plain_template_id: int | None = None,
        token_path: str | Path = DEFAULT_TOKEN_PATH,
        timeout: int = 10,
        session: requests.Session | None = None,
    ) -> None:
        self.rest_api_key = rest_api_key.strip().strip("\"'")
        self.client_secret = client_secret.strip().strip("\"'")
        self.token_path = Path(token_path)
        self.timeout = timeout
        self.session = session or requests.Session()
        self.plain_template_id = self._resolve_plain_template_id(plain_template_id)

        saved = self._load_tokens()
        self.access_token = (access_token or saved.get("access_token", "")).strip().strip("\"'")
        self.refresh_token = (refresh_token or saved.get("refresh_token", "")).strip().strip("\"'")

        env_uuids = [
            u.strip().strip("\"'")
            for u in os.getenv("KAKAO_RECEIVER_UUIDS", "").split(",")
            if u.strip().strip("\"'")
        ]
        env_names = [
            n.strip().strip("\"'")
            for n in os.getenv("KAKAO_RECEIVER_NAMES", "").split(",")
            if n.strip().strip("\"'")
        ]

        raw_uuids = receiver_uuids if receiver_uuids is not None else (saved.get("receiver_uuids") or env_uuids)
        raw_names = receiver_names if receiver_names is not None else (saved.get("receiver_names") or env_names)

        self.receiver_uuids: list[str] = [str(u).strip().strip("\"'") for u in raw_uuids if str(u).strip().strip("\"'")]
        self.receiver_names: list[str] = [str(n).strip().strip("\"'") for n in raw_names if str(n).strip().strip("\"'")]

    @staticmethod
    def _resolve_plain_template_id(explicit: int | None) -> int | None:
        if explicit is not None:
            return int(explicit)
        env_val = os.getenv("KAKAO_PLAIN_TEMPLATE_ID", "").strip()
        if env_val.isdigit():
            return int(env_val)
        if DEFAULT_CONFIG_PATH.exists():
            try:
                cfg = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
                tid = cfg.get("kakao", {}).get("plain_template_id")
                if tid is not None and str(tid).strip().isdigit():
                    return int(str(tid).strip())
            except (OSError, ValueError):
                pass
        return None

    @property
    def is_configured(self) -> bool:
        return bool(self.access_token or (self.rest_api_key and self.refresh_token))

    def _load_tokens(self) -> dict[str, Any]:
        if not self.token_path.exists():
            return {}
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_tokens(self, token_data: dict[str, Any]) -> None:
        existing = self._load_tokens()
        existing.update(token_data)
        existing["updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
        try:
            self.token_path.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def save_selected_friends(self, friends: list[KakaoFriend]) -> None:
        self.receiver_uuids = [f.uuid for f in friends]
        self.receiver_names = [f.nickname for f in friends]
        self._save_tokens(
            {
                "receiver_uuids": self.receiver_uuids,
                "receiver_names": self.receiver_names,
            }
        )

    def refresh_access_token(self) -> str:
        """리프레시 토큰으로 새 액세스 토큰을 발급받고 저장한다."""
        if not self.rest_api_key or not self.refresh_token:
            raise KakaoNotifierError(
                "카카오 토큰 갱신에 필요한 KAKAO_REST_API_KEY 또는 refresh_token이 없습니다. "
                "먼저 `python kakao_auth.py` 또는 `--sync-news-scrab`를 실행해 주세요."
            )

        payload: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": self.rest_api_key,
            "refresh_token": self.refresh_token,
        }
        if self.client_secret:
            payload["client_secret"] = self.client_secret

        try:
            response = self.session.post(KAKAO_TOKEN_URL, data=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KakaoNotifierError(f"카카오 토큰 갱신 네트워크 오류: {exc}") from exc

        if response.status_code != 200:
            raise KakaoNotifierError(
                f"카카오 토큰 갱신 실패 (HTTP {response.status_code}): {response.text.strip()}"
            )

        data = response.json()
        new_access = data.get("access_token", "").strip()
        if not new_access:
            raise KakaoNotifierError("카카오 토큰 갱신 응답에 access_token이 없습니다.")

        self.access_token = new_access
        updated: dict[str, Any] = {"access_token": new_access}
        if data.get("refresh_token"):
            self.refresh_token = str(data["refresh_token"]).strip()
            updated["refresh_token"] = self.refresh_token
        self._save_tokens(updated)
        return self.access_token

    def _request_with_refresh(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> requests.Response:
        if not self.access_token:
            self.refresh_access_token()

        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self.access_token}"}
            if data is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded;charset=utf-8"

            try:
                if method == "GET":
                    response = self.session.get(
                        url,
                        headers=headers,
                        params=params,
                        timeout=self.timeout,
                    )
                else:
                    response = self.session.post(
                        url,
                        headers=headers,
                        data=data,
                        timeout=self.timeout,
                    )
            except requests.RequestException as exc:
                raise KakaoNotifierError(f"카카오 API 네트워크 오류: {exc}") from exc

            if response.status_code == 200:
                return response

            if response.status_code == 401 and attempt == 0 and self.refresh_token:
                self.refresh_access_token()
                continue

            raise KakaoNotifierError(
                f"카카오 API 요청 실패 (HTTP {response.status_code}): {response.text.strip()}"
            )

        raise KakaoNotifierError("카카오 API 요청에 실패했습니다.")

    def get_friends(self, limit: int = 100) -> list[KakaoFriend]:
        response = self._request_with_refresh(
            "GET",
            KAKAO_FRIENDS_URL,
            params={"limit": min(100, max(1, limit))},
        )
        payload = response.json()
        friends: list[KakaoFriend] = []
        for elem in payload.get("elements", []):
            uuid = str(elem.get("uuid", "")).strip()
            if not uuid:
                continue
            friends.append(
                KakaoFriend(
                    uuid=uuid,
                    nickname=str(elem.get("profile_nickname") or "이름없음").strip(),
                    allowed_msg=bool(elem.get("allowed_msg", True)),
                )
            )
        return friends

    def _use_plain_custom_template(self, message: KakaoMessagePayload) -> bool:
        return bool(self.plain_template_id and not message.url and not message.button_title)

    def send_single(self, message: KakaoMessagePayload) -> None:
        """'나와의 채팅'으로 메시지 1건을 전송한다."""
        if self._use_plain_custom_template(message):
            data = {
                "template_id": str(self.plain_template_id),
                "template_args": json.dumps({"BODY": message.text}, ensure_ascii=False),
            }
            self._request_with_refresh("POST", KAKAO_MEMO_CUSTOM_SEND_URL, data=data)
            return

        data = {
            "template_object": json.dumps(
                message.to_template_object(),
                ensure_ascii=False,
            )
        }
        self._request_with_refresh("POST", KAKAO_MEMO_SEND_URL, data=data)

    def send_to_friends(
        self,
        message: KakaoMessagePayload,
        receiver_uuids: list[str] | None = None,
    ) -> None:
        """지정한 친구(들)에게 메시지 1건을 전송한다."""
        targets = [u.strip() for u in (receiver_uuids or self.receiver_uuids) if u.strip()]
        if not targets:
            raise KakaoNotifierError(
                "전송할 친구가 선택되어 있지 않습니다. `python kakao_auth.py --select-friends`를 실행해 주세요."
            )

        if self._use_plain_custom_template(message):
            url = KAKAO_FRIENDS_CUSTOM_SEND_URL
            body_fields = {
                "template_id": str(self.plain_template_id),
                "template_args": json.dumps({"BODY": message.text}, ensure_ascii=False),
            }
        else:
            url = KAKAO_FRIENDS_SEND_URL
            body_fields = {
                "template_object": json.dumps(
                    message.to_template_object(),
                    ensure_ascii=False,
                )
            }

        for idx in range(0, len(targets), MAX_FRIENDS_PER_CALL):
            chunk = targets[idx : idx + MAX_FRIENDS_PER_CALL]
            data = {"receiver_uuids": json.dumps(chunk), **body_fields}
            self._request_with_refresh("POST", url, data=data)

    def send_digest(
        self,
        messages: list[KakaoMessagePayload],
        mode: str = "me",
        receiver_uuids: list[str] | None = None,
        delay_seconds: float = 0.4,
        dry_run: bool = False,
    ) -> int:
        """메시지 목록을 지정한 모드(me/friends/both)로 순차 전송한다."""
        normalized_mode = mode.strip().lower()
        if normalized_mode not in VALID_KAKAO_MODES:
            raise ValueError(f"지원하지 않는 카카오 전송 모드입니다: {mode} (me/friends/both)")

        if dry_run:
            target_desc = {
                "me": "나에게 보내기 (나와의 채팅)",
                "friends": f"친구에게 보내기 ({', '.join(self.receiver_names) if self.receiver_names else '미선택'})",
                "both": f"나에게 + 친구에게 ({', '.join(self.receiver_names) if self.receiver_names else '친구 미선택'})",
            }[normalized_mode]
            print("\n" + "=" * 58)
            print(f"[카카오톡 미리보기] 대상: {target_desc} | 총 {len(messages)}건")
            print("=" * 58)
            for idx, msg in enumerate(messages, start=1):
                print(f"\n--- 메시지 {idx}/{len(messages)} ({msg.label}, {len(msg.text)}자) ---")
                print(msg.text)
                print(f"[버튼: {msg.button_title}] -> {msg.url}")
            print("=" * 58 + "\n")
            return len(messages)

        sent = 0
        for idx, msg in enumerate(messages):
            if normalized_mode in {"me", "both"}:
                self.send_single(msg)
                sent += 1
            if normalized_mode in {"friends", "both"}:
                self.send_to_friends(msg, receiver_uuids=receiver_uuids)
                sent += 1
            if delay_seconds > 0 and idx < len(messages) - 1:
                time.sleep(delay_seconds)
        return sent

    def check_and_warn_refresh_token_expiry(
        self,
        issued_at_str: str,
        ttl_days: int = 60,
        warn_before_days: int = 1,
        today: date | None = None,
        dry_run: bool = False,
    ) -> tuple[bool, int | None]:
        """리프레시 토큰 만료 임박(D-1 이하) 시 본인 '나와의 채팅'으로 알림을 보낸다."""
        raw = (issued_at_str or "").strip()
        if not raw:
            return False, None
        try:
            issued_date = date.fromisoformat(raw[:10])
        except ValueError:
            return False, None

        current_day = today or datetime.now(KST).date()
        expires_at = issued_date + timedelta(days=ttl_days)
        days_left = (expires_at - current_day).days

        if days_left > warn_before_days:
            return False, days_left

        if days_left > 0:
            headline = f"만료까지 {days_left}일 남았습니다 (만료 예정일: {expires_at.isoformat()})."
        elif days_left == 0:
            headline = f"오늘({expires_at.isoformat()}) 만료됩니다!"
        else:
            headline = f"만료 예정일({expires_at.isoformat()})이 {abs(days_left)}일 지났습니다!"

        warn_text = (
            f"⚠️ [카카오 리프레시 토큰 갱신 알림]\n"
            f"{headline}\n"
            f"PC에서 kakao_auth.py 실행 또는 News Scrab 토큰 동기화를 진행해 주세요."
        )[:MAX_TEXT_LENGTH]

        warn_msg = KakaoMessagePayload(
            label="토큰 만료 경고",
            text=warn_text,
            url="https://news.naver.com",
            button_title="확인",
        )
        if dry_run:
            print(f"\n[토큰 만료 경고 미리보기]\n{warn_text}\n")
            return True, days_left

        self.send_single(warn_msg)
        return True, days_left

"""카카오톡 '나에게 보내기' / '친구에게 보내기' OAuth 인증, News Scrab 토큰 동기화 및 테스트 전송 도우미."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode, urlparse
import webbrowser

from dotenv import load_dotenv
import requests

from config_store import DEFAULT_CONFIG_PATH, load_config, save_config
from kakao_notifier import (
    DEFAULT_TOKEN_PATH,
    KAKAO_TOKEN_URL,
    KakaoFriend,
    KakaoMessagePayload,
    KakaoNotifier,
    KakaoNotifierError,
    sync_tokens_from_news_scrab,
)

KST = timezone(timedelta(hours=9))
KAKAO_AUTH_URL = "https://kauth.kakao.com/oauth/authorize"


def extract_auth_code(raw_input: str) -> str:
    text = raw_input.strip()
    if "code=" in text:
        parsed = urlparse(text)
        code_values = parse_qs(parsed.query).get("code", [])
        if code_values:
            return code_values[0].strip()
    return text


def build_auth_url(rest_api_key: str, redirect_uri: str) -> str:
    params = urlencode(
        {
            "client_id": rest_api_key,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "talk_message,friends",
        }
    )
    return f"{KAKAO_AUTH_URL}?{params}"


def select_friends_interactive(notifier: KakaoNotifier, auth_url: str) -> list[KakaoFriend]:
    print("\n=== 카카오톡 친구 목록 조회 ===")
    try:
        friends = notifier.get_friends()
    except KakaoNotifierError as exc:
        print(f"[오류] 친구 목록 조회 실패: {exc}")
        return []

    if not friends:
        print("\n조회된 친구가 없습니다. 친구에게도 보내려면 팀원 등록 및 1회 동의가 필요합니다:")
        print(f"  {auth_url}\n")
        return []

    print("\n메시지를 보낼 수 있는 친구 목록:")
    for idx, friend in enumerate(friends, start=1):
        status = "수신 허용" if friend.allowed_msg else "수신 미동의"
        print(f"  {idx}. {friend.nickname} ({status})")

    raw_choice = input("\n전송할 친구 번호를 입력하세요 (쉼표 구분, 건너뛰려면 Enter): ").strip()
    if not raw_choice:
        return []

    selected: list[KakaoFriend] = []
    for token in raw_choice.split(","):
        token = token.strip()
        if not token.isdigit():
            continue
        pos = int(token)
        if 1 <= pos <= len(friends):
            friend = friends[pos - 1]
            if friend.uuid not in {f.uuid for f in selected}:
                selected.append(friend)

    if selected:
        notifier.save_selected_friends(selected)
        print(f"[저장 완료] 선택된 수신 친구: {', '.join(f.nickname for f in selected)}")
    return selected


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent / ".env")
    parser = argparse.ArgumentParser(description="소비자 검색 Trend 카카오톡 인증·동기화·테스트 도구")
    parser.add_argument(
        "--sync-news-scrab",
        action="store_true",
        help="D:\\Agent AI\\News Scrab\\.kakao_tokens.json 토큰을 현재 폴더로 복사 동기화합니다.",
    )
    parser.add_argument(
        "--test-me",
        action="store_true",
        help="저장된 토큰으로 '나와의 채팅'에 테스트 메시지를 1건 보냅니다.",
    )
    parser.add_argument(
        "--select-friends",
        action="store_true",
        help="친구 목록을 조회하여 수신 친구를 선택합니다.",
    )
    args = parser.parse_args()

    if args.sync_news_scrab:
        ok, msg = sync_tokens_from_news_scrab(DEFAULT_TOKEN_PATH)
        print(f"[{'성공' if ok else '실패'}] {msg}")
        if not args.test_me and not args.select_friends:
            return 0 if ok else 1

    rest_api_key = os.getenv("KAKAO_REST_API_KEY", "").strip()
    client_secret = os.getenv("KAKAO_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("KAKAO_REDIRECT_URI", "https://localhost:5000/oauth").strip()

    if not rest_api_key:
        print("[오류] .env 파일에 KAKAO_REST_API_KEY가 설정되어 있지 않습니다.")
        return 1

    notifier = KakaoNotifier(
        rest_api_key=rest_api_key,
        client_secret=client_secret,
        token_path=DEFAULT_TOKEN_PATH,
    )

    if args.test_me:
        try:
            notifier.send_single(
                KakaoMessagePayload(
                    label="연동 테스트",
                    text="[소비자 검색 Trend] 나와의 채팅 연동 테스트 성공! 이제 최신 소비자 검색 트렌드를 카카오톡으로 받아보실 수 있습니다.",
                    url=os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com"),
                    button_title="트렌드 확인",
                )
            )
            print("[성공] 내 카카오톡('나와의 채팅')으로 테스트 메시지를 보냈습니다!")
            return 0
        except KakaoNotifierError as exc:
            print(f"[실패] 테스트 메시지 전송 오류: {exc}")
            return 1

    auth_url = build_auth_url(rest_api_key, redirect_uri)

    if args.select_friends:
        select_friends_interactive(notifier, auth_url)
        return 0

    print("\n=== 카카오톡 OAuth 신규 인증 (나에게 보내기 / 친구에게 보내기) ===")
    print(f"\n{auth_url}\n")
    open_now = input("브라우저로 바로 열까요? (Y/n): ").strip().lower()
    if open_now in {"", "y", "yes"}:
        webbrowser.open(auth_url)

    raw_code = input("\n리다이렉트 URL 또는 code 입력: ").strip()
    code = extract_auth_code(raw_code)
    if not code:
        print("[오류] 인가 코드가 비어 있습니다.")
        return 1

    payload = {
        "grant_type": "authorization_code",
        "client_id": rest_api_key,
        "redirect_uri": redirect_uri,
        "code": code,
    }
    if client_secret:
        payload["client_secret"] = client_secret

    response = requests.post(KAKAO_TOKEN_URL, data=payload, timeout=10)
    if response.status_code != 200:
        print(f"[오류] 토큰 발급 실패 (HTTP {response.status_code}): {response.text}")
        return 1

    token_data = response.json()
    existing = notifier._load_tokens()
    existing.update(token_data)
    now_kst = datetime.now(KST)
    existing["updated_at"] = now_kst.strftime("%Y-%m-%d %H:%M:%S")
    existing["refresh_token_issued_at"] = now_kst.date().isoformat()
    DEFAULT_TOKEN_PATH.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        cfg = load_config(DEFAULT_CONFIG_PATH)
        cfg.setdefault("kakao", {})["refresh_token_issued_at"] = now_kst.date().isoformat()
        save_config(cfg, DEFAULT_CONFIG_PATH)
    except OSError:
        pass
    print(f"\n[성공] 토큰이 저장되었습니다 -> {DEFAULT_TOKEN_PATH}")

    notifier = KakaoNotifier(
        rest_api_key=rest_api_key,
        client_secret=client_secret,
        token_path=DEFAULT_TOKEN_PATH,
    )
    send_test = input("\n지금 '나와의 채팅'으로 테스트 메시지를 보내볼까요? (Y/n): ").strip().lower()
    if send_test in {"", "y", "yes"}:
        notifier.send_single(
            KakaoMessagePayload(
                label="연동 테스트",
                text="[소비자 검색 Trend] 카카오톡 인증 및 나에게 보내기 테스트 성공!",
                url=os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com"),
                button_title="트렌드 확인",
            )
        )
        print("[성공] 나와의 채팅으로 테스트 메시지를 보냈습니다!")

    return 0


if __name__ == "__main__":
    sys.exit(main())

"""소비자 검색 Trend 일일 자동 수집기 & 내 카카오톡 브리핑 전송 CLI."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from dotenv import load_dotenv
import schedule

from config_store import DEFAULT_CONFIG_PATH, load_config, save_config
from kakao_notifier import (
    DEFAULT_TOKEN_PATH,
    KakaoNotifier,
    KakaoNotifierError,
    build_trend_kakao_messages,
    sync_tokens_from_news_scrab,
)
from storage import TrendStorage, parse_output_formats, render_digest_text
from trend_clients import collect_consumer_trend_report

BASE_DIR = Path(__file__).resolve().parent
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def setup_logging() -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("trend_collector")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="소비자 검색 Trend 자동 수집 & 카카오톡 브리핑 전송기"
    )
    parser.add_argument("--once", action="store_true", help="스케줄 대기 없이 1회 즉시 수집·전송 후 종료")
    parser.add_argument("--wait-schedule", action="store_true", help="시작 시 즉시 실행하지 않고 예약 시각까지 대기")
    parser.add_argument("--setup", action="store_true", help="대화형 설정 메뉴 실행 (관심 키워드·분야·시각·카톡 설정)")
    parser.add_argument("--config", type=str, default=str(DEFAULT_CONFIG_PATH), help="설정 JSON 파일 경로")
    parser.add_argument("--days", type=int, default=None, help="네이버 데이터랩 분석 기간(일, 기본 14일)")
    parser.add_argument("--time", dest="schedule_time", type=str, default=None, help="매일 실행 시각 (HH:MM, 예: 08:30)")
    parser.add_argument(
        "--kakao-mode",
        type=str,
        choices=["me", "friends", "both"],
        default=None,
        help="카카오톡 전송 대상 (기본: me - 나와의 채팅)",
    )
    parser.add_argument("--dry-run-kakao", action="store_true", help="카카오톡 실제 전송 대신 메시지 미리보기 출력")
    parser.add_argument("--no-kakao", action="store_true", help="카카오톡 전송 생략 (수집 및 파일 저장만 수행)")
    parser.add_argument("--sync-tokens", action="store_true", help="실행 전 News Scrab의 카카오 토큰을 동기화")
    parser.add_argument("--format", dest="output_format", type=str, default=None, help="저장 포맷 (all 또는 json,csv,xlsx,txt)")
    return parser


def run_interactive_setup(config_path: Path) -> None:
    cfg = load_config(config_path)
    while True:
        print("\n" + "=" * 56)
        print(" ⚙️ 소비자 검색 Trend 설정 메뉴")
        print("=" * 56)
        print(f" 1. 매일 자동 실행 시각 변경   (현재: {cfg.get('schedule_time', '08:30')})")
        print(f" 2. 분석 기간(일) 변경         (현재: 최근 {cfg.get('lookback_days', 14)}일)")
        print(f" 3. 관심 키워드·브랜드 그룹 편집 (현재: {len(cfg.get('watchlist_groups', []))}개 그룹)")
        print(f" 4. 소비 분야(카테고리) ON/OFF (현재: {sum(1 for c in cfg.get('shopping_categories', []) if c.get('enabled', True))}개 활성)")
        print(f" 5. 카카오톡 전송 모드 변경     (현재: {cfg.get('kakao', {}).get('mode', 'me')})")
        print(" 6. News Scrab 카카오 토큰 동기화")
        print(" 0. 저장 후 종료")
        print("=" * 56)

        choice = input("번호 선택: ").strip()
        if choice == "0":
            save_config(cfg, config_path)
            print(f"[저장 완료] {config_path}")
            return

        if choice == "1":
            val = input("매일 실행 시각 입력 (HH:MM, 예: 08:30): ").strip()
            if HHMM_RE.match(val):
                cfg["schedule_time"] = val
                save_config(cfg, config_path)
                print(f"[변경 완료] 실행 시각 -> {val}")
            else:
                print("[오류] HH:MM 형식으로 입력해 주세요 (예: 08:30).")

        elif choice == "2":
            raw = input("분석 기간 일수 입력 (7~90, 예: 14): ").strip()
            if raw.isdigit() and 3 <= int(raw) <= 365:
                cfg["lookback_days"] = int(raw)
                save_config(cfg, config_path)
                print(f"[변경 완료] 분석 기간 -> 최근 {raw}일")
            else:
                print("[오류] 3~365 사이의 숫자를 입력해 주세요.")

        elif choice == "3":
            groups: list[dict[str, Any]] = cfg.get("watchlist_groups", [])
            print("\n현재 관심 키워드 그룹:")
            for idx, g in enumerate(groups, start=1):
                print(f"  {idx}. {g['group_name']}: {', '.join(g['keywords'])}")
            print("\n[A] 새 그룹 추가  [D] 그룹 삭제  [Enter] 뒤로")
            sub = input("선택: ").strip().lower()
            if sub == "a":
                gname = input("새 그룹 이름 (예: 뷰티 신상): ").strip()
                kws_raw = input("포함 키워드 (쉼표 구분, 예: PDRN, 레티놀, 뷰티 디바이스): ").strip()
                kws = [k.strip() for k in kws_raw.split(",") if k.strip()]
                if gname and kws:
                    groups.append({"group_name": gname, "keywords": kws})
                    cfg["watchlist_groups"] = groups
                    save_config(cfg, config_path)
                    print(f"[추가 완료] {gname}")
            elif sub == "d":
                num = input("삭제할 그룹 번호: ").strip()
                if num.isdigit() and 1 <= int(num) <= len(groups):
                    removed = groups.pop(int(num) - 1)
                    cfg["watchlist_groups"] = groups
                    save_config(cfg, config_path)
                    print(f"[삭제 완료] {removed['group_name']}")

        elif choice == "4":
            cats = cfg.get("shopping_categories", [])
            for idx, c in enumerate(cats, start=1):
                mark = "ON " if c.get("enabled", True) else "OFF"
                print(f"  {idx}. [{mark}] {c['name']}")
            raw = input("토글할 분야 번호 입력 (쉼표 구분, 예: 7,8): ").strip()
            for tok in raw.split(","):
                tok = tok.strip()
                if tok.isdigit() and 1 <= int(tok) <= len(cats):
                    c = cats[int(tok) - 1]
                    c["enabled"] = not c.get("enabled", True)
            save_config(cfg, config_path)
            print("[저장 완료] 소비 분야 설정이 업데이트되었습니다.")

        elif choice == "5":
            mode = input("전송 모드 입력 (me=나에게 / friends=친구에게 / both=둘 다): ").strip().lower()
            if mode in {"me", "friends", "both"}:
                cfg.setdefault("kakao", {})["mode"] = mode
                save_config(cfg, config_path)
                print(f"[변경 완료] 카카오톡 전송 모드 -> {mode}")
            else:
                print("[오류] me, friends, both 중 하나를 입력해 주세요.")

        elif choice == "6":
            ok, msg = sync_tokens_from_news_scrab(DEFAULT_TOKEN_PATH)
            print(f"[{'성공' if ok else '실패'}] {msg}")


def run_once(
    *,
    config_path: Path,
    lookback_days: int | None = None,
    kakao_mode: str | None = None,
    dry_run_kakao: bool = False,
    no_kakao: bool = False,
    output_format: str | None = None,
    logger: logging.Logger,
) -> int:
    cfg = load_config(config_path)
    naver_id = os.getenv("NAVER_CLIENT_ID", "").strip()
    naver_secret = os.getenv("NAVER_CLIENT_SECRET", "").strip()

    logger.info("소비자 검색 트렌드 수집 시작 (최근 %s일)...", lookback_days or cfg.get("lookback_days", 14))
    report = collect_consumer_trend_report(
        naver_client_id=naver_id,
        naver_client_secret=naver_secret,
        config=cfg,
        lookback_days=lookback_days,
    )

    output_dir = Path(os.getenv("OUTPUT_DIR", "data"))
    if not output_dir.is_absolute():
        output_dir = BASE_DIR / output_dir
    formats = parse_output_formats(output_format or os.getenv("OUTPUT_FORMAT", "all"))

    storage = TrendStorage(output_dir)
    saved_paths = storage.save_report(report, formats=formats)
    logger.info(
        "수집 완료: Google 실시간 %d건 | 소비분야 %d건 | 관심그룹 %d건",
        len(report.google_trends),
        len(report.shopping_categories),
        len(report.watchlist_trends),
    )
    for fmt, p in saved_paths.items():
        logger.info("저장 완료 [%s]: %s", fmt.upper(), p)

    print("\n" + render_digest_text(report))

    if no_kakao:
        logger.info("--no-kakao 옵션으로 카카오톡 전송을 생략합니다.")
        return 0

    kakao_cfg = cfg.get("kakao", {})
    mode = (kakao_mode or os.getenv("KAKAO_MODE") or kakao_cfg.get("mode", "me")).strip().lower()
    messages = build_trend_kakao_messages(
        report,
        default_url=kakao_cfg.get("default_url") or os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com"),
        include_google=bool(kakao_cfg.get("include_google_trends", True)),
        include_shopping=bool(kakao_cfg.get("include_shopping_categories", True)),
        include_watchlist=bool(kakao_cfg.get("include_watchlist", True)),
        google_top_n=int(kakao_cfg.get("google_top_n", 5)),
    )

    notifier = KakaoNotifier(
        rest_api_key=os.getenv("KAKAO_REST_API_KEY", ""),
        client_secret=os.getenv("KAKAO_CLIENT_SECRET", ""),
        access_token=os.getenv("KAKAO_ACCESS_TOKEN", ""),
        refresh_token=os.getenv("KAKAO_REFRESH_TOKEN", ""),
        token_path=DEFAULT_TOKEN_PATH,
    )

    if not dry_run_kakao and not notifier.is_configured:
        logger.error("카카오톡 토큰이 설정되지 않았습니다. `python kakao_auth.py --sync-news-scrab` 또는 `python kakao_auth.py`를 실행해 주세요.")
        return 1

    try:
        sent_count = notifier.send_digest(messages, mode=mode, dry_run=dry_run_kakao)
        if dry_run_kakao:
            logger.info("카카오톡 미리보기 출력 완료 (%d건)", sent_count)
        else:
            logger.info("카카오톡 전송 완료! (모드: %s, 총 %d건)", mode, sent_count)
            issued_at = str(kakao_cfg.get("refresh_token_issued_at", "")).strip()
            if issued_at:
                notifier.check_and_warn_refresh_token_expiry(issued_at)
    except KakaoNotifierError as exc:
        logger.error("카카오톡 전송 실패: %s", exc)
        return 1

    return 0


def main() -> int:
    load_dotenv(BASE_DIR / ".env")
    logger = setup_logging()
    args = build_arg_parser().parse_args()
    config_path = Path(args.config)

    if args.sync_tokens:
        ok, msg = sync_tokens_from_news_scrab(DEFAULT_TOKEN_PATH)
        logger.info("토큰 동기화: %s", msg)
        if not ok:
            return 1

    if args.setup:
        run_interactive_setup(config_path)
        return 0

    if args.once:
        return run_once(
            config_path=config_path,
            lookback_days=args.days,
            kakao_mode=args.kakao_mode,
            dry_run_kakao=args.dry_run_kakao,
            no_kakao=args.no_kakao,
            output_format=args.output_format,
            logger=logger,
        )

    cfg = load_config(config_path)
    sched_time = (args.schedule_time or os.getenv("SCHEDULE_TIME") or cfg.get("schedule_time", "08:30")).strip()
    if not HHMM_RE.match(sched_time):
        logger.error("잘못된 스케줄 시각 형식입니다: %s (HH:MM 형식 필요)", sched_time)
        return 1

    def job() -> None:
        run_once(
            config_path=config_path,
            lookback_days=args.days,
            kakao_mode=args.kakao_mode,
            dry_run_kakao=args.dry_run_kakao,
            no_kakao=args.no_kakao,
            output_format=args.output_format,
            logger=logger,
        )

    schedule.every().day.at(sched_time).do(job)
    logger.info("매일 %s 자동 실행 스케줄러가 시작되었습니다. (종료: Ctrl+C)", sched_time)

    if not args.wait_schedule:
        job()

    try:
        while True:
            schedule.run_pending()
            time.sleep(20)
    except KeyboardInterrupt:
        logger.info("스케줄러를 종료합니다.")
        return 0


if __name__ == "__main__":
    sys.exit(main())

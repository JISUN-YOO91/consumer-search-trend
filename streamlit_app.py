"""소비자 검색 Trend 분석 & 내 카카오톡 브리핑 Streamlit 웹 대시보드."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import pandas as pd
import streamlit as st

from config_store import DEFAULT_CONFIG_PATH, load_config, save_config
from kakao_notifier import (
    DEFAULT_TOKEN_PATH,
    NEWS_SCRAB_DIR,
    KakaoNotifier,
    KakaoNotifierError,
    build_trend_kakao_messages,
    sync_tokens_from_news_scrab,
)
from storage import (
    TrendStorage,
    render_digest_text,
    report_to_csv_bytes,
    report_to_xlsx_bytes,
)
from trend_clients import (
    AGE_LABELS,
    TrendReport,
    TrendSeriesItem,
    collect_consumer_trend_report,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

st.set_page_config(
    page_title="소비자 검색 Trend 대시보드",
    page_icon="📈",
    layout="wide",
)


def sync_env() -> None:
    load_dotenv(BASE_DIR / ".env")
    try:
        for key, value in st.secrets.items():
            if isinstance(value, (str, int, float, bool)):
                os.environ.setdefault(str(key), str(value))
    except Exception:  # noqa: BLE001
        pass


def check_app_password() -> bool:
    """Streamlit Cloud Secrets에 APP_PASSWORD가 설정된 경우 비밀번호 인증 화면을 표시한다."""
    app_password = os.getenv("APP_PASSWORD", "").strip()
    if not app_password:
        return True
    if st.session_state.get("authenticated"):
        return True

    st.markdown("### 🔒 소비자 검색 Trend 로그인")
    st.caption("대시보드 및 카카오톡 전송 기능을 사용하려면 비밀번호를 입력하세요.")
    with st.form("login_form"):
        entered = st.text_input("비밀번호", type="password")
        if st.form_submit_button("로그인", type="primary"):
            if entered == app_password:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("비밀번호가 올바르지 않습니다.")
    return False


def make_notifier() -> KakaoNotifier:
    return KakaoNotifier(
        rest_api_key=os.getenv("KAKAO_REST_API_KEY", ""),
        client_secret=os.getenv("KAKAO_CLIENT_SECRET", ""),
        access_token=os.getenv("KAKAO_ACCESS_TOKEN", ""),
        refresh_token=os.getenv("KAKAO_REFRESH_TOKEN", ""),
        token_path=DEFAULT_TOKEN_PATH,
    )


def series_list_to_pivot_df(series_list: list[TrendSeriesItem]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for item in series_list:
        for pt in item.points:
            rows.append({"날짜": pt["period"], "항목": item.name, "지수": pt["ratio"]})
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    return df.pivot_table(index="날짜", columns="항목", values="지수", aggfunc="mean").sort_index()


def series_list_to_summary_df(series_list: list[TrendSeriesItem]) -> pd.DataFrame:
    records = []
    for idx, item in enumerate(series_list, start=1):
        records.append(
            {
                "순위": idx,
                "항목명": item.name,
                "추세": item.momentum,
                "증감률(%)": item.change_pct,
                "최신지수": item.latest_ratio,
                "최근3일평균": item.recent_avg,
                "이전평균": item.prev_avg,
                "최고점": f"{item.peak_date} ({item.peak_ratio:.1f})" if item.peak_date else "-",
                "핵심키워드": ", ".join(item.keywords[:5]),
            }
        )
    return pd.DataFrame(records)


def main() -> None:
    sync_env()
    if not check_app_password():
        return
    storage = TrendStorage(DATA_DIR)
    cfg = load_config(DEFAULT_CONFIG_PATH)

    if "current_report" not in st.session_state:
        st.session_state["current_report"] = storage.load_latest_report()

    # ── 사이드바 ──
    with st.sidebar:
        st.header("📈 소비자 검색 Trend")
        st.caption("Google 실시간 + 네이버 데이터랩 + 카카오톡 브리핑")

        lookback_days = st.selectbox(
            "분석 기간",
            options=[7, 14, 30, 60, 90],
            index=[7, 14, 30, 60, 90].index(cfg.get("lookback_days", 14))
            if cfg.get("lookback_days", 14) in [7, 14, 30, 60, 90]
            else 1,
            format_func=lambda d: f"최근 {d}일",
        )
        device_label = st.radio(
            "검색 기기",
            options=["전체", "모바일", "PC"],
            horizontal=True,
        )
        device_val = {"전체": "", "모바일": "mo", "PC": "pc"}[device_label]

        gender_label = st.radio(
            "성별 필터",
            options=["전체", "여성", "남성"],
            horizontal=True,
        )
        gender_val = {"전체": "", "여성": "f", "남성": "m"}[gender_label]

        selected_age_labels = st.multiselect("연령대 필터 (미선택 시 전체)", options=list(AGE_LABELS.keys()))
        selected_ages = [AGE_LABELS[lbl] for lbl in selected_age_labels]

        collect_clicked = st.button("🔄 최신 트렌드 지금 수집", type="primary", use_container_width=True)

        st.divider()
        st.subheader("💬 카카오톡 전송")
        kakao_cfg = cfg.get("kakao", {})
        mode_options = ["me", "friends", "both"]
        mode_labels = {
            "me": "나에게 보내기 (나와의 채팅)",
            "friends": "선택한 친구에게 보내기",
            "both": "나에게 + 친구에게 동시",
        }
        default_mode = kakao_cfg.get("mode", "me")
        kakao_mode = st.selectbox(
            "전송 대상",
            options=mode_options,
            index=mode_options.index(default_mode) if default_mode in mode_options else 0,
            format_func=lambda m: mode_labels[m],
        )

        inc_google = st.checkbox("실시간 급상승 포함", value=bool(kakao_cfg.get("include_google_trends", True)))
        inc_shop = st.checkbox("소비 분야 트렌드 포함", value=bool(kakao_cfg.get("include_shopping_categories", True)))
        inc_watch = st.checkbox("관심 키워드 비교 포함", value=bool(kakao_cfg.get("include_watchlist", True)))
        google_top_n = st.slider("카톡 실시간 키워드 수", min_value=3, max_value=8, value=int(kakao_cfg.get("google_top_n", 5)))

        notifier = make_notifier()
        if notifier.is_configured:
            st.success("카카오 토큰 연동됨", icon="✅")
        else:
            st.warning("카카오 토큰 미설정", icon="⚠️")

        send_kakao_clicked = st.button("💬 내 카카오톡으로 브리핑 보내기", use_container_width=True)

        if NEWS_SCRAB_DIR.exists():
            if st.button("🔁 News Scrab 토큰 다시 동기화", use_container_width=True):
                ok, msg = sync_tokens_from_news_scrab(DEFAULT_TOKEN_PATH)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        st.divider()
        saved_files = storage.list_report_files()
        if saved_files:
            st.subheader("📂 저장된 일일 리포트")
            chosen_file = st.selectbox(
                "과거 리포트 불러오기",
                options=saved_files,
                format_func=lambda p: p.stem.replace("trend_report_", ""),
            )
            if st.button("불러오기", use_container_width=True):
                loaded = storage.load_report(chosen_file)
                if loaded:
                    st.session_state["current_report"] = loaded
                    st.rerun()

    # ── 수집 실행 처리 ──
    if collect_clicked:
        with st.spinner("Google Trends & 네이버 데이터랩 최신 소비자 트렌드를 수집 중입니다..."):
            report = collect_consumer_trend_report(
                naver_client_id=os.getenv("NAVER_CLIENT_ID", ""),
                naver_client_secret=os.getenv("NAVER_CLIENT_SECRET", ""),
                config=cfg,
                lookback_days=lookback_days,
                device=device_val,
                gender=gender_val,
                ages=selected_ages,
            )
            storage.save_report(report, formats={"json", "csv", "xlsx", "txt"})
            st.session_state["current_report"] = report
            st.success(f"수집 완료! ({report.collected_at})")

    report: TrendReport | None = st.session_state.get("current_report")

    # ── 카톡 발송 실행 처리 ──
    if send_kakao_clicked:
        if report is None:
            st.warning("먼저 왼쪽의 '🔄 최신 트렌드 지금 수집' 버튼을 눌러 트렌드를 수집해 주세요.")
        else:
            messages = build_trend_kakao_messages(
                report,
                default_url=kakao_cfg.get("default_url") or os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com"),
                include_google=inc_google,
                include_shopping=inc_shop,
                include_watchlist=inc_watch,
                google_top_n=google_top_n,
            )
            try:
                sent_cnt = notifier.send_digest(messages, mode=kakao_mode, dry_run=False)
                st.toast(f"카카오톡 전송 완료! ({sent_cnt}건)", icon="💬")
                st.success(f"카카오톡({mode_labels[kakao_mode]})으로 총 {sent_cnt}건의 브리핑 카드를 전송했습니다!")
            except KakaoNotifierError as exc:
                st.error(f"카카오톡 전송 실패: {exc}")

    # ── 메인 헤더 ──
    st.title("📊 소비자 검색 Trend 대시보드")
    if report is None:
        st.info("아직 수집된 리포트가 없습니다. 왼쪽 사이드바의 **🔄 최신 트렌드 지금 수집** 버튼을 눌러 첫 트렌드 분석을 시작해 보세요!")
        return

    st.caption(
        f"수집 시각: {report.collected_at} | 분석 기간: {report.start_date} ~ {report.end_date} (최근 {report.lookback_days}일)"
    )

    if report.warnings:
        for w in report.warnings:
            st.warning(w)

    # ── 상단 KPI 카드 ──
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        top_g = report.google_trends[0] if report.google_trends else None
        st.metric(
            "🔥 실시간 급상승 1위",
            top_g.keyword if top_g else "-",
            top_g.approx_traffic if top_g else "",
        )
    with col2:
        top_s = report.shopping_categories[0] if report.shopping_categories else None
        st.metric(
            "🛒 소비 분야 상승 1위",
            top_s.name if top_s else "-",
            f"{top_s.change_pct:+.1f}%" if top_s else "",
        )
    with col3:
        top_w = report.watchlist_trends[0] if report.watchlist_trends else None
        st.metric(
            "🎯 관심 키워드 상승 1위",
            top_w.name if top_w else "-",
            f"{top_w.change_pct:+.1f}%" if top_w else "",
        )
    with col4:
        st.metric(
            "📦 수집 항목 수",
            f"{len(report.google_trends) + len(report.shopping_categories) + len(report.watchlist_trends)}건",
            f"실시간 {len(report.google_trends)} · 분야 {len(report.shopping_categories)} · 관심 {len(report.watchlist_trends)}",
        )

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "🔥 실시간 급상승 (Google + 네이버)",
            "🛒 소비 분야별 트렌드",
            "🎯 관심 키워드·브랜드 비교",
            "💬 카카오톡 브리핑 & 다운로드",
        ]
    )

    # ── Tab 1: Google Trends KR + 네이버 반응 ──
    with tab1:
        st.subheader("대한민국 실시간 급상승 검색어 (Google Trends KR)")
        if not report.google_trends:
            st.info("수집된 Google 실시간 검색어가 없습니다.")
        else:
            for item in report.google_trends:
                with st.container(border=True):
                    c_left, c_right = st.columns([3, 1])
                    with c_left:
                        st.markdown(f"#### {item.rank}위. {item.keyword}  `{item.approx_traffic}`")
                        if item.news_items:
                            for n in item.news_items[:2]:
                                src_badge = f"({n.source}) " if n.source else ""
                                if n.url:
                                    st.markdown(f"- {src_badge}[{n.title}]({n.url})")
                                else:
                                    st.markdown(f"- {src_badge}{n.title}")
                        elif item.naver_top_headline:
                            st.markdown(f"- [{item.naver_top_headline}]({item.naver_top_url})")
                    with c_right:
                        st.caption(f"발생: {item.pub_date or '-'}")
                        if item.naver_blog_total or item.naver_news_total:
                            st.caption(f"네이버 블로그: **{item.naver_blog_total:,}**")
                            st.caption(f"네이버 뉴스: **{item.naver_news_total:,}**")

    # ── Tab 2: 소비 분야별 트렌드 ──
    with tab2:
        st.subheader("소비 분야별 검색 트렌드 추이")
        if report.shopping_source_note:
            if "미활성화" in report.shopping_source_note:
                st.info(
                    f"ℹ️ {report.shopping_source_note}\n\n"
                    "네이버 클라우드 플랫폼(NCP) 콘솔 > NAVER API HUB 애플리케이션 설정에서 "
                    "**데이터랩(쇼핑인사이트)**을 체크하면 실제 쇼핑 클릭 지수로 자동 전환됩니다."
                )
            else:
                st.success(f"✅ 데이터 소스: {report.shopping_source_note}")

        if report.shopping_categories:
            pivot_df = series_list_to_pivot_df(report.shopping_categories)
            if not pivot_df.empty:
                st.line_chart(pivot_df, height=340)
            st.dataframe(
                series_list_to_summary_df(report.shopping_categories),
                use_container_width=True,
                hide_index=True,
            )

            st.markdown("##### 분야별 최신 소비자 인기글 (네이버 블로그)")
            for s in report.shopping_categories[:4]:
                if s.top_buzz_title:
                    st.markdown(
                        f"- **{s.name}** ({s.momentum} `{s.change_pct:+.1f}%`): "
                        f"[{s.top_buzz_title}]({s.top_buzz_url})"
                    )
        else:
            st.info("표시할 소비 분야 데이터가 없습니다.")

    # ── Tab 3: 관심 키워드·브랜드 비교 + 실시간 편집 ──
    with tab3:
        st.subheader("지정 관심 키워드·브랜드 검색 추이 (네이버 데이터랩)")
        if report.watchlist_trends:
            watch_pivot = series_list_to_pivot_df(report.watchlist_trends)
            if not watch_pivot.empty:
                st.line_chart(watch_pivot, height=340)
            st.dataframe(
                series_list_to_summary_df(report.watchlist_trends),
                use_container_width=True,
                hide_index=True,
            )
            st.markdown("##### 상위 관심 그룹 최신 이슈")
            for w in report.watchlist_trends[:4]:
                if w.top_buzz_title:
                    st.markdown(
                        f"- **{w.name}** ({w.momentum} `{w.change_pct:+.1f}%` | 블로그 {w.blog_total:,} · 뉴스 {w.news_total:,}): "
                        f"[{w.top_buzz_title}]({w.top_buzz_url})"
                    )
        else:
            st.info("표시할 관심 키워드 데이터가 없습니다.")

        st.divider()
        st.markdown("#### ✏️ 관심 키워드·브랜드 그룹 관리")
        groups: list[dict[str, Any]] = list(cfg.get("watchlist_groups", []))
        for idx, grp in enumerate(groups):
            g_col1, g_col2, g_col3 = st.columns([2, 5, 1])
            with g_col1:
                st.text(grp["group_name"])
            with g_col2:
                st.caption(", ".join(grp["keywords"]))
            with g_col3:
                if st.button("삭제", key=f"del_grp_{idx}"):
                    groups.pop(idx)
                    cfg["watchlist_groups"] = groups
                    save_config(cfg, DEFAULT_CONFIG_PATH)
                    st.success("삭제했습니다. 왼쪽 '최신 트렌드 지금 수집'을 누르면 반영됩니다.")
                    st.rerun()

        with st.form("add_watchlist_form", clear_on_submit=True):
            c1, c2 = st.columns([2, 4])
            with c1:
                new_group_name = st.text_input("새 그룹명", placeholder="예: 프리미엄 가전")
            with c2:
                new_keywords_raw = st.text_input(
                    "키워드 (쉼표 구분)",
                    placeholder="예: 로보락, 다이슨 에어랩, 음식물처리기",
                )
            submitted = st.form_submit_button("➕ 관심 그룹 추가 저장")
            if submitted:
                kws = [k.strip() for k in new_keywords_raw.split(",") if k.strip()]
                if new_group_name.strip() and kws:
                    groups.append({"group_name": new_group_name.strip(), "keywords": kws})
                    cfg["watchlist_groups"] = groups
                    save_config(cfg, DEFAULT_CONFIG_PATH)
                    st.success(f"'{new_group_name.strip()}' 그룹이 저장되었습니다! '🔄 최신 트렌드 지금 수집'으로 즉시 분석하세요.")
                    st.rerun()
                else:
                    st.error("그룹명과 키워드를 모두 입력해 주세요.")

    # ── Tab 4: 카카오톡 미리보기 & 다운로드 ──
    with tab4:
        st.subheader("💬 카카오톡 발송 카드 미리보기 (각 200자 이내)")
        preview_msgs = build_trend_kakao_messages(
            report,
            default_url=kakao_cfg.get("default_url") or os.getenv("KAKAO_DEFAULT_URL", "https://news.naver.com"),
            include_google=inc_google,
            include_shopping=inc_shop,
            include_watchlist=inc_watch,
            google_top_n=google_top_n,
        )
        for idx, msg in enumerate(preview_msgs, start=1):
            with st.container(border=True):
                st.caption(f"카드 {idx}/{len(preview_msgs)} · {msg.label} · {len(msg.text)}/200자")
                st.code(msg.text, language=None)

        st.divider()
        st.subheader("📥 리포트 파일 다운로드")
        dl1, dl2, dl3, dl4 = st.columns(4)
        stamp = report.report_date or "latest"
        with dl1:
            st.download_button(
                "📊 Excel (.xlsx)",
                data=report_to_xlsx_bytes(report),
                file_name=f"trend_report_{stamp}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
        with dl2:
            st.download_button(
                "📄 CSV (.csv)",
                data=report_to_csv_bytes(report),
                file_name=f"trend_summary_{stamp}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with dl3:
            st.download_button(
                "📝 브리핑 (.txt)",
                data=render_digest_text(report).encode("utf-8"),
                file_name=f"trend_digest_{stamp}.txt",
                mime="text/plain",
                use_container_width=True,
            )
        with dl4:
            st.download_button(
                "🗂️ JSON (.json)",
                data=json.dumps(report.to_dict(), ensure_ascii=False, indent=2).encode("utf-8"),
                file_name=f"trend_report_{stamp}.json",
                mime="application/json",
                use_container_width=True,
            )


if __name__ == "__main__":
    main()

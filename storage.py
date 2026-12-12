"""소비자 검색 Trend 리포트 저장 (JSON / CSV / 다중 시트 Excel / 브리핑 TXT) 및 이력 조회."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from trend_clients import TrendReport

CSV_HEADERS = [
    "구분",
    "순위",
    "항목명",
    "지표/검색량",
    "변동률(%)",
    "추세",
    "네이버블로그",
    "네이버뉴스",
    "핵심키워드/관련이슈",
    "링크",
]


def parse_output_formats(raw: str) -> set[str]:
    tokens = {t.strip().lower() for t in (raw or "all").split(",") if t.strip()}
    if not tokens or "all" in tokens:
        return {"json", "csv", "xlsx", "txt"}
    return tokens & {"json", "csv", "xlsx", "txt"}


def build_summary_rows(report: TrendReport) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for g in report.google_trends:
        rows.append(
            {
                "구분": "Google 실시간 급상승",
                "순위": g.rank,
                "항목명": g.keyword,
                "지표/검색량": g.approx_traffic,
                "변동률(%)": "",
                "추세": "🔥 실시간",
                "네이버블로그": g.naver_blog_total,
                "네이버뉴스": g.naver_news_total,
                "핵심키워드/관련이슈": g.primary_headline,
                "링크": g.primary_url,
            }
        )
    for idx, s in enumerate(report.shopping_categories, start=1):
        rows.append(
            {
                "구분": "소비 분야 트렌드",
                "순위": idx,
                "항목명": s.name,
                "지표/검색량": f"최근지수 {s.latest_ratio:.1f} (평균 {s.recent_avg:.1f})",
                "변동률(%)": s.change_pct,
                "추세": s.momentum,
                "네이버블로그": s.blog_total,
                "네이버뉴스": s.news_total,
                "핵심키워드/관련이슈": ", ".join(s.keywords[:4]) + (f" | {s.top_buzz_title}" if s.top_buzz_title else ""),
                "링크": s.top_buzz_url,
            }
        )
    for idx, w in enumerate(report.watchlist_trends, start=1):
        rows.append(
            {
                "구분": "관심 키워드 비교",
                "순위": idx,
                "항목명": w.name,
                "지표/검색량": f"최근지수 {w.latest_ratio:.1f} (평균 {w.recent_avg:.1f})",
                "변동률(%)": w.change_pct,
                "추세": w.momentum,
                "네이버블로그": w.blog_total,
                "네이버뉴스": w.news_total,
                "핵심키워드/관련이슈": ", ".join(w.keywords[:4]) + (f" | {w.top_buzz_title}" if w.top_buzz_title else ""),
                "링크": w.top_buzz_url,
            }
        )
    return rows


def render_digest_text(report: TrendReport) -> str:
    lines: list[str] = [
        "=" * 64,
        f" 📊 소비자 검색 Trend 일일 브리핑 ({report.report_date})",
        f" 수집 시각: {report.collected_at} | 분석 기간: {report.start_date} ~ {report.end_date} ({report.lookback_days}일)",
        "=" * 64,
        "",
        "[1. Google Trends 대한민국 실시간 급상승 검색어]",
    ]
    if report.google_trends:
        for g in report.google_trends:
            buzz = f" | 블로그 {g.naver_blog_total:,} / 뉴스 {g.naver_news_total:,}" if (g.naver_blog_total or g.naver_news_total) else ""
            lines.append(f"  {g.rank:2d}. {g.keyword} ({g.approx_traffic}){buzz}")
            if g.primary_headline:
                lines.append(f"      ↳ {g.primary_headline}")
    else:
        lines.append("  (수집된 실시간 검색어가 없습니다.)")

    lines.append("")
    lines.append(f"[2. 소비 분야별 검색 트렌드]  ※ {report.shopping_source_note}")
    if report.shopping_categories:
        for idx, s in enumerate(report.shopping_categories, start=1):
            sign = "+" if s.change_pct > 0 else ""
            lines.append(
                f"  {idx}. {s.name:<10} | {s.momentum} ({sign}{s.change_pct:.1f}%) | 최근지수 {s.latest_ratio:.1f} | 최고 {s.peak_date}({s.peak_ratio:.1f})"
            )
            if s.top_buzz_title:
                lines.append(f"      ↳ 인기글: {s.top_buzz_title}")
    else:
        lines.append("  (수집된 소비 분야 데이터가 없습니다.)")

    lines.append("")
    lines.append("[3. 관심 키워드·브랜드 검색 추이 비교]")
    if report.watchlist_trends:
        for idx, w in enumerate(report.watchlist_trends, start=1):
            sign = "+" if w.change_pct > 0 else ""
            kws = ", ".join(w.keywords[:4])
            lines.append(
                f"  {idx}. {w.name:<14} | {w.momentum} ({sign}{w.change_pct:.1f}%) | 최근지수 {w.latest_ratio:.1f} | [{kws}]"
            )
            if w.top_buzz_title:
                lines.append(f"      ↳ 관련 이슈: {w.top_buzz_title}")
    else:
        lines.append("  (수집된 관심 키워드 데이터가 없습니다.)")

    if report.warnings:
        lines.append("")
        lines.append("[참고 / 안내]")
        for warn in report.warnings:
            lines.append(f"  - {warn}")

    return "\n".join(lines) + "\n"


def report_to_csv_bytes(report: TrendReport) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_HEADERS, extrasaction="ignore")
    writer.writeheader()
    for row in build_summary_rows(report):
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def _style_header_row(ws: Any, col_widths: list[int]) -> None:
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for idx, width in enumerate(col_widths, start=1):
        col_letter = ws.cell(row=1, column=idx).column_letter
        ws.column_dimensions[col_letter].width = width


def report_to_xlsx_bytes(report: TrendReport) -> bytes:
    wb = Workbook()

    # Sheet 1: 실시간 급상승
    ws1 = wb.active
    ws1.title = "실시간급상승"
    ws1.append(["순위", "키워드", "검색량", "발생시각(KST)", "네이버블로그", "네이버뉴스", "대표 관련 이슈", "링크"])
    for g in report.google_trends:
        ws1.append(
            [
                g.rank,
                g.keyword,
                g.approx_traffic,
                g.pub_date,
                g.naver_blog_total,
                g.naver_news_total,
                g.primary_headline,
                g.primary_url,
            ]
        )
    _style_header_row(ws1, [8, 22, 12, 18, 14, 14, 48, 42])

    # Sheet 2: 소비 분야 트렌드
    ws2 = wb.create_sheet("소비분야트렌드")
    ws2.append(["순위", "소비분야", "추세", "증감률(%)", "최신지수", "최근3일평균", "이전평균", "최고점일자", "대표키워드", "최신인기글"])
    for idx, s in enumerate(report.shopping_categories, start=1):
        ws2.append(
            [
                idx,
                s.name,
                s.momentum,
                s.change_pct,
                s.latest_ratio,
                s.recent_avg,
                s.prev_avg,
                f"{s.peak_date} ({s.peak_ratio:.1f})",
                ", ".join(s.keywords),
                s.top_buzz_title,
            ]
        )
    _style_header_row(ws2, [8, 16, 12, 12, 12, 12, 12, 18, 36, 44])

    # Sheet 3: 관심 키워드 추이
    ws3 = wb.create_sheet("관심키워드추이")
    ws3.append(["순위", "키워드그룹", "추세", "증감률(%)", "최신지수", "최근3일평균", "이전평균", "포함키워드", "블로그수", "뉴스수", "최신이슈"])
    for idx, w in enumerate(report.watchlist_trends, start=1):
        ws3.append(
            [
                idx,
                w.name,
                w.momentum,
                w.change_pct,
                w.latest_ratio,
                w.recent_avg,
                w.prev_avg,
                ", ".join(w.keywords),
                w.blog_total,
                w.news_total,
                w.top_buzz_title,
            ]
        )
    _style_header_row(ws3, [8, 20, 12, 12, 12, 12, 12, 34, 12, 12, 44])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TrendStorage:
    """트렌드 리포트 파일 저장소 (data/ 폴더)."""

    def __init__(self, output_dir: str | Path = "data") -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def save_report(self, report: TrendReport, formats: set[str] | None = None) -> dict[str, Path]:
        selected = formats or {"json", "csv", "xlsx", "txt"}
        stamp = report.report_date or "latest"
        saved: dict[str, Path] = {}

        if "json" in selected:
            p = self.output_dir / f"trend_report_{stamp}.json"
            p.write_text(
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            saved["json"] = p

        if "csv" in selected:
            p = self.output_dir / f"trend_summary_{stamp}.csv"
            p.write_bytes(report_to_csv_bytes(report))
            saved["csv"] = p

        if "xlsx" in selected:
            p = self.output_dir / f"trend_report_{stamp}.xlsx"
            p.write_bytes(report_to_xlsx_bytes(report))
            saved["xlsx"] = p

        if "txt" in selected:
            p = self.output_dir / f"trend_digest_{stamp}.txt"
            p.write_text(render_digest_text(report), encoding="utf-8")
            saved["txt"] = p

        return saved

    def list_report_files(self) -> list[Path]:
        files = sorted(self.output_dir.glob("trend_report_*.json"), reverse=True)
        return files

    def load_report(self, path: str | Path) -> TrendReport | None:
        p = Path(path)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return TrendReport.from_dict(data)
        except (OSError, ValueError, TypeError):
            return None

    def load_latest_report(self) -> TrendReport | None:
        files = self.list_report_files()
        if not files:
            return None
        return self.load_report(files[0])

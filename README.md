# 📊 소비자 검색 Trend 자동 수집 & 카카오톡 브리핑

최신 **대한민국 소비자 검색 트렌드**를 3가지 축으로 통합 분석하여 **내 카카오톡('나와의 채팅')**으로 브리핑하고, **Streamlit 웹 대시보드**와 **Excel / CSV / TXT / JSON 리포트**로 저장해 주는 자동화 도구입니다.

> `D:\Agent AI\News Scrab`의 NAVER API HUB 키와 카카오톡 OAuth 토큰(`.kakao_tokens.json`) 및 전송 구조를 그대로 연동하여 추가 설정 없이 바로 실행할 수 있습니다.

---

## 주요 기능

1. **🔥 실시간 급상승 검색어 (Google Trends KR + 네이버 블로그/뉴스 반응)**
   - Google Trends 대한민국 실시간 급상승 검색어, 대략적 검색량, 대표 뉴스 링크를 수집하고, 상위 키워드별 네이버 블로그·뉴스 소비자 언급량을 보강합니다.
2. **🛒 소비 분야별 검색 트렌드 (8대 소비 카테고리)**
   - 패션/의류, 화장품/뷰티, 디지털/가전, 식품/F&B, 생활/건강, 스포츠/레저, 가구/인테리어, 출산/육아 분야의 최근 검색 추세와 증감률(%)을 분석합니다.
   - 네이버 클라우드 플랫폼(NAVER API HUB)에서 **데이터랩(쇼핑인사이트)** API가 활성화되어 있으면 실제 쇼핑 클릭 지수를 조회하며, 미활성화 상태일 때는 **통합 검색어 트렌드 API**로 자동 전환해 공백 없이 동작합니다.
3. **🎯 관심 키워드·브랜드 검색 추이 비교 (네이버 데이터랩)**
   - `trend_config.json` 또는 웹 대시보드에서 내가 추적하고 싶은 키워드·브랜드 그룹을 자유롭게 추가/삭제하며 검색량 추이와 최신 이슈를 비교할 수 있습니다.
4. **💬 내 카카오톡('나와의 채팅') 자동 브리핑**
   - 기본값 `me`(나와의 채팅)로 200자 규격에 맞춘 깔끔한 요약 카드를 전송합니다. (`--kakao-mode friends` 또는 `both`도 지원, 리프레시 토큰 자동 갱신 포함)
5. **📈 Streamlit 인터랙티브 웹 대시보드 & 일일 자동 스케줄러**
   - 기간(7~90일)·기기(모바일/PC)·성별·연령대 필터와 시계열 차트, 원클릭 카톡 발송, Excel/CSV/TXT/JSON 다운로드를 제공합니다.

---

## 빠른 실행 가이드

### 1. Streamlit 웹 대시보드 열기 (추천)
- `run_dashboard.bat` 더블클릭 (브라우저에서 `http://127.0.0.1:8502` 자동 실행)
- 또는 터미널 실행:
  ```powershell
  .\.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.port 8502
  ```

### 2. CLI로 1회 수집 + 카카오톡 미리보기 (전송 전 확인)
```powershell
.\.venv\Scripts\python.exe trend_collector.py --once --dry-run-kakao
```

### 3. CLI로 1회 수집 + 내 카카오톡으로 즉시 발송
- `run_trend_once.bat` 더블클릭 또는:
  ```powershell
  .\.venv\Scripts\python.exe trend_collector.py --once
  ```

### 4. 매일 지정 시각(기본 00:00 / 밤 12시) 자동 실행 스케줄러
- `run_scheduler.bat` 더블클릭 또는:
  ```powershell
  .\.venv\Scripts\python.exe trend_collector.py --time 00:00
  ```

### 5. 관심 키워드·소비 분야·실행 시각 대화형 설정
```powershell
.\.venv\Scripts\python.exe trend_collector.py --setup
```

---

## 카카오톡 토큰 관리 (`News Scrab` 연동)

- `News Scrab`에서 토큰을 새로 발급받았다면 아래 명령으로 간편 동기화할 수 있습니다:
  ```powershell
  .\.venv\Scripts\python.exe kakao_auth.py --sync-news-scrab --test-me
  ```
- 직접 새 토큰을 발급받으려면:
  ```powershell
  .\.venv\Scripts\python.exe kakao_auth.py
  ```

---

## (선택) 네이버 쇼핑인사이트 실제 클릭 지수 활성화 방법

현재 `News Scrab`의 NAVER API HUB 키에는 **통합 검색어 트렌드 · 뉴스 · 블로그** API가 활성화되어 있어 즉시 동작합니다. 실제 네이버 쇼핑 클릭 지수까지 직접 조회하려면:
1. [네이버 클라우드 플랫폼(NCP) 콘솔](https://console.ncloud.com) → **AI·NAVER API (NAVER API HUB)** → 기존 Application 선택
2. **변경** → **데이터랩(쇼핑인사이트)** 체크 후 저장
3. 별도 코드 수정 없이 다음 실행부터 자동으로 쇼핑인사이트 공식 API로 전환됩니다.

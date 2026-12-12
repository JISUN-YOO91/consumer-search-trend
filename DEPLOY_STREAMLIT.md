# GitHub Public + Streamlit Community Cloud 배포 가이드

이 저장소는 **Public GitHub 저장소**에 올려도 안전하도록 `.gitignore`에서 `.env`, `.kakao_tokens.json`, `.venv/`, `data/`, `.streamlit/secrets.toml`을 모두 제외해 두었습니다.

---

## 1단계: GitHub Public 저장소 생성 및 푸시

1. [https://github.com/new](https://github.com/new) 에서 새 저장소 생성:
   - **Repository name**: `consumer-search-trend`
   - **Visibility**: **Public** 선택
   - *(README / .gitignore 추가 체크 없이 빈 저장소로 생성)*
2. 로컬 폴더(`D:\Agent AI\소비자 검색 Trend`)에서 푸시:
   ```powershell
   git push -u origin main
   ```

---

## 2단계: 붙여넣을 Secrets 확인

로컬 PowerShell에서 실행하면 Streamlit Cloud에 바로 붙여넣을 TOML 형식 Secrets가 출력됩니다:
```powershell
.\.venv\Scripts\python.exe print_secrets_guide.py
```

---

## 3단계: Streamlit Community Cloud 앱 배포

1. [https://share.streamlit.io](https://share.streamlit.io) 접속 → GitHub 로그인
2. **Create app** → **Deploy a public app from GitHub**
   - **Repository**: `JISUN-YOO91/consumer-search-trend`
   - **Branch**: `main`
   - **Main file path**: `streamlit_app.py`
3. **Advanced settings → Secrets**에 2단계에서 출력된 `[1]` 내용을 그대로 붙여넣고 **Deploy** 클릭!
   - `APP_PASSWORD`를 설정해 두면 Public 앱이라도 비밀번호를 아는 본인만 대시보드 접근 및 카카오톡 전송이 가능합니다.

---

## 4단계: (선택) PC 꺼져도 매일 밤 12시(00:00) 자동 카톡 발송 (GitHub Actions)

1. GitHub 저장소 → **Settings → Secrets and variables → Actions → New repository secret**
2. 아래 5개 Secret 등록:
   - `NAVER_CLIENT_ID`
   - `NAVER_CLIENT_SECRET`
   - `KAKAO_REST_API_KEY`
   - `KAKAO_CLIENT_SECRET`
   - `KAKAO_REFRESH_TOKEN`
3. **Actions** 탭 → **Daily Consumer Search Trend to KakaoTalk** → **Run workflow**로 1회 테스트!

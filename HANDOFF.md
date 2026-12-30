# Herdr Mod Kit 개발 인계 · v2.0.1

Mac과 Windows가 파일 탭과 주석 목록의 코드를 공유합니다. 같은 작업 공간의 문서 선택과 탭 이동은 `work/personal-files/document-drag.js`, 패널별 뷰와 주석 목록은 `document-view.js`에서 처리합니다. 패널 간 텍스트 초안은 임시 파일을 한 번 읽어 복원하고, 대상에서 복원을 확인한 후 원본 탭을 정리합니다. 탭 이동은 파일 저장을 대신하지 않습니다.

## v2.0.0

Windows x64와 macOS Apple Silicon에 Files 텍스트 편집기, 세션별 알림 정리, 탭과 폴더 재방문 개선을 함께 적용했습니다. [설치 파일과 사용법](README.md)은 두 플랫폼에 공통입니다.

문서 편집은 `work/personal-files/document-view.js`에서 시작합니다. 저장할 내용은 `bridge.py`를 통해 `file_host.py`로 전달합니다. 파일이 바뀌었거나 권한을 보존할 수 없으면 저장을 중단합니다. 작업 중인 초안은 창을 닫기 전에 저장하세요.

`.github/workflows/herdr-checks.yml`과 `work/kit-tools/ci.py`에서 플랫폼별 패키지와 UI, 설치·전송·파일 호스트 검사를 실행합니다. 설치기의 버전과 레이아웃 호환 목록은 `work/herdr-mod-kit/kit.py`에 있습니다. 개발용 ZIP의 `outputs/`에 포함된 설치 ZIP 두 개는 같은 폴더의 `SHA256SUMS`로 확인할 수 있습니다.

## v1.9.9

공개 v1.9.8 커밋 c1aa011에서 Windows와 Mac의 주석 기능을 다시 구현했습니다. 설치 버전은 1.9.9입니다. 같은 버전의 패키지를 구분할 때는 outputs/SHA256SUMS를 사용합니다.

PDF와 HTML의 **주석** 아래에 **주석 목록**, 경로 옵션, **CLI용 복사**가 표시됩니다. 좁은 창에서는 버튼이 다음 줄로 이동합니다. 주석 목록에서 **전체 삭제**를 누르면 현재 문서의 주석 개수를 확인한 뒤 삭제하거나 취소할 수 있습니다.

같은 경로에 다른 내용의 문서를 저장하면 다음에 변경을 확인할 때 해당 문서의 기존 주석이 지워집니다. 내용이 같으면 수정 시각이 달라져도 주석을 유지합니다. v1.9.8의 주석은 처음 확인한 원본에 연결하므로 필요한 메모는 파일을 교체하기 전에 복사해 두세요.

공용 뷰어 변경은 work/personal-files의 document-view.js와 document-annotations.js에 있습니다. bridge.py와 file_host.py가 문서 상태를 확인합니다. 파일 전송 재개 정보는 기존 형식을 유지합니다. 설치 후 사용자 지정 레이아웃과 기존 키 설정을 확인하세요.

## v1.9.8

Mac과 Windows의 PDF 스크롤바, 휠 입력 제한, 주석 목록과 편집 키, Files F2 이름 변경을 함께 반영했습니다. v1.9.7에서 사용하던 기능 선택과 레이아웃은 설치기가 이전합니다.

개발용 ZIP은 두 플랫폼의 소스와 빌드 도구, 테스트, 같은 버전의 Windows 및 Mac 설치 ZIP을 포함합니다. 설치 파일은 `outputs/`에서 찾을 수 있습니다. 빌드 및 설치는 [README](README.md)를 참고하세요.

## v1.9.7 · Files 폴더 작업

이 버전은 Windows x64와 macOS Apple Silicon에서 Files 폴더 이름 변경, 같은 머신 안에서의 이동, 확인 후 영구 삭제를 지원합니다. Mac 설치·다운로드 관련 변경과 설치 방법은 [README](README.md)에 있습니다.

## v1.9.6 동일 버전 업데이트 · Sheet 설치 호환성

첫 Sheet 호환 설치본에서는 오른쪽 상태 표시줄 아래에 기존 8px 여백이 남았고, 왼쪽 32px 푸터와 오른쪽 30px 표시줄의 위쪽 경계도 어긋났습니다. 이번 설치기는 기본 Sheet 레이아웃에서 오른쪽 줄을 창 맨 아래에 붙이고 두 줄의 높이를 맞춥니다. 수정과 Windows 화면 검증에 GPT-6.2 Sol / High를 권장했고 두 역할 모두 해당 설정으로 배정했습니다.

Windows Herdr 0.1.20에서 이전 v1.9.6 위에 재설치하고 1264×812 창을 캡처했습니다. 양쪽 윗선의 y 좌표는 확대 100%에서 780px, 125%에서 772px로 각각 일치했습니다. 사용자가 조정한 사이드바 폭 309px와 원본 `main.json`도 보존됐습니다. Windows 설치기 테스트 31건을 통과했습니다.

기존 v1.9.6 설치기는 기본 탭 모듈로 `tabs`만 인식했습니다. Sheet에서는 탭이 `sheet-tabs`, 창 헤더가 `sheet-pane`이고 하단에 상태 표시줄이 없습니다. Sheet 기본 파일은 그대로 두고 키트 레이아웃 사본에 선택한 탭·파일 기능과 하단바를 연결합니다. 기존 기본 레이아웃과 Sheet 기본 레이아웃의 재현용 파일은 `work/kit-tools/fixtures/`에 있습니다.

설치기 호환성 수정과 Windows 회귀 검증에는 GPT-6.2 Sol / High를 권장했고 두 역할 모두 해당 모델·effort로 배정했습니다.

Windows Herdr 0.1.20의 격리 프로필에서 이전 v1.9.6 ZIP의 `tabs_structure_changed`를 재현한 뒤 갱신된 ZIP으로 신규 설치, 재설치와 네 기능 진단을 통과했습니다. 같은 버전의 기존 설치에서 기본 레이아웃이 Sheet로 바뀐 경우도 검증했습니다. 두 탭, 좌우 분할, Files, 8px 창 간격, 사이드바 숨기기·복원, 하단 알림 3건을 실제 창에서 확인했습니다. Herdr 0.1.18에서도 이전 v1.9.6 위에 재설치해 사용자 지정 폭, 키 설정, 사용량 소스를 보존했습니다.

## v1.9.6 · Usage 표시 설정과 하단바

이 버전에서는 네 사용량 그룹의 표시 여부를 프로필별로 저장합니다. Antigravity의 Gemini 및 Claude & GPT는 같은 수집 결과를 사용합니다. Usage 구현과 Windows 회귀 검증에는 GPT-6.2 Sol / High를 권장했고 두 역할 모두 해당 설정으로 배정했습니다.

Windows Herdr 0.1.18에서 테스트용 사용량과 알림 3건을 넣은 격리 프로필로 확인했습니다. 888×700에서 앱 확대 100%일 때는 네 그룹을 표시하고, 125%일 때는 **Usage** 버튼을 표시합니다. 두 조건과 1040×700에서 버전 오른쪽의 종이 하단바 끝에 보였습니다. 430px 사용량 영역과 기존 28px 높이에서도 두 줄이 겹치지 않았습니다. 알림을 모두 읽으면 종의 숫자가 사라지고, 사용량을 모두 끈 뒤에는 **Usage sources**에서 한 항목만 다시 켤 수 있습니다. [하단바](docs/screenshots/usage-compact.png) · [표시 설정](docs/screenshots/usage-visibility.png)

Windows 설치기 회귀 테스트 27건을 통과했습니다. v1.9.5에서 v1.9.6으로 올린 뒤 재설치와 전체 기능 진단을 실행해 기존 키 설정, 사용량 머신과 사용자가 조정한 사이드바 폭이 보존되는지 확인했습니다.

## v1.9.5 · 기존 프로필의 편집기 파일 보존

기존 설치에서 `unexpected_file: mods\herdr-kit-version/gpui-kit.d.ts`가 표시되면 v1.9.5 ZIP을 새 폴더에 풀고 `Install-Windows.cmd`를 실행하세요. 설치기는 모드 폴더의 편집기용 파일을 그대로 보존합니다. 설치·진단 시 이 예외는 키트 모드의 최상위에 있는 일반 파일 `gpui-kit.d.ts`, `jsconfig.json`, `tsconfig.json`에 적용됩니다. 배포 ZIP과 실행 코드 검사는 기존 명세를 따릅니다. 설치기 수정과 회귀 검증에 GPT-6.2 Sol / High를 권장했고 구현 담당에 실제 적용했습니다.

Windows Herdr 0.1.18의 격리 프로필에서 v1.9.4 오류를 재현한 뒤 v1.9.5 업그레이드, 재설치와 전체 진단을 통과했습니다. 7개 모드에 있던 편집기 파일 14개의 내용과 사용자가 지정한 사이드바 폭이 보존됐고 버전 표시는 1.9.5로 바뀌었습니다. Windows 설치기 회귀 테스트 26건이 모두 통과했습니다.

## 2026-12-02 · v1.9.4 동일 버전 보안·성능 업데이트

실제 Windows Herdr 0.1.18의 별도 프로필에서 문서 ×, 탭 닫기, 앱 종료를 각각 시험했습니다. 재생 워커와 Chromium 등 추적 프로세스 13개가 세 경로 모두 첫 확인 시점에 종료됐습니다. 닫기 요청 뒤 관측 시간은 각각 0.2초, 0.2초, 0.4초였습니다. 재생을 유지하면서 버튼을 조작하고 주석을 저장한 뒤 문서를 다시 열어 메모 복원까지 확인했습니다.

- 설치·진단은 배포 명세와 해시, 파일 목록, 링크를 확인한 뒤 검증용 복사본을 실행합니다. 설치 중 파일이 변경되면 재검사하고 사용자 편집을 보존합니다. 기존 공식 v1.9.4 → 임시 수정 ZIP → 같은 버전 재설치 → 전체 진단을 통과했습니다. 네 기능의 선택, 기존 키·설정·사용량 소스와 사용자가 조정한 사이드바 폭이 보존됐습니다.
- PDFium은 Windows AppContainer에서 문서를 읽습니다. 일반 권한의 실제 데스크톱에서 첫 페이지를 열었고, 테스트에서는 이웃 비공개 파일 읽기·쓰기와 루프백 접속이 거부됐습니다. 2000×2500 렌더링 32회 동안 브로커 핸들 수는 8회 간격 네 번 모두 159개였습니다. 자식 워커를 포함한 전체 앱 메모리 수치는 별도로 측정해야 합니다.
- 원격 HTML의 외부 브라우저 미리보기는 스크립트를 차단하고 참조한 자원만 제공합니다. 유휴 서버는 45초 뒤 종료됩니다. Windows Herdr Core를 통한 같은 PC 측정에서 문서와 이미지 16개를 처음 읽는 중앙값은 2.612초(17회 호출)에서 0.302초(2회 호출)로 줄었습니다. 실제 SSH 회선에서의 지연은 별도입니다. Windows Files는 42개 경로를 PowerShell 2회로 조회했습니다. Spaces는 탭과 패인을 한 번에 대조하고 비활성 창의 갱신 간격을 3초로 늘렸습니다. 머신 등록을 바꾸려면 대상 정보를 확인하고 두 번 눌러야 합니다.
- Windows 로컬 다운로드와 Files 복사에서 원본의 출처 스트림을 보존합니다. Linux 덮어쓰기에서는 기존 소유자·그룹·접근 ACL을 확인하고, 오래된 전송 파일은 생성 기록과 파일 식별자가 일치할 때 정리합니다. 실제 WSL에서 다른 UID가 포함된 파일 ACL 보존을 확인했습니다.
- 주석 본문은 해당 문서에서 주석 모드를 열 때 공유 상태에서 로컬 프로필의 문서별 파일로 이전됩니다. 기본 복사에서는 전체 경로와 머신 이름을 생략합니다. 경로 포함을 선택한 HTML 주석은 선택 영역만 자른 PNG를 내보냅니다. 알림은 최근 30일·최대 100개 항목을 유지하고 토스트의 세션 이동 대상을 제한합니다.

Windows Files·문서·전송 테스트 88건 중 85건을 통과했고 플랫폼 조건 3건을 건너뛰었습니다. Windows 설치·진단 21건과 Node 회귀 스크립트 8개도 통과했습니다. 배포하는 Windows 설치 ZIP은 123개 항목이며 SHA-256은 `76b12d25c13a7da5df1bc0042a86628c42c7fa726d45107ce80c56f006acffc5`입니다.

이번 구현에서 HTML의 일시적인 IPC 오류 재시도와 응답 게시 코드는 Antigravity의 실제 Argon 모델로 작성했습니다. 복합 격리와 설치·진단 검토에는 GPT-6.2 Astra / Extra High를 권장했고, PDF·설치 및 HTML 담당에 실제 적용했습니다. 재현 가능한 회귀 확인은 GPT-6.2 Sol / High를 권장합니다. 이번 실앱 확인은 구현 담당과 현재 세션이 나눠 수행했습니다. 배포 검증은 GPT-6.2 Sol / High에 배정했습니다. 검증한 설치 ZIP을 v1.9.4로 배포하며 개발 인계 ZIP에도 동일한 설치 파일을 포함합니다.

## v1.9.4 · 문서 주석, HTML 재생과 알림

2026-12-02 동일 버전 갱신으로 키트 레이아웃의 Spaces 목록에 제목 우선 배치를 적용했습니다. 긴 이름은 텍스트 영역의 약 70%까지 쓰고, 저장소·브랜치 정보가 없으면 전체 폭을 사용합니다. 기존 v1.9.4 사용자는 새 설치 ZIP으로 같은 버전을 재설치할 수 있습니다. 이 패키징과 Windows 검증에는 GPT-6.2 Sol / High를 권장했고 실제로 해당 모델과 effort를 지정했습니다. [Spaces 화면](docs/screenshots/spaces-title-width.png)

PDF·HTML 주석은 페이지나 HTML 경로와 영역 비율을 머신·문서별로 저장합니다. 좌표와 수정 요청을 복사해 CLI로 전달할 수 있습니다. HTML 재생은 Windows Chrome 또는 Edge의 비공개 프로필과 상속된 파이프로 페이지를 조작합니다. 일반 미리보기와 재생의 스크립트 실행 정책은 다릅니다. 현재 Windows 0.1.18의 외부 작업표시줄 배지는 본체 API에서 지원하지 않습니다. 모드의 하단 버전 표시에서 미확인 알림 수와 목록을 확인할 수 있습니다.

복합 구현은 GPT-6.2 Astra / Extra High, 설치·테스트는 GPT-6.2 Sol / High를 권장합니다. 실제 구현은 Astra / Extra High, 패키징·Windows 검증은 Sol / High로 배정했습니다. Herdr 0.1.18의 격리 프로필에서 전체 기능을 선택해 v1.9.3 → v1.9.4 업그레이드와 재설치를 검증했습니다. 키, 설정, 원본 레이아웃, 기본 Agents 모드와 사용량 소스가 보존됐고 기능 진단을 통과했습니다.

Windows에서 Chrome 기본 경로와 Edge만 검색되는 환경 각각에서 메뉴 클릭, 스크롤 위치 유지, 창 크기 변경, 세션 종료를 확인했습니다. 실제 Herdr 창에서 열린 HTML 메뉴 위에 한글 메모를 저장하고, 재생으로 돌아와 메뉴 항목이 한 번 실행되는 것을 확인했습니다. PDF는 두 페이지에 따로 메모를 작성하고 다시 열어 확대했습니다. 알림 세 건에서 한 건을 확인하고 나머지를 일괄 읽음으로 처리했을 때 하단 숫자가 3 → 2 → 0으로 바뀌었습니다. [주석 입력](docs/screenshots/document-annotations.png) · [HTML 재생](docs/screenshots/html-play.png)

## v1.9.3 · Antigravity 사용량

2026-11-30에 이 PC의 Windows Herdr에 적용했습니다. 사용량 소스의 Antigravity 열에서 두 그룹을 조회할 머신을 고릅니다. 수집기는 그 머신의 `agy --print /usage`를 한 번 실행하고 Gemini와 Claude & GPT 각각의 5시간·주간 잔여율을 사용률로 변환합니다. 갱신 시각을 알 수 없으면 상세 창에서 `Reset unavailable`로 표시합니다. CLI 설치 또는 로그인이 필요한 머신은 상세 창에서 확인할 수 있습니다.

v1.9.3 동일 버전 갱신으로 하단바의 각 사용률 옆에 초기화까지 남은 시간을 표시합니다. 시각이 없으면 —, 초기화 시각이 지나 다음 조회를 기다리는 동안은 Due로 표시합니다. 기존 v1.9.3 ZIP을 설치한 Windows 프로필에 새 v1.9.3 ZIP을 재설치해 새 표시와 기존 설정 보존을 확인했습니다.

Windows에서 설치된 모드의 네이티브 진단과 실제 계정 조회를 확인했습니다. 별도 Windows 프로필에 실제 ZIP으로 v1.9.2에서 v1.9.3으로 업그레이드하고 재설치한 뒤 전체 기능 진단과 기존 키·설정·레이아웃·사용량 소스 보존을 확인했습니다. [상태 표시줄](docs/screenshots/antigravity-status-bar.png) · [상세 창](docs/screenshots/antigravity-usage.png). 이번 구현·검증·배포의 권장 모델은 GPT-6.1 Sol / High이며 실제 세션 설정은 확인하지 않았습니다.

## **v1.9.2** 변경 사항

업로드와 다운로드의 전송률과 막대가 같은 진행 데이터로 갱신됩니다. 폴더를 ZIP으로 만드는 단계는 전체 크기를 알 수 있을 때까지 처리한 용량을 표시합니다.

HTML과 HTM은 Edge가 탭의 크기에 맞춰 렌더링합니다. 미리보기에서 문서 폴더 아래의 CSS·이미지·글꼴을 읽고, HTML 저장과 창 크기 변경 시 화면을 갱신합니다. **Open in browser**는 링크나 폼을 사용하기 위한 동작입니다.

자동 미리보기는 스크립트 실행과 외부 네트워크 리소스를 차단합니다. 문서와 개별 리소스의 크기 제한은 4 MiB이며 캡처는 높이 12,000픽셀 또는 총 1,200만 픽셀까지입니다. 더 긴 문서는 브라우저에서 이어 볼 수 있습니다. 원격 파일의 브라우저 보기는 문서가 있는 머신에서 상대 경로 리소스를 읽을 수 있도록 로컬 연결을 15분간 유지합니다.

Windows Herdr 0.1.18에서 32 MiB 파일을 업로드하고 다운로드하면서 16 MiB 전송 시 양쪽 모두 50%와 절반 길이의 막대를 확인했습니다. 설치된 모드의 HTML 탭에서 별도 CSS·PNG와 파일 저장·창 크기 변경 결과를 확인했습니다. 같은 PC의 Herdr Core를 경유한 원격 경로에서도 CSS와 상대 경로 이미지를 렌더링했습니다. [전송 화면](docs/screenshots/transfer-progress.png) · [HTML 화면](docs/screenshots/html-browser-preview.png)

같은 Windows 창에서 원문 전환과 긴 페이지 끝까지의 휠 스크롤을 확인했습니다. v1.9.1에서 업그레이드 후 재설치했을 때 기존 단축키·설정·레이아웃·사용량 소스가 유지됐습니다. Windows 단위 테스트 92개 중 88개가 통과했고, 실행 조건에 해당하지 않는 4개는 건너뛰었습니다.

두 기능 구현과 Windows 설치본 회귀 검증의 권장 모델은 GPT-6.1 Sol / High입니다. 실제 모델 설정은 확인하지 않았습니다.

## **v1.9.1** 변경 사항

파일과 폴더 ZIP의 다운로드 이름이 겹치면 선택한 경로를 보존하고 덮어쓰기 또는 번호 사본 저장을 묻습니다. 사본 이름은 완성된 파일을 저장할 때 확정하므로 동시에 다운로드해도 기존 파일을 덮어쓰지 않습니다. 저장 위치를 고르는 중에 Herdr가 취소 신호를 보내면 그 작업이 띄운 PowerShell 저장 창을 닫습니다.

이 PC의 Windows Herdr 0.1.18에서 설치된 모드로 일반 파일의 덮어쓰기와 `(1)`, `(2)` 저장, 폴더 ZIP의 번호 사본과 내부 파일 내용을 확인했습니다. 대상 파일을 잠가 다운로드를 실패시킨 뒤 **Retry → 저장 창 열림 → Herdr의 Cancel → 다른 세션 선택** 순서로 확인했을 때 두 창이 모두 닫히기까지 0.31초가 걸렸습니다. 시험 내내 탐색기 프로세스와 작업 표시줄 창 핸들이 유지됐습니다. [다운로드 충돌 선택 창](docs/screenshots/download-conflict.png)

설치 ZIP으로 v1.9.0에서 업그레이드 후 재설치해 기존 단축키·설정·레이아웃·사용량 소스가 유지되는지 확인했습니다. Windows 단위 테스트 82개 중 79개가 통과했고, 실행 조건에 해당하지 않는 3개는 건너뛰었습니다.

사용자 요청에 따라 v1.9.0 다음 배포부터 마지막 버전 숫자를 1씩 올립니다. 다운로드 수정 및 Windows 배포 검증에는 GPT-6.1 Sol / High를 권장하며 실제 세션 설정은 확인하지 않았습니다.

## v1.9.0 다운로드 취소 재현 · 2026-11-26

이 PC의 Windows Herdr 0.1.18에서 설치된 모드를 별도 프로필로 열어 확인했습니다. Files에서 기존 파일과 같은 이름으로 저장하면 오류가 뜨고, Retry를 누르면 Windows 저장 창이 다시 열렸습니다. 이때 Herdr에 이전 오류와 Retry가 남았습니다. 테스트 창의 확대율을 바꿨다가 복원해 화면을 갱신하자 Cancel이 표시됐습니다.

Cancel을 누르면 Herdr에 `Cancelling…`이 표시되고 취소 신호 파일도 생겼습니다. 다른 Herdr 세션으로 전환한 뒤에도 같은 Windows 저장 창이 열려 있었고, 저장 창 자체에서 취소해야 닫혔습니다. 기존 대상 파일의 내용은 보존됐습니다. 검증 중 Windows 셸의 PID·프로세스 시작 시각·작업 표시줄 창 핸들이 유지됐고 Windows 응용 프로그램 로그의 탐색기 충돌·응답 없음 기록은 0건이었습니다. 사용자가 증상을 본 다른 PC의 상태는 미확인입니다.

이 재현 검증의 권장 모델은 GPT-6.1 Sol / High입니다. 두 창의 동작, 취소 신호, 셸 상태를 같은 시점에 대조하는 작업이며 실제 모델 설정은 확인하지 않았습니다.

## **v1.9.0** 변경 사항

- Files 첫 줄에는 제목, 둘째 줄 왼쪽에는 새 파일·새 폴더·새로고침 아이콘, 오른쪽에는 선택한 항목 이름이 표시됩니다. 파일을 선택하면 같은 폴더에, 선택이 없으면 루트에 생성합니다.
- HTML과 HTM을 문서 탭에서 미리 보고 **Source / Preview**로 전환합니다. Herdr의 기본 HTML 서식 뷰어에 본문을 전달하며 스크립트, CSS, 외부 이미지를 불러오지 않습니다. 이미지 대체 텍스트는 표시합니다.
- Windows Herdr 0.1.18에서 설치 ZIP으로 설치하고 네 기능 진단을 통과했습니다. 별도 프로필에서 v1.8.0 → v1.9.0 → 재설치까지 기존 키·레이아웃·설정·사용량 소스를 대조했습니다. Windows 단위 테스트 78개 중 75개가 통과했고 플랫폼 조건에 따른 3개는 건너뛰었습니다. 설치된 모드로 파일 선택, 새 파일 창, HTML 원문 전환을 확인한 [실제 화면](docs/screenshots/html-preview.png)을 동봉합니다.
- 작업별 권장 모델은 Files 도구 모음·HTML 미리보기 구현 및 설치 검증에 GPT-6.1 Sol / High입니다. 기존 경로에 기능을 추가하고 배포본의 동작을 반복 검증하는 작업입니다. 실제 세션 모델 설정은 확인하지 않았습니다.

## v1.8.0 변경 사항

- Files의 폴더·루트 메뉴에서 새 파일과 폴더를 만들거나 **Download as ZIP…**으로 폴더 전체를 내려받습니다. 새 항목이 기존 이름을 사용하는 경우 이름 입력창에서 다시 시도할 수 있습니다.
- 긴 전송의 이어받기 상태를 JSON 문자열로 전달해 Windows와 원격 파일시스템의 64비트 식별자 및 나노초 타임스탬프를 보존합니다.
- 고밀도 PDF에서 캐시 한도로 제거된 페이지를 같은 위치에서 다시 미리 읽는 반복을 차단했습니다.
- Windows Herdr 0.1.18 설치본에서 200쪽 문서를 약 83초 동안 탐색·확대해 앱 전용 메모리 최고 457.4 MiB, 마지막 385.5 MiB, 마지막 핸들 632개를 측정했습니다. 렌더 도우미의 32회 반복 시험은 18.12 MiB와 핸들 168개를 유지했습니다.
- Windows의 격리 프로필에서 v1.6.0과 v1.7.0 각각을 v1.8.0으로 업데이트한 뒤 재설치했습니다. 기존 단축키·설정·레이아웃·사용량 소스를 보존했고 설치 및 진단 CMD가 종료 코드 0을 반환했습니다. 실제 Herdr Core 왕복 검사는 5 MiB의 한글 파일과 빈 폴더를 ZIP에서 대조했습니다.
- v1.7.0 인계 ZIP의 SHA-256과 설치본 105개 파일을 스테이징 결과와 대조했습니다. 기존 Files 동작, 사용량 소스, 분할·독립 탭, PDF·Markdown·이미지 미리보기는 회귀 검사에 포함합니다.

## v1.7.0 변경 사항

보안·리소스·속도 점검에서 나온 수정을 반영했습니다. 항목별 내용과 측정값은 [v1.7.0에 적용한 변경](docs/changes-v1.7.0.md)에 있습니다.

- 전송은 4 MiB 조각을 4개씩 동시에 보냅니다. 긴 전송은 도우미를 여러 번 불러 이어 보내고, 작업 창에서 취소하거나 끊긴 곳부터 다시 시도할 수 있습니다. 서버에 올린 파일은 계정 기본 권한을 받습니다.
- PDF는 필요한 페이지를 한 번에 렌더링하고 두 쪽을 미리 읽습니다. 지나간 페이지를 기억하며, 실패한 페이지는 세 번만 다시 시도합니다.
- Files는 변경된 폴더만 다시 읽고, 숨겨진 동안에는 읽지 않습니다. 저장소 자체 설정에 filter가 있으면 Git 표시를 끄고 안내 줄을 보여 줍니다.
- 원격 도우미와 사용량 수집기를 `python -I`로 실행합니다.

v1.7.0의 측정값은 인계 당시의 Linux 결과입니다. Windows 확인 결과는 이 문서의 v1.8.0 항목을 참고하세요.

로컬 Windows 폴더 목록은 여전히 폴더마다 PowerShell을 한 번씩 띄웁니다. `git`은 이름으로 실행합니다.

## v1.6.0 변경 사항

- Files 헤더의 **Refresh** 또는 파일 목록의 `F5`로 현재 루트와 펼친 폴더를 다시 읽습니다. 한 번 클릭해 파일을 선택한 뒤 `Del`을 누르면 그 파일의 삭제 확인창이 열립니다. 더블클릭이나 `Enter`로 파일을 엽니다.
- 분할한 문서 창마다 파일 탭 줄이 있습니다. Files에서 연 파일은 마지막으로 작업한 창에 추가됩니다. 같은 작업 공간에서 같은 머신·경로의 파일을 다시 열면 기존 탭으로 이동합니다. 터미널만 있는 창에서 처음 파일을 열면 그 터미널 옆에 문서 창이 생깁니다. 파일 탭의 ×는 그 파일 하나를 닫습니다.
- 상단 **Layout**에서 활성 창을 좌우 또는 상하로 나눕니다. **Single pane view**로 현재 창을 크게 보고 **Restore split view**로 돌아갈 수 있습니다.
- 이름 변경, 삭제, 전송 오류 및 덮어쓰기 확인창은 취소·실행 버튼을 오른쪽 아래에 정렬합니다.

## v1.5.0 변경 사항

- 하단바 오른쪽에 설치된 모드 버전을 작게 표시합니다. 사용량 기능을 꺼도 다른 기능을 사용하는 기본 레이아웃에서 버전을 확인할 수 있습니다.
- Files에서 파일을 끄는 동안 포인터 옆에 파일명을 표시하고, 현재 드롭할 폴더나 루트 영역을 강조합니다.
- 사용량 팝업의 **Sources**에서 Codex와 Claude Code의 조회 머신을 따로 선택할 수 있습니다. 선택은 이 Herdr 프로필에 저장됩니다. 기존 설치의 공통 머신을 쓰려면 **Install default**를 선택하세요.

## 새 컴퓨터에서 시작

1. Windows x64에 Herdr 데스크톱, herdr-core, Python 3.10 이상(x64)을 준비합니다. Herdr를 한 번 열어 기본 레이아웃을 생성합니다. v1.9.4 설치 ZIP은 Herdr 데스크톱 0.1.18에서 검증했습니다. JavaScript 테스트에는 Node.js가 필요합니다. 검증한 버전은 24입니다.
2. `outputs/Herdr-Mod-Kit-Windows-x64-v1.9.4.zip`을 별도 폴더에 풀고 `Herdr-Mod-Kit/Install-Windows.cmd`를 실행합니다. 필요하면 Herdr의 **Settings → Look**에서 `herdr-mod-kit`을 선택합니다. 같은 폴더의 `Diagnose-Windows.cmd`가 기능별 검사 결과를 보여 줍니다.
3. 이 Windows PC에서는 사용량 대상을 `local`로 지정했습니다. 다른 PC에서 원격 서버 사용량이 필요하면 Herdr Machines에 연결한 머신 이름을 사용하세요. 최초 설치 기본값은 `local`이며 업데이트할 때는 기존 대상을 보존합니다.
4. 이 체크아웃의 변경을 Windows에서 실행하려면 저장소 루트에서 아래 명령을 사용합니다. 첫 줄은 설치에 필요한 모드 소스를 준비합니다. 마지막 줄은 실행 중인 Herdr와 설치 파일을 검사합니다.

```powershell
py -3 -X utf8 work/kit-tools/stage.py
py -3 -X utf8 work/herdr-mod-kit/kit.py install --usage-machine local --activate
py -3 -X utf8 work/herdr-mod-kit/kit.py diagnose
```

## Files 우클릭 메뉴

개발 원본과 이 PC의 설치본에는 파일 대상 메뉴 8개와 폴더·루트 붙여넣기가 있습니다. 단축키와 사용 화면은 [프로젝트 README](README.md)에 정리했습니다. 파일 메뉴 원본은 `work/personal-files/main.js`, 파일 작업은 `bridge.py`, 기능별 설치 변환은 `work/kit-tools/stage.py`입니다. 동봉된 설치 ZIP에는 우클릭 메뉴와 포인터 기준 PDF 확대·축소가 포함되어 있습니다.

같은 Windows 체크아웃에서 다른 PC로 개발을 이어가는 방법은 [WSL 원격 개발 안내](docs/remote-work.md)를 참고하세요. 설치 파일을 만들어 달라는 요청이 오면 새 설치본과 인계본을 검증하고, 그 시점에 소스·스크린샷·배포 파일을 함께 GitHub에 갱신합니다.

## 현재 배포에 들어간 기능

| 기능과 로그 | 포함된 동작 | 먼저 볼 원본 |
| --- | --- | --- |
| `usage` · `usage.jsonl` | 상태표시줄 오른쪽의 파란 Codex 막대, Claude 주황 계열 W와 Fable F 막대, 영어 초기화 시간. Fable 별도 한도가 있을 때 표시. Claude 요청 제한 시 이전 값을 유지하고 재조회 간격을 늘림 | `work/lab-usage/main.js`, `collect.py` |
| `transfer` · `transfer.jsonl` | 외부 파일을 Files로 드롭해 업로드, 우클릭 다운로드, Files 안에서 파일 하나를 폴더 행이나 루트 드롭 영역으로 이동. 이동 대상에 같은 이름이 있으면 둘 다 보존. Windows가 진행률 파일을 잠가도 전송을 계속함 | `work/personal-files/main.js`의 `renderMenu`, `rows`, `finishFileDrag`와 같은 폴더의 `bridge.py` |
| `pdf` · `pdf.jsonl` | PDF·텍스트를 탭 또는 좌우 분할로 열기, PDF 연속 세로 스크롤, 텍스트 선택·복사, 열린 파일 자동 갱신, Herdr에 전달된 파일 링크를 Ctrl+클릭으로 열기 | `work/personal-files/document-view.js`, `document-flow.js`, `document-drag.js`, `pdf-geometry.js`, `work/personal-terminal-links/link.js` |
| `tabs` · `tabs.jsonl` | 분할 창 제목을 탭 줄로 드래그해 독립 탭으로 이동. 배포 레이아웃에서 Ctrl+W로 활성 탭 닫기. 기존 키 설정을 발견하면 보존 | `work/personal-pane/main.js`, `work/personal-tabs/main.js`, `work/herdr-mod-kit/kit.py` |

폴더 간 드래그 이동은 같은 머신과 파일시스템의 개별 파일을 대상으로 합니다. 스캔된 PDF에는 선택할 텍스트 레이어가 없을 수 있습니다. Codex 자체 편집기가 숨긴 링크 대상은 Herdr까지 전달되지 않을 수 있어, 그 경우 터미널에 표시한 전체 `file:///…` 주소를 사용합니다. macOS는 PDFium 바이너리, 파일 열기, 드롭과 설치를 실제 Mac에서 검증한 뒤 진행할 항목입니다.

## 수정과 배포

GitHub README와 릴리스 본문의 버전 소제목은 `## **vX.Y.Z** 변경 사항` 형식으로 씁니다. `Requirements`에는 실행에 필요한 항목명과 확인된 요구 버전만 나열합니다. 기능 소개는 기능별 한 줄로 요약합니다.

- 기능은 위 표의 원본에서 수정합니다. `work/kit-tools/stage.py`가 원본을 배포용 모드 이름과 기능 선택 조건에 맞춰 변환합니다. Files 메뉴나 드래그 코드가 달라졌을 때 변환기가 알려 주는 코드 조각을 확인하세요. 변환 대상이 사라지면 빌드가 중단됩니다.
- 설치·레이아웃·키 설정·진단은 `work/herdr-mod-kit/kit.py`가 담당합니다. 공용 로그는 `common/kit_log.py`에 있습니다. 공용 전송·문서 도우미는 설치 ZIP의 `common/`에 한 번 묶고, 설치할 때 Herdr JS 로더가 요구하는 모드에 복사합니다.
- 기능을 수정한 뒤에는 작업 폴더에서 테스트하고, 사용자가 설치 파일 반영을 요청한 시점에만 배포본을 만듭니다. 이번 파일명은 v1.9.4이고 설치 기록과 진단에 표시되는 내부 버전은 1.9.4입니다. 기존 배포 이력은 `work/package-publish-notes.md`에 있습니다.

다음 명령은 개발 ZIP을 푼 루트에서 실행합니다. `py`가 없는 환경에서는 `py -3`을 `python`으로 바꿉니다.

```powershell
py -3 -X utf8 -m unittest discover -s work/personal-files -p "test_*.py"
py -3 -X utf8 -m unittest discover -s work/lab-usage -p "test_*.py"
node work/personal-files/test_ui.mjs
node work/personal-files/test_pdf_ui.mjs
node work/personal-files/test_flow.mjs
node work/personal-files/test_groups.mjs
node work/personal-tabs/test_layout.mjs
node work/lab-usage/test_sources.mjs
py -3 -X utf8 work/kit-tools/check-layout.py
py -3 -X utf8 -m unittest discover -s work/kit-tools -p "test_*.py"
```

개발 모드를 스테이징한 뒤 `py -3 -X utf8 work/kit-tools/check-file-actions.py`로 실제 변환된 도우미의 한글 파일 복사, 이름 충돌, 이동, 이름 변경과 삭제 확인을 검사합니다.

배포 요청을 받으면 아래 순서로 실행합니다. 첫 줄은 배포용 소스를 만들고 두 번째는 설치 ZIP을 만듭니다. 마지막 줄은 소스와 설치 ZIP을 담은 개발 인계본을 만듭니다.

```powershell
py -3 -X utf8 work/kit-tools/stage.py
py -3 -X utf8 work/kit-tools/release.py
py -3 -X utf8 work/kit-tools/handoff.py
```

### 설치 ZIP 검사

Linux에서는 설치 ZIP의 무결성과 플랫폼 공통 동작을 검사할 수 있습니다. 저장소 루트에서 다음 명령을 실행합니다. Windows 파일 잠금 테스트 3개는 Linux에서 자동으로 건너뜁니다. `Install-Windows.cmd`, Windows용 PDFium DLL과 Herdr의 네이티브 UI 검사는 Windows x64에서 실행합니다.

```sh
(cd outputs && sha256sum -c SHA256SUMS)
python3 -B -m unittest discover -s work/kit-tools
python3 -B -m unittest discover -s work/lab-usage
python3 -B work/kit-tools/check-layout.py
node work/personal-files/test_ui.mjs
node work/personal-files/test_pdf_ui.mjs
```

사진과 Markdown은 `pdf` 기능의 문서 뷰어를 공유합니다. 전송의 로컬·원격 파일 작업은 `work/personal-files/file_host.py`에 있습니다. Windows에서 `py -3 work/kit-tools/check-speed.py --folder-zip`으로 실제 Herdr Core를 통한 폴더 다운로드를 검사합니다. `check-speed.py 이전설치.zip`은 같은 Windows 데스크톱 세션에서 기존 버전과 현재 버전의 속도를 비교합니다. Herdr Core 경유 측정은 같은 PC를 사용합니다. 실제 Markdown·사진 화면과 측정값은 루트 README에 있습니다.

Windows x64 Herdr 0.1.17에서 v1.0(내부 1.3.0), v1.4.0, v1.5.0 설치본을 각각 v1.6.0으로 업데이트한 뒤 재설치했습니다. 세 경우 모두 기존 키 설정·레이아웃·사용량 조회 머신이 보존됐습니다. 이전 ZIP이 있는 경우 `py -3 work/kit-tools/check-upgrade.py 이전설치.zip 최신설치.zip`으로 격리된 프로필에서 재현할 수 있습니다. `py -3 work/kit-tools/check-resources.py`는 같은 Windows 프로세스에서 2000×2500 PDF 비트맵을 32회 새로 렌더링하고 전용 메모리와 핸들을 측정합니다.

사용량 수집기는 고정된 HTTPS 주소로 인증서와 호스트 이름을 검증하고 리디렉션을 거절합니다. 로컬 터미널에서 외부 파일 서버로 향하는 링크를 차단하고, 원격 다운로드에는 지원되는 Windows 볼륨에서 인터넷 보안 영역 표시를 붙입니다. 다운로드 후 자동 열기는 PDF, 일반 텍스트와 일부 이미지에 적용됩니다. PDF 캐시는 최근 10분간 사용한 항목을 보호하고, 오래된 항목을 페이지 이미지 256 MiB·원격 원본 512 MiB 목표에 맞춰 정리합니다. 실행 중 파일의 잠금을 해제할 수 없거나 로컬 수정과 충돌하면 설치기는 오류 경로를 알립니다.

아래 명령은 새 임시 프로필에서 실제 배포 파일을 검사합니다. 현재 사용 중인 레이아웃을 전환하지 않습니다.

```powershell
$qa = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path "$qa/profile/layouts" -Force | Out-Null
Copy-Item work/kit-tools/fixtures/main.json "$qa/profile/layouts/main.json"
Expand-Archive outputs/Herdr-Mod-Kit-Windows-x64-v1.9.4.zip "$qa/install"
py -3 -X utf8 "$qa/install/Herdr-Mod-Kit/kit.py" install --app-home "$qa/profile"
py -3 -X utf8 "$qa/install/Herdr-Mod-Kit/kit.py" diagnose --app-home "$qa/profile"
node work/kit-tools/check-tabs-and-links.cjs "$qa/profile"
```

연결된 Linux 머신에서도 확인하려면 같은 PowerShell 창에서 `py -3 -X utf8 work/kit-tools/verify.py "$qa/profile" --machine lab`을 실행합니다. 동봉한 시험용 PDF를 서버의 고유 임시 폴더에 올려 전송·이동·렌더링·갱신을 확인하고 원격 시험 파일을 정리합니다.

### Herdr 업데이트 뒤 문제가 생길 때

설치 ZIP을 푼 폴더에서 `py -3 -X utf8 kit.py diagnose --features transfer --verbose`처럼 한 기능부터 확인합니다. `transfer` 자리에 `usage`, `pdf`, `tabs`를 넣을 수 있습니다. 기본 로그 폴더는 `%USERPROFILE%\.config\herdr-app\data\herdr-mod-kit\logs`이며, `HERDR_APP_HOME`을 설정하면 그 폴더 아래의 `data/herdr-mod-kit/logs`를 봅니다. 설치·활성화는 `installer.jsonl`, 기능 오류는 위 표의 각 로그에서 찾습니다. `upstream_changed`는 설치 후 Herdr 기본 파일이 바뀌었다는 신호입니다. 실제 로드 오류와 비교해 충돌 지점을 찾으세요.

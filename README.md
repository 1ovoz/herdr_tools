# Herdr Tools

## v2.0.1 다운로드

| 다운로드 | 대상 | 압축을 푼 뒤 |
| --- | --- | --- |
| **[Mac 설치 ZIP](https://github.com/1ovoz/herdr_tools/raw/refs/heads/main/outputs/Herdr-Mod-Kit-macOS-arm64-v2.0.1.zip)** | Apple Silicon · arm64 | `Install-macOS.command` 실행 · [설치 안내](work/herdr-mod-kit/README-macOS.md) |
| **[Windows 설치 ZIP](https://github.com/1ovoz/herdr_tools/raw/refs/heads/main/outputs/Herdr-Mod-Kit-Windows-x64-v2.0.1.zip)** | Windows x64 | `Install-Windows.cmd` 실행 · [설치 안내](work/herdr-mod-kit/README.md) |
| **[개발용 ZIP](https://github.com/1ovoz/herdr_tools/raw/refs/heads/main/outputs/Herdr-Mod-Kit-Dev-v2.0.1.zip)** | Mac · Windows | 소스, 테스트, 빌드 도구와 설치 ZIP 두 개 포함 · [개발 안내](HANDOFF.md) |

[다운로드 파일의 SHA-256 확인](outputs/SHA256SUMS) · 기존 설치를 업데이트할 때는 새 폴더에 압축을 풀고 설치하세요.

Herdr에 파일 관리, 문서 뷰어, 분할 탭, 사용량 표시를 추가합니다.

## v2.0.1 변경 사항

- **Files**에서 파일을 더블클릭하면 같은 작업 공간의 문서 패널을 재사용합니다. 이미 열린 파일은 해당 탭으로 이동합니다.
- **파일 탭**을 탭 막대로 끌면 순서를 바꿀 수 있습니다. 같은 화면의 다른 문서 패널 가운데에 놓으면 합쳐지고, 가장자리에 놓으면 분할됩니다. 저장 전 텍스트도 함께 옮깁니다. 주석을 작성 중이면 먼저 저장하거나 취소하세요.
- **PDF·HTML 주석 목록**은 도구 모음 아래에서 열립니다. 항목이 많으면 목록 안에서 스크롤하세요.

## v2.0.0 변경 사항

- **텍스트 편집** · Files에서 기존 `.env`, `.env.*`, `.md`, `.markdown`, `.txt` 파일을 열고 **Save** 또는 Mac **⌘S**와 Windows **Ctrl+S**로 저장하세요. Markdown은 **Preview**에서 저장 전 내용을 확인할 수 있습니다.
- **저장 보호** · 현재 사용자 소유의 쓰기 가능한 UTF-8 일반 파일을 256 KiB까지 편집할 수 있습니다. 원본이 바뀌면 덮어쓰기를 멈추고 초안을 유지합니다. 자동 저장 기능은 없으므로 창을 닫기 전에 저장하세요.
- **알림** · 세션에 들어가면 그 세션의 기존 알림과 미확인 표시가 사라집니다. 다른 세션의 알림은 남습니다.
- **탭과 Files** · 최근에 방문한 폴더를 먼저 보여 주고 목록이 갱신되면 파일 작업을 허용합니다. 탭을 옮긴 뒤 이전 폴더의 불필요한 조회를 줄였습니다.
- **Windows 전송** · 정상적인 업로드를 파일 교체로 잘못 판단하던 문제를 수정했습니다.

## v1.9.9 변경 사항

PDF와 HTML의 **주석** 아래에 **주석 목록**, 경로 옵션, **CLI용 복사**가 표시됩니다. 좁은 창에서는 버튼이 다음 줄로 이동합니다. 주석 목록에서 **전체 삭제**를 누르면 현재 문서의 주석 개수를 확인한 뒤 삭제하거나 취소할 수 있습니다.

같은 경로에 다른 내용의 문서를 저장하면 다음에 변경을 확인할 때 해당 문서의 기존 주석이 지워집니다. 내용이 같으면 수정 시각이 달라져도 주석을 유지합니다. v1.9.8의 주석은 처음 확인한 원본에 연결하므로 필요한 메모는 파일을 교체하기 전에 복사해 두세요.

숨긴 창에서는 문서 변경 확인을 멈춥니다. 원격 문서는 선택한 머신에서 내용을 비교합니다. 기존 ZIP을 Windows 보안이 격리한 경우 복원하거나 예외로 등록하지 마세요.

## v1.9.8 변경 사항

- PDF 오른쪽 스크롤바를 클릭하거나 손잡이를 끌어 이동할 수 있습니다. 연속 휠 입력으로 페이지가 과도하게 튀는 현상을 줄였습니다.
- PDF와 HTML에서 **주석 → 주석 목록**을 열어 저장한 주석으로 이동하거나 삭제할 수 있습니다. **+ 추가**를 누른 뒤 영역을 드래그하세요. Enter로 저장하고 Shift+Enter로 줄을 바꿉니다.
- Files에서 파일을 한 번 클릭하고 F2를 누르면 이름 변경 창이 열립니다.

## v1.9.7 · Files 폴더 작업

Windows와 Mac에서 폴더를 우클릭해 **Rename…**으로 이름을 바꿀 수 있습니다. 폴더 전체를 옮기려면 **Cut**을 누른 뒤 같은 머신의 대상 폴더에서 **Paste**를 선택하세요. **Delete Permanently…**를 확인하면 하위 파일까지 삭제됩니다.

Mac에서는 Finder가 만든 파일이 있어도 재설치할 수 있습니다. 원격 다운로드를 취소하는 동안 응답을 기다리는 시간을 줄였고, 폴더 ZIP을 만들 때 남은 디스크 공간을 확인합니다.

## macOS Apple Silicon 설치

Mac용 ZIP의 SHA-256을 확인하고 새 폴더에 압축을 푼 뒤 `Install-macOS.command`를 실행하세요. 설치에는 Python 3.9 이상이 필요합니다.

소스에서 빌드하려면 Xcode Command Line Tools를 설치한 뒤 다음 명령을 실행하세요.

```sh
dev_dir="$(mktemp -d)"
python3 -B work/kit-tools/stage.py --macos-dir "$dev_dir/Herdr-Mod-Kit"
```

## v1.9.6 설치기 업데이트 · Sheet 레이아웃

설치 중 `tabs_structure_changed: default layout needs one Tabs block`이 표시됐다면 맨 위에서 **Windows 설치 ZIP**을 다시 받아 새 폴더에 풀고 `Install-Windows.cmd`를 실행하세요. 설치기가 기존 기본 레이아웃과 Sheet 레이아웃을 인식해 별도의 `herdr-mod-kit` 레이아웃을 만듭니다. 기본 `main.json`은 그대로 사용할 수 있습니다. [Sheet 설치 화면](docs/screenshots/sheet-layout.png)

Sheet에서 왼쪽 머신 선택 줄과 오른쪽 Usage·알림 줄 사이에 단차가 보이는 경우에도 같은 ZIP으로 재설치하세요. 기본 설정에서는 두 줄이 모두 창 하단에 맞닿고 높이는 32px입니다.

## v1.9.6 · Usage 표시 설정

하단 사용량을 누르고 **Sources**에서 Codex, Claude Code, Antigravity Gemini, Antigravity Claude & GPT를 각각 켜거나 끌 수 있습니다. 선택은 앱을 다시 열어도 유지됩니다. 끈 서비스의 사용량 조회는 멈추며, Antigravity는 두 그룹 중 하나라도 켜져 있으면 한 번에 조회합니다.

공간이 좁아지면 막대가 먼저 줄어들고, 숫자까지 담기 어려우면 **Usage** 버튼으로 상세 창을 열 수 있습니다. 모두 껐을 때는 하단에 **Usage sources**가 남아 다시 켤 수 있습니다.

하단바 오른쪽 끝의 종을 누르면 알림 목록이 열립니다. 미확인 알림 수는 종 오른쪽 위에 표시되고, 버전은 종 왼쪽에 표시됩니다.

![사용량과 버전 오른쪽에 미확인 알림 3건을 표시하는 하단바](docs/screenshots/usage-compact.png)

[네 그룹의 표시 설정 화면](docs/screenshots/usage-visibility.png)

## v1.9.5 · Windows 설치 오류 수정

기존 설치에서 `unexpected_file: mods\herdr-kit-version/gpui-kit.d.ts`가 표시되면 v1.9.5 ZIP을 새 폴더에 풀고 `Install-Windows.cmd`를 실행하세요. 설치기는 모드 폴더의 편집기용 파일을 그대로 보존합니다.

## v1.9.4 동일 버전 업데이트

**CLI용 복사**는 기본적으로 문서 이름, 선택 영역, 수정 요청과 선택한 PDF 문구를 복사합니다. 문서의 전체 경로와 머신 이름이 필요하면 **경로 제외**를 눌러 **경로 포함**으로 바꾸세요. HTML에서는 이때 선택한 부분만 자른 PNG의 로컬 경로도 복사됩니다. 이미지가 캐시에서 지워졌으면 텍스트와 영역 좌표를 사용할 수 있습니다.

주석은 문서별로 이 PC의 Herdr 프로필에 저장되고 직접 삭제할 때까지 유지됩니다. [다시 연 HTML 주석 화면](docs/screenshots/annotation-reopened.png) 기존 문서의 주석은 해당 문서에서 주석 모드를 처음 열 때 이전됩니다. 미확인 알림은 최근 30일, 최대 100개 항목까지 보관합니다. 원격 HTML을 기본 브라우저로 열면 스크립트가 차단됩니다. 메뉴와 버튼을 조작하려면 Herdr 탭 안에서 **재생**을 선택하세요.

## v1.9.4 · PDF와 HTML 주석

PDF나 HTML 문서 탭에서 **주석**을 누르고 수정할 영역을 드래그하세요. 파란 점선과 번호가 붙고 선택 영역 바로 아래에 수정 요청 입력창이 열립니다. 저장한 영역을 다시 누르면 내용을 편집하거나 삭제할 수 있습니다. 주석을 복사해 Codex나 Claude 입력창에 붙여넣으면 문서 이름, 영역과 요청을 함께 전달할 수 있습니다.

HTML의 **재생**을 누르면 Herdr 탭 안에서 메뉴와 버튼을 사용할 수 있습니다. 메뉴가 열린 상태에서 **주석**으로 전환해 그 위치를 표시할 수 있습니다. Windows에 설치된 Chrome을 우선 사용하고 Edge도 지원합니다. 외부 사이트 접속과 다운로드는 제한됩니다. [HTML 재생 화면](docs/screenshots/html-play.png)

![선택 영역 바로 아래에서 수정 요청을 입력하는 Herdr 화면](docs/screenshots/document-annotations.png)

**Spaces 목록**에서 긴 워크스페이스 이름은 텍스트 영역의 약 70%까지 표시됩니다. 짧은 이름 옆에는 저장소와 브랜치 정보가 남은 폭을 사용합니다. 같은 v1.9.4를 이미 설치했다면 새 ZIP으로 재설치하면 적용됩니다. [Spaces 표시 예시](docs/screenshots/spaces-title-width.png)

Agents 상태 그룹 사이에 구분선이 표시됩니다. 하단의 버전 표시를 클릭하면 미확인 알림을 읽을 수 있습니다. 세션을 확인하면 해당 세션의 알림 수가 줄어듭니다. 기본 Windows Herdr 0.1.18에서 숫자를 표시하는 위치는 앱 하단입니다.

## v1.9.3 · Antigravity 사용량

하단바에서 Gemini와 Claude & GPT 각각의 **5시간(5H)·주간(W) 사용률과 초기화까지 남은 시간**을 확인할 수 있습니다. Gemini 별과 Gemini·Claude 꽃게를 반씩 조합한 15px 아이콘을 누르면 상세 창이 열립니다. [실제 Usage 창](docs/screenshots/antigravity-usage.png)

![Antigravity 두 그룹을 표시하는 Herdr 하단바](docs/screenshots/antigravity-status-bar.png)

## **v1.9.2** 변경 사항

- **파일 전송** 중에는 업로드와 다운로드 창에서 전송량·퍼센트·진행 막대를 함께 볼 수 있습니다. [진행률 50% 화면](docs/screenshots/transfer-progress.png)
- **HTML 미리보기**는 Microsoft Edge로 CSS와 이미지를 그립니다. 파일을 저장하거나 탭 크기를 바꾸면 화면을 갱신합니다. **Source**는 원문을 보여 주고 **Open in browser**는 링크나 폼을 사용할 때 문서를 브라우저에서 엽니다.

![Herdr 탭에서 CSS 색상과 별도 PNG 차트를 표시한 HTML 문서](docs/screenshots/html-browser-preview.png)

## **v1.9.1** 변경 사항

- 파일·폴더 ZIP을 다운로드할 때 같은 이름이 있으면 **Yes, replace**로 덮어쓰거나 **No, keep both**로 `보고서 (1).pdf`, `보고서 (2).pdf`처럼 저장합니다.
- 저장 위치 창이 열린 동안 Herdr의 **Cancel**을 누르면 해당 창과 다운로드 작업이 함께 닫힙니다. 실패 후 **Retry**를 누르면 다시 열린 저장 창에서 바로 취소할 수 있습니다.

![같은 이름의 파일을 다운로드할 때 덮어쓰기, 번호 사본 저장, 취소를 고르는 창](docs/screenshots/download-conflict.png)

## **v1.9.0** 변경 사항

Files 제목 아래에 새 파일, 새 폴더, 새로고침 아이콘이 생겼습니다. 왼쪽에서 작업을 고르고 오른쪽에서 선택한 항목 이름을 확인하세요. 파일을 선택한 상태에서 새 항목을 만들면 같은 폴더에 생성됩니다.

v1.9.0에서 HTML 파일(`.html`, `.htm`)을 더블클릭해 기본 서식으로 읽고 **Source**와 **Preview** 사이를 전환하는 기능을 추가했습니다.

## Requirements

- Windows x64
- Herdr Desktop 0.1.17+
- herdr-core
- Python x64 3.10+

## 기능 소개

- **Files** — 파일·폴더 생성, 드래그 이동, 업로드·다운로드. 폴더 우클릭 → **Download as ZIP…**으로 폴더 전체를 저장합니다.
- **문서 뷰어** — PDF·HTML·Markdown·텍스트·PNG·JPEG를 탭에서 열고, PDF는 Ctrl+휠로 확대·축소합니다.
- **분할 탭** — 창마다 파일 탭을 따로 관리하고, 같은 파일을 다시 열면 기존 탭으로 이동합니다.
- **사용량** — 하단바에서 Codex·Claude Code·Antigravity 사용량을 확인하고, **Sources**에서 각각의 조회 머신을 선택합니다.

![Files 상단 왼쪽의 세 아이콘과 오른쪽의 선택한 파일명, HTML 미리보기](docs/screenshots/html-preview.png)

<details>
<summary>기능별 스크린샷</summary>

![Herdr Files 폴더 메뉴의 새 파일·폴더 생성과 ZIP 다운로드](docs/screenshots/folder-menu.png)

![왼쪽의 README.md와 오른쪽의 catalog.py가 각각 독립된 파일 탭 줄에 열린 화면](docs/screenshots/file-groups.png)

![상단 Layout 메뉴의 현재 창 확대와 좌우·상하 분할 선택지](docs/screenshots/layout-menu.png)

![NOTES.md에서 Del을 눌러 연 삭제 확인창과 오른쪽 아래의 취소·삭제 버튼](docs/screenshots/delete-confirmation.png)

![README.md에 대한 Files 메뉴와 단축키](docs/screenshots/files-menu.png)

![README.md 파일명과 강조된 docs 폴더](docs/screenshots/files-drag.png)

![왼쪽의 PDF 첫 페이지와 오른쪽의 Python 소스](docs/screenshots/pdf-split.png)

![Markdown 표와 PowerShell 코드 블록을 표시한 Herdr](docs/screenshots/markdown-preview.png)

![저장소의 pdf-split.png를 이미지 탭에서 열어 본 모습](docs/screenshots/image-preview.png)

![Codex와 Claude Code 각각의 조회 머신을 선택하는 Usage sources 팝업](docs/screenshots/usage-sources.png)

![Codex 주간 사용량과 Claude 로그인 상태가 표시된 실제 팝업](docs/screenshots/local-usage.png)

</details>

<details>
<summary>Files 단축키와 ZIP 다운로드 한도</summary>

| 작업 | 단축키 | 동작 |
| --- | --- | --- |
| 측면에서 열기 | `Ctrl+Enter` | 선택한 PDF나 텍스트를 오른쪽 분할에 엽니다. |
| 잘라내기 | `Ctrl+X` | 붙여넣을 때 파일을 이동합니다. |
| 복사 | `Ctrl+C` | 붙여넣을 때 파일 복사본을 만듭니다. |
| 다운로드… | — | Windows 저장 대화상자에서 이름과 위치를 고릅니다. |
| 경로 복사 | `Shift+Alt+C` | 선택한 파일이 있는 머신의 전체 경로를 복사합니다. |
| 상대 경로 복사 | `Ctrl+K` 다음 `Ctrl+Shift+C` | 현재 Files 루트 기준 경로를 복사합니다. |
| 이름 바꾸기… | `F2` | 새 이름을 입력합니다. 같은 이름이 있으면 기존 파일을 보존합니다. |
| 영구히 삭제 | `Del` | 대상 파일 경로를 확인하고 삭제 버튼을 눌러야 실행됩니다. |

폴더에 붙여넣기는 `Ctrl+V`, 새로고침은 `F5`입니다. ZIP은 빈 폴더를 포함하며 심볼릭 링크와 Windows 정션을 건너뜁니다. 한 ZIP에 최대 10만 항목, 경로명 합계 16 MiB까지 담을 수 있습니다.

</details>

<details>
<summary>속도와 리소스 측정값</summary>

Windows Herdr 0.1.18에서 설치 ZIP의 뷰어로 200쪽 PDF 전체를 넘긴 뒤 20쪽을 되돌아갔습니다. 100%와 125% 사이로 네 번 확대·축소하며 83초간 측정한 결과, 앱의 전용 메모리는 측정 시점 중 최고 457.4 MiB, 마지막 385.5 MiB였고 핸들은 최고 666개, 마지막 632개였습니다. 별도로 PDF 도우미에서 2000×2500 페이지를 32회 다시 렌더링했으며 8회 간격의 네 측정 모두 18.12 MiB와 핸들 168개였습니다.

v1.8.0은 글자가 많은 PDF에서 미리 읽은 쪽이 캐시 한도로 제거됐을 때 같은 위치에서 반복 렌더링하던 문제도 수정했습니다.

같은 Windows PC에서 4 MiB 파일을 세 번 전송한 중앙값을 비교했습니다.

| 전송 | v1.6.0 | v1.8.0 |
| --- | ---: | ---: |
| 로컬 업로드 / 다운로드 | 0.034초 / 0.028초 | 0.005초 / 0.010초 |
| Herdr Core 경유 업로드 / 다운로드 | 0.747초 / 0.625초 | 0.460초 / 0.330초 |
| Core 경유 전송 한 쌍의 호출 수 | 11회 | 5회 |

같은 조건에서 캐시를 비운 1800×2250 PDF 한 쪽의 렌더링 중앙값은 두 버전 모두 39ms였습니다.

이전 Windows x64 Herdr 0.1.17 시험에서는 v1.0과 v1.4.0에 같은 파일을 사용했습니다. 전송은 4 MiB 임의 데이터 3회 중앙값, PDF는 같은 1800×2250 페이지를 캐시 없이 렌더링한 8회 중앙값입니다.

| 작업 | v1.0 | v1.4.0 |
| --- | ---: | ---: |
| 로컬 업로드 / 다운로드 | 3.308초 / 3.033초 | 0.036초 / 0.030초 |
| 같은 PC의 Herdr Core 경유 업로드 / 다운로드 | 4.484초 / 4.140초 | 1.141초 / 0.966초 |
| 위 전송 한 쌍의 Core 호출 수 | 50회 | 11회 |
| PDF 한 페이지 렌더링 | 103ms | 43ms |

외부 SSH 회선 속도는 이 측정에서 제외했습니다. 2000×2500 PDF를 같은 Windows 프로세스에서 32회 렌더링한 별도 시험에서는 8회 간격의 네 측정 모두 전용 메모리 17.79 MiB와 핸들 168개였습니다.

</details>

[설치 및 진단 안내](work/herdr-mod-kit/README.md) · [소스 설치 및 개발 인계](HANDOFF.md) · [WSL 원격 작업](docs/remote-work.md) · [v1.7.0 변경 내역](docs/changes-v1.7.0.md)

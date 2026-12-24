# Herdr Mod Kit v1.9.9 · macOS Apple Silicon

Apple Silicon용 Herdr Desktop을 한 번 열어 기본 레이아웃을 생성하세요. 설치에는 Python 3.9 이상, Files 전송과 문서 기능에는 Herdr Core가 필요합니다.

공식 저장소에서 ZIP을 받은 뒤 아래 명령으로 SHA-256을 계산하고 저장소의 같은 파일명 옆 값과 대조하세요. 일치하면 새 폴더에 압축을 푸세요. 문서 처리기는 ad-hoc 서명을 사용하며 설치 진단에서 서명 무결성을 검사합니다. 이 배포본에는 Apple Developer ID 공증이 없습니다. [공식 체크섬](https://github.com/1ovoz/herdr_tools/blob/main/outputs/SHA256SUMS)

```sh
shasum -a 256 ~/Downloads/Herdr-Mod-Kit-macOS-arm64-v1.9.9.zip
```

터미널에서 **압축을 푼 폴더**로 이동해 설치기를 실행하세요. 다운로드 폴더에 압축을 풀었다면 다음 명령을 사용합니다.

```sh
cd ~/Downloads/Herdr-Mod-Kit && ./Install-macOS.command
```

- 설치 후 Herdr Settings → Look에서 `herdr-mod-kit`을 선택하세요. 열린 앱에 즉시 적용하려면 설치 명령에 `--activate`를 추가하세요.
- `Diagnose-macOS.command`로 설치 파일, Herdr 모드, 문서 렌더러를 검사합니다. 설치 디렉터리에서 `python3 -B kit.py install --help`로 기능 선택, 실행 파일 경로, 별도 프로필 옵션을 확인할 수 있습니다.
- 사용량 수집 대상은 처음에 로컬 Mac입니다. 하단의 Sources에서 조회 머신과 표시 그룹을 고릅니다. 로컬 로그인 파일이 없는 경우 Codex는 설치된 CLI에 주간 한도를 요청합니다. Claude Code는 최근 한 시간 안에 기록한 사용량을 표시합니다. 수치가 오래되었으면 Claude Code에서 `/usage`를 열어 갱신하세요.
- 저장 위치를 선택하는 다운로드와 파일 열기는 현재 Mac에서 처리합니다. Files에서 ⌘C·⌘V로 파일을 복사하고 붙여넣을 수 있습니다.
- Files에서 파일을 한 번 클릭하고 F2를 누르면 이름 변경 창이 열립니다. 키보드 설정에 따라 Fn+F2를 사용하세요.
- PDF 오른쪽 스크롤바를 클릭하거나 손잡이를 끌어 이동합니다.
- PDF와 HTML의 **주석** 아래에 **주석 목록**, 경로 옵션, **CLI용 복사**가 표시됩니다. 좁은 창에서는 버튼이 다음 줄로 이동합니다. 주석 목록에서 **전체 삭제**를 누르면 현재 문서의 주석 개수를 확인한 뒤 삭제하거나 취소할 수 있습니다.

- 같은 경로에 다른 내용의 문서를 저장하면 다음에 변경을 확인할 때 해당 문서의 기존 주석이 지워집니다. 내용이 같으면 수정 시각이 달라져도 주석을 유지합니다. v1.9.8의 주석은 처음 확인한 원본에 연결하므로 필요한 메모는 파일을 교체하기 전에 복사해 두세요.

- PDF 또는 HTML에서 **주석 → 주석 목록**을 열어 저장한 메모를 확인하고 삭제할 수 있습니다. 항목을 누르면 해당 위치로 이동합니다. **+ 추가**를 누른 뒤 문서에서 영역을 드래그하세요. Enter로 저장하고 Shift+Enter로 줄을 바꿉니다. Esc로 편집을 취소합니다.
- 폴더 우클릭 메뉴에서 **Rename…**으로 이름을 바꿉니다. 폴더를 옮기려면 **Cut**을 선택한 뒤 같은 머신의 대상 폴더에서 **Paste**를 선택하세요. **Delete Permanently…**를 확인하면 하위 항목도 함께 삭제됩니다.
- 문서 뷰어는 macOS의 PDFKit과 ImageIO를 사용합니다. 미리보기 한도는 PDF 512 MiB, 이미지 128 MiB입니다. HTML의 브라우저 미리보기·재생에는 Chrome 또는 Edge가 필요합니다. 탭 닫기는 ⌘W이며 기존 사용자 단축키를 우선합니다.
- 기본 레이아웃으로 돌아가려면 Settings → Look에서 기존 레이아웃을 선택하세요. 로그와 재설치 백업은 프로필의 `data/herdr-mod-kit/` 아래에 있습니다.

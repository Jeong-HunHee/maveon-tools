# codex-meter

Codex 데스크톱 앱(Windows)의 입력창 바로 위에 작은 표시줄을 띄워요.

![codex-meter 화면](screenshot.png)

- **이번 요청**: 방금 보낸 요청에 쓴 입력·출력 토큰과 예상 금액
- **대화 누적**: 이 대화 전체에서 쓴 양
- **5시간 한도 · 주간 한도**: 얼마나 썼는지와 언제 다시 채워지는지

금액은 OpenAI API 표준 단가로 바꿔 본 *참고용* 값이에요. 실제로 청구되는 돈이 아니에요.

내 컴퓨터의 `~/.codex` 폴더에 있는 사용 기록을 **읽기만** 해요. 인터넷으로 아무것도 보내지 않아요.

## 준비물

- Windows 10 또는 11
- Codex 데스크톱 앱
- [Python](https://www.python.org) 3.8 이상 (설치할 때 "Add python.exe to PATH"에 체크)

## 설치

1. 이 저장소 첫 화면에서 초록색 **Code** 버튼 → **Download ZIP**을 눌러 받고, 압축을 풀어요.
2. 압축을 푼 폴더에서 `codex\codex-meter` 폴더를 원하는 곳(예: `문서\codex-meter`)에 옮겨요.
3. 그 폴더의 빈 곳에서 Shift + 오른쪽 클릭 → **PowerShell 창 열기** 또는 **터미널에서 열기**를 누르고, 아래 한 줄을 붙여 넣어요.

   ```
   powershell -ExecutionPolicy Bypass -File .\build.ps1
   ```

4. `완료`가 나오면 같은 폴더에 생긴 `CodexMeter.exe`를 더블클릭해요.

Codex 창을 열면 입력창 위에 표시줄이 나타나요.

## 컴퓨터를 켤 때 자동으로 켜기

작업 표시줄 오른쪽 아래의 (i) 아이콘을 오른쪽 클릭 → **Windows 로그인 때 시작**을 눌러요. 한 번 더 누르면 꺼져요.

## 끄기 · 지우기

- 끄기: (i) 아이콘 오른쪽 클릭 → **표시창 종료**
- 지우기: 자동 시작을 끈 뒤 폴더를 통째로 지우면 돼요.

## 파일 설명

- `CodexMeter.cs` — 표시줄 창 (C#)
- `meter_data.py` — 사용 기록을 읽어 숫자를 계산하는 부분
- `build.ps1` — 위 두 파일로 `CodexMeter.exe`를 만들어 주는 스크립트

# maveon tools

[maveon](https://maveon.kr)에서 만든 AI 도구 모음이에요. 어떤 앱에서 쓰는지에 따라 폴더가 나뉘어 있어요.

| 폴더 | 누구를 위한 것 | 들어 있는 것 |
| --- | --- | --- |
| [`skills/`](skills/) | Claude와 Codex 둘 다 | [lecture-review](skills/lecture-review/) — 긴 강의 녹화를 복습 영상·강의 노트·실습 안내서(HTML·PDF)로 만들어요 |
| [`claude/`](claude/) | Claude Code 전용 | [token-meter](https://github.com/Jeong-HunHee/claude-token-meter) — 입력창 위에 토큰·금액과 5시간/주간 한도를 보여 줘요 |
| [`codex/`](codex/) | Codex 전용 | [codex-meter](codex/codex-meter/) — Codex 입력창 위에 사용량과 5시간/주간 한도를 보여 줘요 |

## Claude Code 플러그인 설치

Claude Code 입력창에 차례로 입력하세요.

```
/plugin marketplace add Jeong-HunHee/maveon-tools
/plugin install token-meter@maveon
```

설치한 뒤에는 앱을 다시 시작하세요. 자세한 내용은 [`claude/`](claude/)를 보세요.

## Codex 도구 설치

[`codex/codex-meter/`](codex/codex-meter/)에 순서대로 적어 두었어요.

## 예전 주소를 쓰던 분께

이 저장소의 예전 이름은 `maveon-plugins`였어요. 예전 주소도 자동으로 이쪽으로 연결되니 그대로 둬도 돼요.

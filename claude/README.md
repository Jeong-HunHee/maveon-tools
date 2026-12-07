# Claude Code 전용 도구

## 처음 한 번: 가게 추가하기

Claude Code 입력창에 입력하세요.

```
/plugin marketplace add Jeong-HunHee/maveon-tools
```

터미널에서는 이렇게 해도 돼요.

```
claude plugin marketplace add Jeong-HunHee/maveon-tools
```

## 플러그인 목록

| 이름 | 하는 일 | 설치 |
| --- | --- | --- |
| [token-meter](https://github.com/Jeong-HunHee/claude-token-meter) | 입력창 위에 토큰 사용량과 5시간/주간 한도를 보여 줘요 | `/plugin install token-meter@maveon` |

설치한 뒤에는 앱을 다시 시작하세요.

## 새 버전 받기

```
/plugin marketplace update maveon
```

## 가게 지우기

```
/plugin marketplace remove maveon
```

이 가게에서 설치한 플러그인도 함께 지워져요.

> 설치 목록 파일은 저장소 맨 위의 `.claude-plugin/marketplace.json`에 있어요. Claude Code가 그 자리에서 찾기 때문에 옮기지 않았어요.

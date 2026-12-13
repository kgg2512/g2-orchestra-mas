# 세 AI의 프로젝트 공유와 자동 검토

2026-10-17 공유 기억 재사용을 추가했다. [적용·검증 기록](../reports/shared-memory-reel-2026-10-17/APPLICATION.md)에 원본 릴스 분석과 Hindsight 비교가 있다. `shared_memory.py --project "프로젝트 이름" --query "핵심어"`는 기존 원장을 읽기 전용으로 검색하고 날짜·원기록 ID·검토 이유를 제한된 크기로 반환한다. 이미 검토한 기록도 검색하며 같은 프로젝트의 claim/rebuttal만 사용한다. 자동 검토 `review_queue.prompt`와 직접 Claude `build_prompt`가 이 결과를 입력에 포함한다. 모델이 없는 키워드 검색이며 Hindsight 설치나 자동 AI 회고를 뜻하지 않는다.

Discord 업무 팀과 회의 기록의 2026-10-13 적용은 [적용 기록](../reports/discord-ai-team-2026-10-13/APPLICATION.md)에 있다. `meeting_records.py`는 공급된 역할별 의견·반론·의장 결정·담당 작업을 검사하는 오프라인 보조 도구다. 기존 Graper TaskInbox/WriteController, 자동 검토 대기열과 Claude 실행기는 유지하며 새 봇·모델 호출·자동 공유를 시작하지 않는다. 예시 JSON은 실제 다중 모델 회의의 증거가 아니다.

Codex가 Claude에 직접 작업을 맡기는 방식은 [Claude 직접 위임 운영안](CLAUDE_ORCHESTRATION.md)에 있다. Dot의 Haiku 웹 검토를 실제 시행했고, CLI 호출은 인증 복구가 남아 있다. 기존 자동 검토 대기열과 별도로 필요할 때만 실행한다.

2026-10-01 사용자는 모든 프로젝트의 공유와 자동 검토를 승인했다. 이전의 context-link 한정 선택 공유 지침보다 이 승인이 우선한다.

## 현재 실행 방식

1. 기존 Context Link v1 서버는 같은 PC의 127.0.0.1:8765에서 공유 기록과 검토를 저장한다. 별도 서버 임대료는 없다.
2. snapshot_projects.py는 Documents/ChatGPT 아래 모든 로컬 프로젝트와 context-link의 Markdown 문서 경로, 크기, SHA-256을 수집한다. 새 프로젝트 폴더도 발견한다. 파일 변경을 업무 완료로 해석하지 않는다.
3. Codex heartbeat는 변경된 문서 목록을 MCP로 프로젝트별 기록에 공유하고 검토 대기열을 처리한다. 동일 해시의 목록은 중복 공유하지 않는다.
4. review_queue.py는 Claude Code CLI, Hermes CLI, Codex CLI를 실제 호출한다. 각 AI가 원기록과 근거 파일을 읽고 자신의 인증으로 submit_review를 저장한다. 조정 스크립트는 판정을 대신 쓰거나 직접 DB를 수정하지 않는다.
5. 검토는 adopt, adopt_modified, hold, reject로 남긴다. 결정을 코드에 적용하거나 외부에 게시하지 않는다.

이는 열린 세 Desktop 대화의 자동 병합이 아니다. Desktop에서 읽을 수 있는 공통 원장을 별도 CLI 검토 작업이 처리하는 시스템이다.

## 범위와 한계

- 모든 로컬 프로젝트가 대상이다. 현재 앱 등록 프로젝트 13개와 context-link가 있다. 다른 경로의 앱 등록 프로젝트는 extra-projects.json에 실제 label/path를 추가할 수 있다.
- 자동 발견은 깊이 4 이내, 2 MB 이하의 Markdown 문서에 한한다. 프로젝트 루트 경로도 공유하므로 필요하면 다른 근거 파일을 직접 확인할 수 있다. 전체 소스와 PDF/영상의 내용, 모든 대화가 자동 수집되는 것은 아니다.
- 자격 증명, 토큰, 전체 대화, 메모리 저장소, 백업, 기록 export, 실행 로그는 자동 공유하지 않는다.
- 클라우드 ‘영상’ 프로젝트의 최근 완료 답변은 read_thread로 읽어 cloud/영상/SHARED_CONTEXT.md에 발췌했다. 원본 영상_프로젝트.md는 회수하지 못했다. 영상 내용이 재검증됐다고 주장하지 않는다.
- 앱과 PC가 실행되어 있어야 heartbeat와 로컬 서버가 작업한다. 실제 모델 호출은 계정 한도 또는 공급자 요금에 영향을 줄 수 있다. 임대료가 없다고 AI 사용이 무제한인 것은 아니다.
- 원래 두 역할만 지원하는 relay.py는 끈 상태로 보존한다. 새 자동 검토는 그 릴레이를 사용하지 않는다. 기존 Context Link v2 작업도 수정하지 않는다.

## 실행과 증거

```powershell
C:\Python314\python.exe collaboration\snapshot_projects.py --write
C:\Python314\python.exe collaboration\review_queue.py --actor claude --project context-link --inspect
C:\Python314\python.exe collaboration\review_queue.py --actor hermes --project context-link --limit 3
C:\Python314\python.exe collaboration\review_queue.py --actor codex --limit 3
```

runs/<UTC 시각>-<actor>/receipt.json에 시작 기록 ID, 실제 프로세스 종료 코드, DB에서 확인한 저장·미완료 목록을 남긴다. 출력과 오류는 같은 실행 폴더에 보존한다. 각 역할의 중복 실행을 잠금 파일로 막는다. 실패한 동일 묶음은 24시간 동안 자동 재호출하지 않는다. 재시도 전에 원인을 확인한다.

자동 검토는 기록만 추가하므로 검토 결과로 다시 검토 작업을 무한 생성하지 않는다. 근거 부족의 hold도 검토 완료이며, 결함 수정 완료와 다르다.

## 서버 중단 복구 (2026-10-01)

Windows의 기존 `Context Link` 예약 작업은 이제 `C:\Python314\pythonw.exe`로 `server_watchdog.py`를 실행한다. 사용자 로그온과 무기한 1분 간격 트리거를 사용한다. 서버가 정상 응답하면 새 프로세스를 만들지 않는다. 연결 거부가 확인됐을 때만 서버를 다시 실행한다.

서버와 실행 감독 프로세스는 부모 콘솔을 상속하지 않는다. 실패 재시작 설정에만 의존했던 기존 실행 방식 대신, 매번 실제 HTTP 상태를 검사한다. 동시 실행 잠금과 최대 15분의 실패 재시도 간격을 사용한다. 응답 지연, 다른 포트 수신 프로그램, 기록 무결성 실패는 강제 종료하지 않고 실패 상태로 남긴다.

상태는 `runs/server-watchdog/status.json`, 서버 PID와 종료 코드는 `runner-state.json`, 시작·종료 사건은 `events-*.jsonl`, 서버 출력은 `server-*.log`에 저장한다. 이 파일에 자격 증명이나 대화를 기록하지 않는다. 설치 전 예약 작업 XML은 `runs/server-watchdog-install-*/original.xml`에 보존한다. 복구는 사용자 로그인 상태에서 동작하며 PC 전원 종료 중에는 실행되지 않는다.

`test_server_watchdog.py`는 운영 DB를 사용하지 않는 별도 포트에서 종료·재기동·중복 방지·무결성 실패 시 보존을 검증한다. `verify_scheduled_recovery.py`는 같은 방식의 임시 Windows 작업으로, 작업 종료 뒤 서버 생존과 시간 트리거에 의한 자동 복구를 검증하고 시험 작업을 제거한다.


2026-10-14 Discord Alpha 수신·MCP event adapter 로컬 통합 및 남은 연결은 [변경 이력](../reports/discord-alpha-runtime-2026-10-14/CHANGELOG.md)에 있다. 기존 구현은 유지하며 실제 Alpha 왕복은 미검증이다.

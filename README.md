# G2 Orchestra — MAS 워커 자동복구 스냅샷

KAIST PMBA **BIZ.69911(LA) 「MAS 구현 - 학생 결과보고」** 제출물입니다.
운영자 3명이 쓰는 멀티에이전트 시스템(G2 Orchestra) 가운데 **실행 워커의 자동복구(워치독) 부분과 단위 테스트**를 발췌해 공개했습니다. 원본 저장소(`kgg2512/ai-connect`)의 검토 브랜치 `review/discord-worker-recovery-20261212`에서 가져왔습니다.

| 항목 | 내용 |
|---|---|
| 팀 | PMBA 강경구 · PMBA 송영재 · IMMS 정재호 |
| 시스템 | G2 Orchestra — 메인 오케스트레이터(Beta) + 실행 워커 4종(Alpha·Charlie·Delta·Echo) |
| 제출일 | 2026-12-13 |
| 시연 영상 | [`G2_Orchestra_MAS_Demo.mp4`](G2_Orchestra_MAS_Demo.mp4) (36초 · 1920×1080 · 사무실에서 지시를 나누고 서류를 주고받으며 장애를 함께 복구하는 5개 에이전트 캐릭터 3D 애니메이션, 공식 UI 아트 기반. 주고받는 서류는 실제 KAIST PMBA 논문 심사 승인면과 3개국 카로셀 기획·검수표, 모니터 화면은 실제 인스타그램 게시 실패→복구 화면으로 합성) |
| 구조도 | [`mas_architecture_v4.png`](mas_architecture_v4.png) |

## 1. 무엇을 고쳤나

2026-12-09 ~ 12-10, 수신기가 **약 19시간 무응답** 상태로 멈췄습니다. 원인은 봇이 보낸 메시지를 무시하고 소유자 전용 경로만 받아들이던 수신 구조였습니다. 이를 다음처럼 바꿨습니다.

- 워커를 **독립 봇 3개**(Alpha·Charlie·Delta)로 분리
- **자동복구 워치독**(`collaboration/discord-live-workers/independent_discord_watchdog.ps1`) 추가
  - 3초 주기로 워커 프로세스 생존·하트비트 확인
  - 하트비트 기준 일반 폴링 24초, 모델 호출 125초, 쿼터 대기 180초
  - 종료 대기 2.5초, 재시도 간격은 지수 백오프(최대 20초)
  - 3회 연속 실패 시 운영자 알림, 단일 인스턴스 뮤텍스, `operator-stop` 킬스위치

## 2. 검증 기록 (2026-12-12 ~ 12-13)

| 시험 | 조건 | 결과 |
|---|---|---|
| 워커 자동복구 | Alpha·Charlie·Delta 동시 강제 종료 | Alpha **6.40초** · Charlie **5.66초** · Delta **7.91초** 만에 재연결 |
| 단위 테스트 | 복구 패치 적용 후 워커 테스트 실행 | **33개 전건 통과** (12/13) |
| 카로셀 자동 QC | 3개국 7일치 126장 자동 빌드·검수 | **126/126 PASS**, 지적 16건 수정 후 재통과 |

## 3. 실제 운영 결과 (외부에서 바로 확인 가능)

같은 파이프라인으로 만든 안유진 × 보테가 베네타 카로셀을 3개국 계정에 게시하고 각 계정에 첫 댓글을 남겼습니다.

- 한국 [@glcinderellak](https://www.instagram.com/p/Dg325DiEjUG/)
- 일본 [@glcinderellaj](https://www.instagram.com/p/Dg306ESj7p1/)
- 태국 [@glcinderellat](https://www.instagram.com/share/_-S2YyjtX)

## 4. 저장소 구성

```
collaboration/
├─ discord-live-workers/          # 워커·워치독 본체
│  ├─ independent_discord_watchdog.ps1     # 자동복구 워치독 (핵심)
│  ├─ register_independent_watchdog_network.ps1
│  ├─ independent_discord_bots.py          # 워커 실행 진입점
│  ├─ peer_live.py / peer_discussion.py    # 워커 간 토론·보고 라우팅
│  └─ test_peer_discussion.py
├─ graper_runtime/                # 수신·이벤트 전달 경로
├─ server_watchdog.py             # 서버 측 워치독(초기 버전)
├─ shared_memory.py / meeting_records.py / review_queue.py
├─ test_*.py                      # 단위 테스트 15개 파일
└─ verify_*.py                    # 복구 시나리오 검증 스크립트
```

## 5. 실행 조건 (중요)

이 저장소는 **검토용 스냅샷**입니다. 실운영 워커는 Windows에서 Discord REST 폴링으로 돌아가며, 아래가 함께 있어야 실행됩니다.

- Windows + Python 3.14 (`pythonw.exe`), PowerShell 5+
- 원 프로젝트 전용 모듈(`beta_ping`, `discord_io`, `graper_credential_store`, `project_registry` 등)
- 운영자 측 Discord 봇 자격 증명(이 저장소에는 없음)

따라서 **이 저장소만 받아서는 전체 테스트를 실행할 수 없습니다.** 위 2절의 수치는 실제 가동 환경에서의 실행 기록입니다.

## 6. 민감정보 처리

공개 전에 아래를 제거했습니다.

- Discord 길드·채널·사용자 ID: 값끼리 대응을 유지한 합성 ID(`1000000000000000**`)로 치환
- 개인 PC 경로: 사용자 폴더명을 `<user>`로 치환
- 토큰·웹훅·비밀번호: 원본에 포함되어 있지 않으며, 재검사 결과 0건

## 7. 라이선스

과제 검토 목적의 공개입니다. 코드 저작권은 팀에 있습니다.

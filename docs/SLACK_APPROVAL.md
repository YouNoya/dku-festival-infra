# Slack 승인과 공개 S1

## 공개 S1 · 2026년 12월 13일부터

시험을 시작한 웹 세션에서는 승인만, 기존 관리자의 비공개 Slack에서는 승인 또는 거절이 가능하다. 둘 다 같은 회차·제안에 대한 **85초** 기한을 사용한다. 공개 사이트의 상태 저장소가 ETag 조건부 쓰기로 최초 결정만 확정한다. 먼저 처리된 결정이나 만료 후 요청을 서버가 거절한다. 기존 Slack 카드의 버튼 모양이 남아도 추가 실행 권한은 없다. 승인·회복 결과 알림은 별도 메시지로 전달한다.

- 시험 시작은 공개 S1 화면에서 한 번만 누른다. Slack에서는 ‘공개 S1’과 제안 ID 앞 8자리를 확인한다. 기본 VM의 반복 장애 승인 및 이전 통제 시험 카드와 구분한다.
- 기본 VM의 비특권 수신기는 공개 상태를 대기 중 약 9초, 시험 진행 중 약 1.5초 간격으로 확인한다. 네트워크 지연이 더해진다. 웹에서 먼저 결정되면 늦게 도착할 승인 카드를 생략할 수 있다. Slack이 끊겨도 웹은 독립적으로 작동한다.
- 공개 카드는 demo=3이다. 본인 확인 후 회차·제안·결정에 서명해 전송한다. 수신기에는 공개 시험 전용 파생 키만 추가하고 기존 시험 제어 키나 Docker 권한은 부여하지 않는다. 수신기의 SQLite 상태는 전달 이력이다. 실제 결정은 Vercel에서 읽고 시험 게이트웨이의 격리된 승인 기록, LangGraph, 시작 직전 재확인과 중복 방지를 거친다.
- 기존 Slack 설정과 공개 시험 실행기가 준비된 과제 PC에서 VPN 연결 후 배포된 웹·시험 코드에 맞춰 아래 명령을 사용한다. 첫 명령은 수신기를 재시작하므로 진행 중인 사건이 없을 때만 실행한다. 시험 기간을 연장하거나 제어 키를 교체하면 다시 연결한다. 이번 연결 시 수신기 조회 종료 설정은 2026-12-31 23:59:59 KST였다.

```powershell
python -B -X utf8 scripts/notice_slack_ops.py link-public
python -B -X utf8 scripts/notice_slack_ops.py status
```

[실측](../evidence/notice-service-vm/public-slack/162d8d6ddb09a6b2/observed.json) · [공개 시험](https://dku-festival-review-2026.vercel.app/demo/approval.html)

### 승인·거절 완료 카드

공개 시험의 결정은 제어 서버가 확정한 경로와 시각을 사용한다. 기본 감시기와 버튼 시험은 수신기의 결정 시각을 사용한다. Slack은 결정 후 같은 메시지의 승인·거절 버튼을 없애고 처리 결과, 웹 평가자 또는 Slack 관리자, 한국 시각 및 사건 번호를 표시한다. 승인 완료는 복구 성공과 별개다. 카드 편집 재시도는 결정을 다시 제출하거나 DB를 제어하지 않는다.

1. DKU Infra Guardian의 Bot Token Scopes에 `chat:write`를 추가하고 앱을 다시 설치한다. 비공개 채널의 앱 목록에 같은 앱을 추가한다. 채널을 공개하거나 사람을 추가할 필요가 없다.
2. VPN 연결 후 프로젝트 루트 PowerShell에서 `python -B -X utf8 scripts/notice_slack_ops.py configure-bot`을 실행한다. OAuth & Permissions의 Bot User OAuth Token만 숨김 입력한다. 회전형은 봇 갱신 토큰도 입력한다. 기존 Socket Mode 설정과 봇 갱신 파일은 별도로 유지한다.
3. `python -B -X utf8 scripts/notice_slack_ops.py status`에서 `bot_cards`로 설정 로드 여부를 확인한다. `test`로 DB 변경 없는 버튼 시험을 하고 Slack에서 결정한다. 같은 사건의 `card_edit`가 `updated`인지 확인한다. `interaction_only`는 봇의 메시지 번호가 없어 Slack에서 직접 누른 경우에만 편집할 수 있음을 뜻한다. `bot_error`가 `channel_not_found`라면 채널 입력창에서 앱 이름을 멘션 목록으로 선택하고 실제 앱을 초대했는지 확인한다. `failed`면 채널 참여와 앱 권한을 확인한다.
4. 새 카드의 [메시지 번호](https://docs.slack.dev/reference/methods/chat.postMessage/)를 보관해 웹 선승인도 [chat.update](https://docs.slack.dev/reference/methods/chat.update/)로 반영한다. 기존 웹훅 카드에는 메시지 번호가 없어 일괄 갱신하지 않는다. Slack에서 버튼을 눌렀을 때만 제공되는 [응답 주소](https://docs.slack.dev/interactivity/handling-user-interaction/)는 잠시 메모리에만 보관한다. 기존 카드에 버튼이 남아 있어도 이미 확정된 결정은 바뀌지 않는다.

### 공개 S1 알림을 읽는 방법

| 순서 | Slack에 전송할 근거 |
|---|---|
| 🔴 장애 감지 | 격리 VM에서 앱 200, 준비·목록 각각 연속 503 세 건과 DB 종료를 확인한다. 실제 로그 대조 건수도 표시한다. |
| 🟡 격리 DB 복구 승인 | 결정이 아직 열려 있을 때만 제안 ID와 마감을 표시한다. 웹에서 먼저 승인했다면 뒤늦게 버튼을 보내지 않는다. |
| 🔵 복구 승인 확인 | 서버가 확정한 승인 시각과 경로(웹 평가자 또는 Slack 관리자)를 읽는다. |
| 🟠 DB 시작 요청 | VM이 종료 상태를 확인하고 보호 조건이 있는 시작 절차를 호출하기 직전에 기록한 시각이다. |
| 🔵 시작 명령 성공 | 같은 컨테이너의 시작 명령이 성공을 반환한 시각이다. |
| 🟢 서비스 회복 확인 | 앱·준비·목록 3회 연속 200, DB healthy, 기존 상세 일치와 실행 횟수를 확인한다. 감지부터 회복까지는 같은 VM 시계로 계산한다. |

승인 시각은 공개 제어 서버, 시작·검증은 시험 VM의 한국 시각 기준이다. 요청과 성공 시각을 한 번에 보고해 알림 전송 때문에 DB 시작을 늦추지 않는다. Slack 도착 시각은 조회 주기와 전송 지연만큼 늦을 수 있다. 공개 S1은 WAL 복제를 검사하지 않는다.

수신기는 제안과 단계별로 전송 기록을 SQLite에 남긴다. 전송 실패 시 재시도 가능한 경우 최대 두 번 더 시도한다. 응답을 받기 전에 연결이 끊기면 채널에 중복 메시지가 전달될 수 있지만 승인과 실행의 중복 방지는 별도로 유지한다. 거절·만료·회복 미확인은 성공과 구분한다. `python -B -X utf8 scripts/notice_slack_ops.py status`에서 최근 일반 알림은 `public_alerts`, 버튼 카드는 `recent`로 확인한다. `sent`는 Slack 전송 성공을 뜻하며 휴대폰 수신 여부는 따로 확인한다.

[실제 전송 내역](../evidence/notice-service-vm/public-slack/c0277404a3eb3bb5/slack-messages.json) · [시험 VM 대조](../evidence/notice-service-vm/public-slack/c0277404a3eb3bb5/observed.json)

## 기본 VM의 Slack 승인

일반 관람객, 공개 S1 시연 참가자, Slack 운영자 권한은 서로 분리된다. 기본 감시기는 평소 승인 없이 처리 가능한 장애에 기존 정책을 사용한다. 반복 장애 중 안전 조건을 통과한 한 건에만 등록한 Slack 사용자가 개입할 수 있다.

| VM 관측 | 운영자에게 보이는 동작 |
|---|---|
| 처음 발생한 허용 범위 내 DB 장애 | 기존 자동 시작 및 회복 알림 |
| 최근 한 시간 이내 시작 이력이 있고 나머지 안전 조건은 모두 충족 | 90초 동안 **복구 승인** 또는 **거절**. 각각 확인창에서 다시 결정 |
| 점검, 불확실한 종료, 디스크 부족, 수신기 연결 실패 | 실행 보류. VPN에서 직접 점검 |
| 승인 대기 중 회복, 만료, 종료 건 변경, 감시기 재시작 | 이전 승인으로 실행하지 않음 |
| 승인 후 | 감시기가 같은 DB를 다시 확인하고 시작 시도 후 HTTP·상세·복제로 회복 확인 |

승인 시에도 자동 재시도 차단 외의 안전 검사를 유지한다. 최초 정상 기준과 종료의 간격은 45초 이내다. 대기 중 HTTP 표본을 계속 확인하며 최근 실패 근거가 끊기면 보류한다. 일반 자동 시작은 최근 한 시간 내 시작 시도가 없어야 한다. 별도로 명시적 Slack 승인 시작도 한 시간에 최대 한 건이다. 동일 종료 건과 사건의 선점은 두 경로가 공유한다. 거절하거나 만료된 제안은 다시 누를 수 없으며 현재 사건이 계속되면 수동 점검이 필요하다. 기존 메시지의 버튼은 남아 있어도 서버가 중복 요청을 거부한다.

## 사용과 점검

설정 후 휴대폰 Slack에서 결정할 때 PC와 VPN이 필요 없다. 아래 관리 명령에는 기존 VM 접속용 학교 VPN이 필요하다.

```powershell
python -B -X utf8 scripts/notice_slack_ops.py status
python -B -X utf8 scripts/notice_slack_ops.py test
python -B -X utf8 scripts/notice_slack_ops.py status
python -B -X utf8 scripts/notice_guardian_ops.py alerts
```

`test`는 비공개 채널로 **DB 변경 없음** 표시가 있는 5분짜리 카드 한 건을 보낸다. 앱에서 **시험 승인**을 누르고 확인창에서도 확정한다. `connected=true`는 Socket Mode 연결, `delivery=sent`는 카드 전송 수락, `decision=approved`와 `state=released`는 본인 결정과 그래프 재개를 뜻한다. `demo=1`이면 감시기가 이 결정을 가져갈 수 없다. 실제 사건은 `consumed` 이후에도 시작과 서비스 회복을 각각 감시 기록에서 확인한다.

- `python -B -X utf8 scripts/notice_slack_ops.py disable`은 승인 수신만 중지한다. 감시 및 기존 웹훅은 그대로 둔다. 재활성화는 `install`로 한다.
- [승인 수신기](../scripts/notice_slack_gate.py)는 별도 systemd 사용자로 실행한다. [Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/)로 외부에 접속하고 수신 HTTP 포트를 열지 않는다. 워크스페이스·앱·채널·본인 멤버 ID, 사건, 일회용 난수, 만료를 검증한다. Slack 표시 이름으로 권한을 부여하지 않는다.
- 승인 결정과 LangGraph 체크포인트는 VM 전용 SQLite에 저장한다. Slack 수신기에는 Docker 권한이 없다. [기본 감시기 연결](../scripts/notice_guardian_slack.py)은 로컬 소켓으로 결정만 가져오며 임의 명령이나 대상 이름을 받지 않는다. 기본 VM용 승인과 공개 S1은 서로 다른 사건으로 처리한다.
- 승인 수신기의 연결과 메시지 전송은 별개다. 전송 실패·연결 장애 시 자동 승인되지 않는다. VM 전체가 중단되면 Slack 경로도 동작하지 않는다.

## 재설치와 자격 증명

기존 기본 VM과 [개인 웹훅 설정](NOTICE_GUARDIAN.md)이 필요하다. 새 VM에서는 관리자가 검토한 [가상 환경 준비 파일](../deploy/prepare_notice_slack.py)을 해당 VM에 전달해 `sudo python3 -I -B prepare_notice_slack.py`로 한 번 실행한다. 이후 PC에서 실행한다.

```powershell
python -B -X utf8 scripts/notice_guardian_ops.py install
python -B -X utf8 scripts/notice_slack_ops.py install
python -B -X utf8 scripts/notice_slack_ops.py configure
python -B -X utf8 scripts/notice_slack_ops.py status
```

Slack 앱에서 Socket Mode와 Interactivity를 켜고 앱 수준 토큰에는 `connections:write`만 부여한다. 숨김 입력 순서는 채널의 브라우저 주소, 본인 멤버 ID, 앱 수준 Access Token, 필요한 경우 App ID다. 회전형이면 Refresh Token과 같은 앱의 Client ID, Client Secret을 이어 입력한다. 비밀값은 채팅·인수·Git에 넣지 않는다. 유출된 키는 폐기하고 재발급한다.

[Slack 토큰 회전](https://docs.slack.dev/authentication/using-token-rotation/)은 최초 설정 때 즉시 실행하고 이후 만료 예정 시각 1시간 전부터 갱신한다. 갱신 토큰은 일회용이다. 새 설정이 필요할 때 기존에 이미 교환한 원본을 재입력하지 않는다. 웹훅을 교체한 후에는 승인 서비스도 `install`로 다시 시작해 새 설정을 반영한다. VM의 `/etc/notice-guardian`, `/var/lib/notice-slack`, `/var/lib/notice-guardian`과 실행 중인 자격 증명은 제출·공유에서 제외한다.

## 2026년 12월 12일 검증 범위

[수신기 재시작 후 상태 원본](../evidence/notice-service-vm/slack-approval/20261212-2d69722a/status.json)에서 사건 2d69722a의 실제 Slack 시험 승인, LangGraph 재개, 최초 갱신 이후 재접속과 이력 보존을 확인했다. 이 카드는 실행 권한이 없다. 실장애에서 Slack 승인으로 DB를 시작한 결과나 12시간 이상 연속 갱신 실측은 아니다.

로컬 회귀 15개 모듈 111건이 통과했다. 기존 Windows 시험 중 별도 환경이 필요한 API 통합·S2 비교 모듈을 제외했다. 새 11건은 [시험 코드](../scripts/test_notice_slack.py)에서 잘못된 사용자·채널·워크스페이스·앱·난수, 재시작, 중복, 거절, 만료, 시험 분리, 회복, 위험 신호, 모의 명령 한 건, 토큰 교체를 검증했다. VM의 일회용 비특권 사용자로도 모의 승인과 중복 차단을 확인했다.

```powershell
python -B -X utf8 -m unittest discover -s scripts -p test_notice_slack.py -v
python -B -X utf8 -m unittest discover -s scripts -p test_notice_guardian.py -v
```

## 휴대폰으로 실제 격리 DB 복구 승인

별도 시험용 API·DB·복제본을 만들고 시험 DB를 한 번 중단한다. 기존 기본 서비스와 공개 S1은 계속 가동한다. Slack 수신기와 감시기를 최신 코드로 설치하고 수신기가 연결됐는지 먼저 확인한다.

```powershell
python -B -X utf8 scripts/notice_slack_ops.py status
python -B -u -X utf8 scripts/verify_guardian_slack.py --isolated --approval
```

`demo=2`인 **격리 DB 복구 승인** 카드에서 90초 안에 확인창까지 승인해야 한다. 이 승인은 해당 격리 DB에만 유효하다. 응답이 없거나 거절한 경우에도 시험용 125초 독립 보조 타이머가 있어 복구 출처를 구분해야 한다. SSH 연결이 끊겨도 VM에서 계속 실행되므로 같은 명령을 즉시 반복하지 않는다. 부가 옵션 없이 `--isolated`만 쓰면 종전의 자동 복구 시험이다.

[실측 결과와 승인 증빙](../evidence/notice-service-vm/guardian-slack-approval/notice-approve-22c56cebc44e/README.md) · 사건 34358339에서 등록된 사용자가 직접 승인했다. Docker 시작 1건, 타이머 개입 0건, 동일 승인 재조회는 consumed. 휴대폰에서 최종 결과까지 확인했다.


## 승인 카드 전송 실패 처리

실제 승인과 격리 DB 시험의 승인 기한은 최초 요청부터 90초, DB를 변경하지 않는 버튼 시험은 5분이다. 전송을 다시 시도해도 마감과 버튼의 사건 식별값은 같다. 통신 오류·HTTP 408·429·5xx 등 일시적 실패는 첫 전송 후 2초, 다음 실패 후 5초 이상 기다린다. 서버가 더 긴 대기 시간을 초 단위로 지정하면 그 값을 따른다. 최대 세 번 시도하며 다음 전송이 기한을 넘거나 HTTP 403처럼 재시도 대상이 아니면 즉시 중단한다.

- `notice_slack_ops.py status`에서 `attempts`는 전송을 시도하기 직전에 기록한 횟수다. 갱신 전 기록에는 0이 표시된다.
- `state=delivering`은 전송 중이며 `delivery=retrying`이면 재시도를 기다린다. `pending`과 `sent`가 함께 표시되면 Slack이 카드를 수락하고 운영자의 결정을 기다리는 상태다. 휴대폰에서 실제로 보았는지는 별도 확인한다.
- 응답 유실 시 같은 카드가 중복 표시될 수 있다. 같은 사건의 유효한 결정은 최초 한 번만 받는다. `interacted`는 전송 성공 응답보다 유효한 버튼 동작이 먼저 확인된 경우다.
- `delivery_failed`는 해당 요청이 종료됐다는 뜻이다. 감시기에서 `review`와 사유 `delivery_failed`를 확인한다. 같은 웹훅이 계속 실패하면 일반 알림도 도착하지 않을 수 있으므로 VPN에서 VM 기록을 확인한다. 이전 카드로 복구를 실행할 수 없다.

```powershell
python -B -X utf8 scripts/notice_slack_ops.py status
python -B -X utf8 scripts/notice_guardian_ops.py alerts
# 프로젝트의 LangGraph 의존성이 설치된 Python 환경에서 모의 검증
python -B -X utf8 -m unittest discover -s scripts -p test_notice_slack.py
```

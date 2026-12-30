# Goal 10 · 시험 출력, 품질 검사, 양산 자격

시험 출력은 수동으로 진행한 작업의 보고와 검수 기록을 관리한다. `var/trials/`의 기록·감사 이력과 증빙은 기존 디자인 요청, Registry, Queue와 Release 기록을 참조한다. 파일이 존재하거나 슬라이서 추정값이 있다는 이유로 출력 성공을 기록하지 않는다.

## 초안과 수동 승인

```sh
./factory trial create examples/trials/desk-pen-holder-v1.json --actor REVIEWER
./factory trial list
./factory trial show DESK-PEN-HOLDER-001-V1-TRIAL-01
```

이 초안은 A1-04와 A1 PLA 후보 3MF·프로파일 해시를 연결한다. 0.4 mm 노즐, PLA, 0.20 mm 레이어는 후보값이다. 실제 장착과 색상, 실제 출력 성공은 운영자가 별도로 보고한다. Z=2.2 mm 브리지, Floating vertical shell, 칸막이 접합부와 바닥 평탄도를 검사 항목에 반영한다.

이후 버전과 파일은 SHA-256으로 고정한다. `prepare`는 실제 장착 확인, 일치하는 Queue Job ID와 Print Release ID를 받아 `READY_FOR_REVIEW`로 기록한다. `approve`는 현재 Trial 검토 해시, 활성 디자인 승인 및 출력 인계 승인, 동일 후보의 Mac Studio GUI 통과와 기존 Queue의 모든 작업별 승인을 검증한다. 현재 후보의 플래그와 Queue 게이트는 그대로 적용된다. 승인 이후의 `start`는 동일 게이트와 실제 사용 3MF SHA-256을 다시 확인한다. 시작 및 종료는 운영자가 보고하며, 웹과 CLI에는 장비 전송 기능이 없다.

### CLI JSON 입력

`./factory trial ACTION TRIAL_ID FILE --actor USER`를 사용한다. 입력 JSON과 시험 사진은 작업공간의 로컬 경로에 둔다. `photo`는 추가로 `--image FILE`을 받는다.

| 동작 | JSON 필드 |
| --- | --- |
| `prepare` | `job_id`, `print_release_id`, `nozzle_mm`, `filament_type`, `filament_color`, `confirmed`, `evidence` |
| `approve` | `review_sha256` |
| `start` | `started_at`, `used_3mf_sha256`, `evidence` |
| `finish` | `ended_at`, `result` (SUCCESS 또는 FAILURE), 실제 `filament_g`, `evidence`, 실패 시 `failure` |
| `photo` | `role`, `captured_at`, `confirmed` |
| `qa-policy` | `tolerance_mm` (x, y, z, wall, flatness), `criteria` (fillet, divider_joint, layer_adhesion, bridge, overhang, surface, bed_marks), `required_photos` |
| `inspect` | `inspected_at`, `items` (위 모든 항목마다 `result`와 `value_mm` 또는 `measurement`) |
| `correction` | `kind` (DESIGN_CHANGE_REQUEST 또는 PROFILE_CHANGE_REQUEST), `cause`, `description` |
| `qualify` | 현재 `qa_sha256`, 별도 양산 승인 `evidence` |

시각은 시간대가 있는 ISO 8601 형식을 사용한다. 실제 종료와 시작의 차이로 출력 시간을 계산한다. 사진 역할은 `overall`, `front`, `side`, `top`, `bottom`, `defect`다. QA 정책은 전체 사진을 포함한 필수 사진, 치수별 허용 오차, 육안 검사 합격 기준을 운영자가 정한다. 수치 판정은 입력한 측정값과 허용 오차에 맞아야 한다. 사진은 Trial ID, 촬영 시각과 SHA-256에 결합하며 유효한 PNG/JPEG를 확인한다. 이미 알려진 렌더와 해시가 같은 파일은 거부한다. 사진 진위는 운영자가 확인한다.

출력 또는 QA 실패는 실패 원인에서 해시로 고정한 설계·프로파일 수정 요청에 연결한다. 승인된 파일이나 Registry를 수정하는 명령은 이 흐름에 포함되지 않는다. QA 통과 후 별도 양산 승인자가 현재 QA 해시와 근거를 승인해야 `PRODUCTION_QUALIFIED`를 기록한다. 이후 소스, 장비, 소재 또는 승인 근거가 달라지면 자격은 `STALE`이다.

## Mac 검토와 MakerWorld

[Mac 검토 웹](MAC-REVIEW.md)의 시험 출력·QA 탭을 사용한다. 운영 계정에 필요한 역할을 각각 설정한다. `trial`은 초안·장착·실제 출력 보고, `print`는 수동 출력 승인, `qa`는 사진·검사·수정 요청, `production`은 양산 승인을 담당한다. 읽기 권한만 있는 계정은 입력을 저장할 수 없다. CLI는 기존과 같이 운영자 셸에 한해 사용한다.

MakerWorld 초안의 로컬 설정 또는 웹 편집에 통과한 Trial의 `trial_id`를 입력하면 같은 디자인·SKU 및 최신 해시에 연결된 비공개 QA 증빙을 참조한다. 이 증빙과 게시용으로 명시 선택한 사진을 별도로 기록한다. 비공개 QA 증빙은 수동 업로드 ZIP에서 제외한다. 실제 출력 증빙 제출, 라이선스·공개 파일 선택과 별도 게시 승인은 기존 [Release 절차](RELEASES.md)를 따른다.

# 오프라인 프린터 레지스트리와 출력 대기열

`./factory`는 `printer`, `queue`, `gateway` 명령 그룹을 제공한다. Ubuntu에서 저장하는 단일 SQLite 파일은 `var/queue/factory.sqlite3`다. 장비, 소재, 작업, 승인, 예약 및 감사 테이블은 트랜잭션을 공유한다. WAL과 작업 요청·장비 식별자·예약 고유 제약을 사용한다. 실제 장비의 출력 전송은 비활성화돼 있다. 상태 관측은 별도 조회 경로로 연결된다.

## 레지스트리와 소재

| 명령 | 동작 |
| --- | --- |
| `./factory printer seed` | A1-01~07, P1S-01~02, P2S-01, X2D-01을 예제 출처로 등록한다. 이후 실행에서도 수동 변경을 보존한다. |
| `./factory printer list` | 로컬 등록 정보 목록을 읽는다. |
| `./factory printer show A1-01` | 해당 장비의 로컬 정보를 읽는다. |
| `./factory printer register FILE` | `printer_id`, `printer_model`과 확인된 필드를 JSON으로 등록한다. |
| `./factory printer update A1-01 FILE` | 확인된 수동 변경점만 담은 JSON을 적용한다. 장비 ID와 기종은 등록 시 고정된다. |
| `./factory printer verify A1-01 --actor USER` | 운영자가 점검한 로컬 기록에 수동 확인 시각을 남긴다. 남은 `UNKNOWN` 필드는 그대로 유지된다. |
| `./factory printer materials A1-01` | AMS 및 외부 스풀 기록을 읽는다. |
| `./factory printer materials A1-01 --record FILE --actor USER` | 파일로 장착 소재·잔량 관측을 기록한다. |
| `./factory printer match JOB_ID` | 현재 추천 및 장비별 거부 사유를 읽는다. 이 명령은 예약하지 않는다. |

시리얼 필드 `device_serial_ref`에는 대응표의 불투명한 `ref:...` 별칭을 지정한다. 등록·갱신 파일은 `var/` 아래에서 관리한다. `build_volume_mm`은 해당 기기·플레이트·노즐 조합의 확인된 XYZ 사용 가능 영역이다. `reserved_work_seconds`와 `utilization_ratio`는 확인된 예약 작업량과 가동률을 입력하는 선택 사항이다. 미확인 값은 `UNKNOWN`으로 둔다.

AMS는 `ams_attached=true`를 기록하고 `ams_slots`에 `{"ams_id":"AMS-1","slot_id":"01"}`과 같은 슬롯을 등록한다. 외부 스풀은 `ams_id=EXTERNAL`, `slot_id=SPOOL`을 쓴다. 소재 파일에는 이 두 위치 필드와 관측한 `filament_type`, `filament_brand`, `filament_color`, `filament_profile_id`, `estimated_remaining_g`, `remaining_is_verified`, `nozzle_compatibility`를 넣는다. `nozzle_compatibility`는 `diameter_mm`와 `material`을 가진 항목 배열이다.

## 대기열과 승인

| 명령 | 동작 |
| --- | --- |
| `./factory queue create FILE --idempotency-key KEY` | 목표 SKU, 버전, 수량, 요청 소재·색상·노즐·품질, 선택 대상 장비를 등록한다. 같은 키와 요청은 기존 작업을 반환하며, 같은 키에 변경된 요청 또는 다른 키의 동일 활성 요청은 거부한다. |
| `./factory queue list` | 로컬 작업을 조회한다. |
| `./factory queue show JOB_ID` | 작업과 내역에서 고정한 매니페스트·기종별 3MF 해시, 선택 대상과 추정치를 확인한다. |
| `./factory queue evaluate JOB_ID` | 원본·후보 해시, 기종·노즐·소재·색상·잔량·빌드 영역·연결·점유 및 승인 범위를 재검증하고 결과를 감사 이력에 남긴다. |
| `./factory queue cancel JOB_ID --actor USER` | 로컬 작업을 취소하고 예약이 있으면 해제한다. |
| `./factory queue approve JOB_ID GATE --printer ID --actor USER --role ROLE --evidence TEXT --ttl 900` | 해당 게이트의 근거를 확인하고 대상 장비에 한정한 승인 기록을 작성한다. |
| `./factory queue approve JOB_ID GATE --printer ID --actor USER --role ROLE --evidence TEXT --revoke` | 기존 승인을 철회하고 예약이 있으면 해제한다. |
| `./factory queue history JOB_ID` | 순번·시각·행위자·역할·승인 범위 및 변경 사유를 조회한다. |

[BASE 요청](../examples/print-queue/base.json), [WIDE 요청](../examples/print-queue/wide.json), [REINFORCED 요청](../examples/print-queue/reinforced.json)의 WHITE는 주문 색상이다. 장비를 지정하지 않으면 네 기종의 입력 SHA-256과 추정치를 후보별로 보유한다. 수량과 기종이 정해져야 단일 작업 시간·무게가 계산된다. 추천은 예상 완료 시간과 등록된 예약 작업량·가동률을 비교한다. 이미 점유된 프린터는 제외되며, 추천은 로컬 예약 또는 장비 배정을 생성하지 않는다.

| 게이트 | 역할과 확인 근거 |
| --- | --- |
| DESIGN_APPROVED | `designer` · 원본 설계 승인 |
| PROFILE_APPROVED | `profile_reviewer` · 정확한 프로파일 버전의 검증 및 승인 |
| ARTIFACT_VERIFIED | `qa` · 고정한 SHA-256과 G-code 3MF 내부 설정 |
| PRINTER_COMPATIBLE | `qa` · 정확한 기기, 노즐 및 출력 영역 |
| MATERIAL_CONFIRMED | `operator` · 장착된 슬롯·소재·색상과 검증된 잔량 |
| BED_READY_CONFIRMED | `operator` · 베드가 비어 있고 준비되었다는 명시적 운영자 확인 |
| OPERATOR_APPROVED | `operator` · 같은 범위에서 나머지 여섯 게이트 확인 |

승인은 작업, 아티팩트, 프로파일, 기기와 소재 관측에 묶인다. 재관측·변경·철회 또는 만료 이후에는 재검증이 필요하다. 같은 활성 승인의 재요청은 만료를 연장하지 않는다. CLI는 OS 접근 권한으로 실행되며 actor와 role은 기록용이다. 운영 전 인증된 사용자·역할과 연결해야 한다. 베드 확인은 운영자 기록으로만 받는다.

## Gateway

| 명령 | 동작 |
| --- | --- |
| `./factory gateway preflight` | 오프라인 설정, 로컬 저장소와 전송 비활성화 상태를 확인한다. |
| `./factory gateway status` | 연결 기능 및 외부 전송 상태를 읽는다. |
| `./factory gateway mock` | 임시 Mock DB에 합성 프린터·소재·승인을 구성하고 원자적 예약까지 실행한다. |

실제 장비의 출력, 일시정지, 취소, 온도 및 소재 변경 명령은 비활성화돼 있다. 대기열은 현재의 온라인 관측을 요구하며 만료·실패·충돌 상태를 차단한다. [읽기 전용 모니터링](PRINTER-MONITORING.md) 현재 후보 3MF에는 예측치와 해시 검증 근거만 연결되며 Goal 04의 `verified=false`, `approved=false` 및 `physical_print_verified=NO`가 유지된다. [Bambu 공식 지원 범위 조사](BAMBU-ACCESS.md)

# 시스템 아키텍처

```mermaid
flowchart LR
  Mac["MacBook · ChatGPT Work"] -->|DesignSubmission| Intake["Ubuntu · 인수 및 작업 대기열"]
  Intake --> CAD["CAD · Variation · Blender"]
  CAD -->|RenderRequest| GPU["Kubernetes · wrk03 CUDA"]
  GPU -->|RenderResult| Intake
  CAD -->|SliceRequest| Slice["Bambu Studio CLI"]
  Slice -->|SliceResult| Intake
  Intake -->|미리보기 · 생산 견적| Mac
  Mac -->|PrintApproval| Gateway["Ubuntu · 단일 Print Gateway"]
  Intake -->|PrintRequest| Gateway
  Gateway -->|승인된 후속 파일럿| Fleet["A1 ×6 · P1S ×2 · P2S ×1 · X2D ×1"]
  Gateway -->|DispatchReceipt| Intake
```

## 인터페이스 v1 설계

모든 메시지는 JSON으로 교환한다. 공통 필드는 `schema_version`, `request_id`, `design_id`, `revision`, UTC 시각이다. 산출물 참조는 저장소 내부 상대 경로, 미디어 유형, 바이트 수, SHA-256을 갖는다. 외부 경로, 심볼릭 링크, 경로 이탈 및 해시 불일치는 인수 시 거절한다. 동일 ID와 동일 내용의 재제출은 이전 결과를 반환하고 동일 ID와 다른 내용은 충돌로 기록한다.

| 경계 | 입력과 처리 | 반환 · 완료 기준 |
| --- | --- | --- |
| Mac → Ubuntu | **DesignSubmission**에 제품군, mm 치수 및 변형 목록과 선택적 참조 파일을 담아 인증된 인수 채널에 제출한다. 첫 구현은 로컬 인박스와 상자 파라미터 JSON을 사용한다. | 인수 ID와 불변 revision. 형식 검사 후 ChatGPT Work에서 미리보기를 검토하고 수정은 새 revision을 만든다. |
| Ubuntu CAD | 검증된 revision과 변형별 SKU/파라미터로 CAD와 Blender를 실행한다. 설계 검토 기록은 검토한 revision과 산출물 해시에 연결한다. | STEP·STL, 치수 및 watertight 보고서, CPU PNG 및 .blend, 도구 버전·해시를 담은 **ArtifactManifest**. |
| Ubuntu → Kubernetes | **RenderRequest**는 신뢰된 작업자에서 생성한 .blend 해시, samples, 이미지 digest를 포함한다. 입력을 격리된 워크스페이스로 전달한다. 이미지와 노드는 작업자가 고정한다. | **RenderResult**에 CUDA 장치, 노드, 로그, PNG 해시를 기록한다. `playcekubewrk03`에서 GPU 한 개를 요청하고 CUDA 실패 시 작업을 종료한다. |
| Ubuntu → 슬라이싱 | **SliceRequest**는 STL 해시와 모델·노즐·필라멘트별 프로파일 ID/버전 및 프리셋 해시를 포함한다. Bambu Studio CLI는 장비 접속 없이 실행한다. | **SliceResult**에 3MF 해시, 구조 검증, 시간·재료 추정, CLI 버전을 기록한다. 가격과 실측치는 별도 기록한다. |
| Mac → Gateway | **PrintApproval**은 승인자·역할·만료 시각과 정확한 설계 revision, 3MF 해시, 프로파일 버전, 대상 프린터 ID, 노즐 및 필라멘트/슬롯, 출력 수량에 서명된 또는 인증된 기록이다. | 승인 ID와 감사 이벤트. 해당 승인과 묶인 **PrintRequest** 한 건만 제출 가능하다. 전송 직전 장비 상태·조합 및 시크릿 접근권한을 다시 확인한다. |
| Gateway → 대기열 | 장치별 동시 제출을 하나로 제한하고 작업 ID에 고유 제약을 둔다. 전송 전에 상태를 트랜잭션으로 예약한다. | **DispatchReceipt**에 공급자 작업 ID 또는 확인 실패 상태를 기록한다. 접수 여부가 불명확하면 상태를 조회하고 자동 재제출을 중지한다. |

작업 상태는 `RECEIVED → MODELED → REVIEWED → CANDIDATE_READY → PRINT_APPROVED → DISPATCHING → ACCEPTED → COMPLETED`를 기본으로 한다. 렌더링은 독립 작업으로 연결한다. 실패는 단계별 원인과 함께 기록한다. 전송이 확인되지 않으면 `DISPATCH_UNKNOWN`에서 운영자가 장비 기록과 대조한다. 프로파일 구조 검증, GUI 검수, 출력 승인, 출력 완료를 각각 기록한다.

Ubuntu는 원본·파생 자산, 추정치 및 실측치, 큐와 감사 로그의 저장 책임을 갖는다. 첫 저장 방식으로 작업별 파일 디렉터리와 SQLite를 제안한다. Mac에는 검토 대상 산출물과 상태만 전달한다. 프린터 접속 자격은 Gateway 실행 환경에만 제공한다. RTX 4060의 `playcekubewrk02`는 Chatbot 전용이다.

## Goal 02 구현 경계

로컬 v1 인수에서는 설계 키로 `(design_id, version)`을 사용하고 등록 시 UTC 시각을 기록한다. 인박스 등록, 변형 계획, 작업 기록, 모델 매니페스트는 Ubuntu 로컬 파일 및 버전별 잠금으로 구현했다. Kubernetes, 슬라이싱, Gateway의 메시지와 SQLite 운영 큐는 위 설계의 후속 범위다. [실행 및 저장 경로](DESIGN-INTAKE.md)

## Goal 03 구현 경계

렌더링은 Goal 02의 v1 매니페스트를 읽고 입력 장면 해시와 별도 결과 파일을 연결한다. 작업별 Pod에 파일을 전달하고 PNG·보고서·로그를 Ubuntu에서 검증한 뒤 결과를 게시한다. 설계 승인 상태는 기존 디자인 레코드에서 읽는다. [GPU 작업 및 저장 경로](GPU-RENDER.md)

## Goal 04 구현 경계

슬라이서는 디자인 manifest의 STL 및 선택적 렌더 참조를 읽는다. 버전별 후보 프리셋을 사용해 G-code 포함 3MF를 생성하고 아카이브 무결성과 후보 설정을 검사한 뒤 게시한다. 생산 비교의 시간·재료는 CLI 추정값이다. [후보 슬라이싱 및 저장 경로](SLICING.md)

## Goal 05 구현 경계

수동 장비·소재 등록, 호환성 평가, 승인·감사와 예약을 SQLite WAL 트랜잭션으로 관리한다. 대기열은 Goal 02~04의 해시와 후보를 검증한다. 장비별 예약은 별도의 Mock 데이터베이스에서 시험한다. [오프라인 대기열](PRINT-QUEUE.md)

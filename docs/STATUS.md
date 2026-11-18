# 구현 및 검증 현황

## Goal 03 · Kubernetes CUDA 렌더링

- **Stage 7 조사** — `stage7-gpu-render.sh`는 원본 디렉터리에서 `scripts/stage7.py run`을 호출한다. 기존 오케스트레이터는 `output/gpu/<sku>/<node>/<run>/`에 결과를 기록하고 wrk02 선택도 허용한다. `scripts/gpu_render.py`는 실행 Pod에서 CUDA 장치와 CPU 비활성화를 설정하고 Blender 버전, 엔진, 장치, 샘플 수, 소요 시간과 PNG 크기를 보고한다. 새 어댑터는 원본 스크립트의 바이트를 Pod로 전달해 재사용하며 기존 오케스트레이터는 호출하지 않는다.
- **구현 완료** — `render preflight/submit/status/verify/batch`, Goal 02 매니페스트·BLEND 해시 검증, wrk03 고정 스케줄링과 정확한 `nvidia.com/gpu=rtx2070:NoSchedule` toleration, GPU 요청·제한 1개, 노드 점유 확인과 로컬 잠금, 실행/실패 로그, 소유자·UID 기준 Pod 정리 및 완료 산출물 해시 검증.
- **자동 테스트 17건 통과** — Goal 02 회귀 9건과 Goal 03 모의·로컬 8건. 세 SKU 순차 입력 전달 및 회수, 잘못된 노드·GPU 미할당·점유·RBAC 거부, CUDA 미탐지, 잘못된 매니페스트와 해시 변조, 실패·타임아웃·생성 응답 손실 및 정리 재시도, 다른 소유자의 Pod 보호를 검증했다. 원본 트리와 엔진·기존 산출물 해시의 테스트 전후 상태가 일치했다.
- **클러스터 사전 점검 통과** — 샌드박스에서 API 소켓이 차단됐다. 승인된 실행에서 `model-factory` 작업 권한, wrk03 할당 가능 GPU 1개 및 활성 GPU 요청 0개를 확인했다. 레지스트리 HTTPS 직접 조회는 로컬의 사설 CA 신뢰가 없어 실패했다. 로컬 Docker에 기록된 후보 digest `sha256:52f3022d3e1982c86d9f04979559f4f0d95a0889bc352ac3e78f6430add5b7f5`가 wrk03 캐시에 표시되어 같은 digest로 Pod를 실행했고, 런타임 이미지 ID도 일치했다.
- **실제 CUDA 검증 성공** — `MAC-DESK-BOX-V1-BASE` 1건을 `playcekubewrk03`의 NVIDIA GeForce RTX 2070 SUPER Max-Q에서 Blender 5.0.1 Cycles CUDA, 32 samples로 렌더링했다. 렌더 시간은 **4.676초**였다. `factory-render-1caae803f99347f8959b5a5fc091befb`만 생성·삭제했으며, 삭제 후 GET으로 Pod 부재를 확인했다. `WIDE`와 `REINFORCED`는 모의 배치에서 검증했다.

실제 결과는 `var/render/MAC-DESK-BOX/1/MAC-DESK-BOX-V1-BASE/`의 `result.json`과 `runs/1caae803f99347f8959b5a5fc091befb/`에 있다. 300,775바이트 PNG의 SHA-256은 `1185dd76df0a4f4c27a2fb2d6e268567cecfd0d4796aa9acfc7838fc14dec5b5`다. 로컬 `render verify`에서 PNG·보고서·로그 해시가 일치했고 동일 요청은 `REUSED`를 반환했다. Goal 02 원본 매니페스트 해시와 `PENDING_DESIGN_REVIEW`는 유지됐다. Bambu Studio 슬라이싱과 출력 전송은 실행하지 않았다.

다음 Goal은 네 프린터 모델의 **오프라인 후보 슬라이싱과 생산 추정**이다. [렌더링 사용법](GPU-RENDER.md) · [다음 Goal 완료 조건](../PLANS.md) · [추가 환경 정보](REQUIRED-INPUTS.md)

## Goal 02 · Design Intake 및 CAD/Blender

2026-11-18에 두 경로를 다시 확인했다. `/3d-cad-factory`는 존재하지 않아 `realpath -e`가 실패했다. `/3d-cad-studio`의 실제 경로는 `/3d-cad-studio`이며 `stage8.sh`, `scripts/stage8.py`, Stage 8 파라미터 스키마 및 `output/stage8/runs/`의 실행 보고서 2건을 확인했다. 두 보고서의 상태는 `CANDIDATES_READY_NOT_PRINT_APPROVED`였다. Goal 02에서 확인된 원본으로 사용한 경로는 `/3d-cad-studio`다.

- **구현 완료** — DesignSubmission 및 ArtifactManifest v1 스키마, 인박스, 원본 자산 등록, 변형, 버전별 작업 잠금과 실패 후 재실행, 다섯 개 CLI 명령. `validate`는 `VALIDATED`, 첫 `import`는 `REGISTERED`, 동일 재등록은 `DUPLICATE`, 생성은 `GENERATED`, 상태 조회는 `MODELED`, 재생성 요청은 해시 검증 후 `REUSED`를 반환했다. `variations`는 아래 세 SKU를 반환했다.
- **재사용 검증** — Stage 1과 2의 Python 진입점에 명시적인 입력·출력 경로를 전달했고, Stage 3의 `load_catalog`를 호출했다. Stage 8의 mm·양수·내부 공간·SKU 형식 규칙을 검토했다. 새 SKU에는 설계 ID, 버전과 변형 ID를 포함한다.
- **원본 보호** — Landlock ABI 8 환경에서 엔진의 생성·덮어쓰기 시도를 작업 디렉터리 밖에서 차단하는 테스트가 통과했다. 실제 실패·재실행 통합 테스트 전후 원본 전체의 항목·inode·권한·크기·mtime·ctime과 엔진 및 기존 산출물의 SHA-256이 일치했다. Kubernetes 작업, Bambu Studio 슬라이싱 및 프린터 전송은 실행하지 않았다.
- **자동 테스트 9건 통과** — 스키마, 필수 정보, 단위·치수, 경로 이탈과 심볼릭 링크, 동시·중복 등록, 버전 충돌, FreeCAD·Blender 원본 바이트 보존, STEP/STL 참조 검사와 단위 표기, 소스·산출물 해시 변조 거부를 검증했다. 실제 두 번째 변형의 Blender 실패를 주입해 부분 실행의 매니페스트가 게시되지 않는 것과 새 실행의 복구를 확인했다. 초기 구현에서 확인된 PNG 경로 규칙, Blender 5의 Zstandard 압축 헤더, 중첩 인박스의 소스 경로 오류는 수정 후 재검증했다.

### 실물 모델 데이터 검증

기록된 샘플 실행은 `MAC-DESK-BOX` v1의 `20935503540a405c8845d8bd8d4b67ba`이다. build123d 0.13.0, trimesh 4.12.2, Blender 5.0.1로 생성했다.

| SKU | STEP/STL 측정 외형 (mm) | 벽 / 바닥 (mm) | 검증 |
| --- | --- | --- | --- |
| MAC-DESK-BOX-V1-BASE | 120 × 80 × 45 | 2.4 / 2.4 | STEP 솔리드 1개, STL watertight |
| MAC-DESK-BOX-V1-WIDE | 150 × 95 × 48 | 2.4 / 2.4 | STEP 솔리드 1개, STL watertight |
| MAC-DESK-BOX-V1-REINFORCED | 120 × 80 × 45 | 3.2 / 4.0 | STEP 솔리드 1개, STL watertight |

각 STEP/STL의 외형, 네 벽의 두께, 바닥 두께와 부피를 재측정했다. 생성한 STEP·STL·BLEND·PNG 12개의 바이트 크기와 SHA-256이 모두 일치했다. 로컬 매니페스트는 `var/design/registry/MAC-DESK-BOX/1/manifest.json`에 있고 승인 상태는 `PENDING_DESIGN_REVIEW`다. 테스트 로그는 `var/verification/goal02-tests.log`에 있다.

Mac의 실제 SSH 업로드는 호스트와 계정 정보가 필요한 후속 확인이다. 로컬 인수 방식과 SSH/rsync 절차는 문서에 있다. 다음 Goal은 `playcekubewrk03` CUDA 어댑터와 렌더링 검증이다. [설계 인수](DESIGN-INTAKE.md) · [필요한 입력](REQUIRED-INPUTS.md) · [구현 계획](../PLANS.md)

## Goal 01 당시 기록

조사일은 2026-11-18이다. 요청한 `/3d-cad-factory`는 샌드박스 안팎에서 발견되지 않았다. `/3d-cad-studio`에 Stage 1~8 문서, 스크립트, 테스트와 산출물이 함께 있어 읽기 전용 후보로 조사했다. 두 경로의 동일성은 미확정이며 설정의 `confirmed_root`는 비워 두었다. 아래의 기존 경로는 모두 후보 디렉터리 기준이다.

## Stage 1~8

| 단계 | 실제 진입점과 의존성 | 구현·검증 근거 | 재사용 및 남은 작업 |
| --- | --- | --- | --- |
| 1 CAD | `setup.sh`, `.venv/bin/python generate_box.py`; build123d, trimesh | 기존 7개 모델 보고서에 치수 검증 및 watertight 통과. 별도 경로에 실제 STEP/STL과 보고서 생성 성공. | `--output`으로 직접 재사용 가능. 범용 제품과 변형 계약 필요. |
| 2 미리보기 | `render-preview.sh` → `scripts/blender-preview.py`; Blender 백그라운드 실행. 선택 경로 `scripts/freecad-import-step.py`는 FreeCADCmd 필요 | 기존 6개 렌더 보고서. 새 STL로 Blender 5.0.1 Cycles CPU PNG와 .blend 생성 성공. FreeCAD 경로 미실행. | Blender Python 진입점의 `--output-dir` 재사용. 기존 셸 래퍼는 원본 출력 경로에 고정. |
| 3 배치 | `run-batch.sh` → `batch-products.py`; JSON/CSV, Stage 1, 선택적으로 Stage 2 | 카탈로그 3개 SKU dry-run 및 단위 테스트 통과. 기존 `output/batches/`에 JSON/CSV 및 로그. | 카탈로그 검증과 충돌 처리 재사용. 생성 경로와 렌더 래퍼를 분리해 격리. |
| 4 / 4.1 A1 슬라이스 | `stage4-preflight.sh`, `discover-bambu.sh`, `scripts/prepare-a1-profiles.py`, `run-slice-batch.sh`; AppImage, Xvfb 또는 직접 디스플레이, 시스템 프리셋 | 프리셋 합성 및 모의 CLI 테스트 통과. `/bambu-studio/BambuStudio.AppImage`와 후보 3MF 확인. A1 매니페스트 `verified=false`. | 프리셋 해석과 게이트 재사용. 실제 CLI + GUI 검수와 프로파일 승인 필요. 탐색 스크립트는 원본 cache에 쓸 수 있어 보류. |
| 5 생산 추정 | `collect-production.sh` → `scripts/collect-production.py`; Python 표준 라이브러리, ZIP/XML·로그 | 파서 테스트 통과. 기존 A1 JSON 및 CSV에서 3MF에서 수집한 생산 지표 확인. | 추정치·선택적 원가 계산 재사용. `--root`도 보고서 기록 위치에 영향을 주므로 원본 루트로 실행 보류. 실측 데이터 연동 필요. |
| 6 후보 확장 | `stage6-profile.sh`, `stage6-candidate-slice.sh`, `stage6-compare.sh`; 시스템 프리셋, AppImage, Xvfb | 모델 4종 총 18개 후보 3MF CRC 및 보고서가 있는 15개 SHA-256 일치. 모든 매니페스트 `verified=false`. 샌드박스 테스트의 Xvfb 항목은 아래 참조. | 프리셋과 아카이브 검증 재사용. 모델·노즐·필라멘트별 실 CLI, GUI 검수와 버전 관리 필요. |
| 7 CUDA | `stage7-preflight.sh`, `stage7-gpu-render.sh`, `stage7-image-build.sh` → `scripts/stage7.py`, `scripts/gpu_render.py`, Dockerfile; kubectl, 레지스트리, Blender/CUDA, tar | 단위 테스트 및 wrk03 manifest dry-run 통과. 기존 wrk03 보고서 2개에 RTX 2070 Super Max-Q CUDA가 기록되어 있으며 PNG 해시 일치. | GPU 검사와 Pod 수명 주기 재사용. 원본 CLI는 wrk02도 허용하므로 새 작업 경계에서 차단. 라이브 재실행 필요. |
| 8 설계 오케스트레이션 | `stage8.sh plan/run` → `scripts/stage8.py`, 상자 파라미터 스키마; Python, Stage 3/6, 선택적 Stage 7·Codex CLI | 파싱, 변조 차단, 모의 파이프라인·재개 테스트 통과. 기존 실행 2건에 `CANDIDATES_READY_NOT_PRINT_APPROVED` 기록. | 파라미터·SKU와 재개 규칙 재사용. 상자 중심이며 런 루트가 원본에 고정. 설계 인수, 큐와 승인 운용은 통합 구현 필요. |

## 실행 기록

- 기존 Python 테스트 전체 실행은 49건 중 48건 통과, 1건 실패였다. `test_stage6.TestStage6.test_slice_and_structural_validation`의 가짜 슬라이서가 성공 메시지를 남겼고 `xvfb-run`이 종료 코드 1을 반환했다. 별도 Xvfb 진단에서 로컬/Unix 소켓 바인딩 오류를 확인했다. 사용자 승인으로 샌드박스 밖에서 Stage 6 테스트 5건을 다시 실행해 전부 통과했다. 전체 테스트 49건은 두 실행을 합쳐 각각 통과가 확인됐다. Stage 4/6 테스트 자체가 필요한 일부 스크립트·설정 파일을 작업공간의 임시 픽스처에 배치했으며 프로젝트 이관이나 백업은 수행하지 않았다.
- 실제 CAD는 기존 venv의 build123d 0.13.0, trimesh 4.12.2로 `120 × 80 × 45 mm` 상자의 치수를 검증했다. Blender 5.0.1로 동일 STL을 Cycles CPU 렌더링했다. 산출물은 Git 제외 경로 `var/verification/FOUNDATION-CHECK/`에 있다.
- Stage 3 `--dry-run`에서 세 SKU가 REUSE로 나왔고 Stage 7 `--dry-run`에 wrk03과 `nvidia.com/gpu: 1`이 표시됐다. 기존 CUDA/3MF 산출물은 읽기 전용으로 검증했다.

- 문서 상대 링크, 디렉터리 마커, YAML 파싱, GPU 배치·프린터 수량·드라이런 승인 설정, Git main과 로컬 설정·로그·시크릿 경로 제외를 확인했다.

## 기반 상태와 미해결

- **완료** — 디렉터리, Git main 초기화, 제외 규칙, 개발 규칙, 플랫폼 목표, 단계별 완료 조건, 인터페이스 및 환경 설정 예제.
- **확인 필요** — 정식 원본 경로. 후보 존재와 구현 상태는 확인했으며 지정 원본에 대한 직접 검증은 경로 부재로 차단됐다.
- **미검증** — 실제 Bambu Studio 재슬라이싱과 GUI 검수, 라이브 CUDA 재실행, 물리 출력과 장비 접근. 이번 검증에 프린터 전송이나 인프라 변경은 포함하지 않았다.
- **미구현** — Mac 인수 어댑터, Variation 계약, 통합 작업 대기열·산출물 레지스트리, Gateway·원격 승인 및 현장 인벤토리. 다음 Goal에서는 오프라인 인수와 CAD/Blender를 연결한다. [구현 계획](../PLANS.md) · [필요한 환경 정보](REQUIRED-INPUTS.md)

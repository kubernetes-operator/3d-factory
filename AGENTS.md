# 3d-factory — 에이전트 규칙

공통 규칙은 `/ai/AGENTS.md`(= `/ai/CLAUDE.md`)를 따른다. 이 파일에는 이 프로젝트에만 해당하는 내용만 적는다.

- 소유/프로필: personal / device
- 목적: AI 3D Factory — Mac 설계 → Ubuntu CAD·Blender → Kubernetes CUDA 렌더 → 슬라이싱 → Bambu 출력 승인·대기열 파이프라인
- 목표·계획: [GOALS.md](GOALS.md) · [PLANS.md](PLANS.md) · 필요 입력: [docs/REQUIRED-INPUTS.md](docs/REQUIRED-INPUTS.md)

## 불변조건
- 프린터에 업로드·시작 명령을 보내지 않는다. 실제 출력은 별도 사용자 승인을 받은 현장 파일럿(PLANS 12단계)에서만 다룬다.
- LAN Only, Developer Mode, 펌웨어, GPU Operator, 노드 taint를 변경하지 않는다.
- Kubernetes 렌더 대상은 `playcekubewrk03` 및 CUDA로 고정한다. `playcekubewrk02`는 Chatbot 전용이다. 렌더 작업을 다른 노드로 재배치하지 않는다(CPU fallback도 거절).
- 설계 검토, 프로파일 검증, 작업별 출력 승인을 독립된 기록으로 관리한다. 모호하거나 누락된 승인은 차단한다. 승인 후 모델, 슬라이스, 프린터 또는 재료가 바뀌면 승인을 무효화한다.
- 후보 프로파일의 `verified`와 `approved`는 false, `physical_print_verified`는 NO로 유지한다(운영 검수·별도 승인 전까지).
- 프린터 실기 조회는 등록·조회 권한이 확인된 장비에 한해, 승인된 읽기 전용 경로(상태 중계기 GET 등)만 허용한다.
- 자격증명, Access Code, 토큰은 Git뿐 아니라 애플리케이션 로그에도 저장하지 않는다. 실행 환경이 제공하는 시크릿 참조를 사용한다. 장비 실제 식별정보(시리얼 등)는 소유자 전용 로컬 파일에만 둔다.

## 작업 범위와 금지
- 작업 루트는 `/ai/3d-factory`다. 기존 프로젝트(원본 Stage 1~8 코드 등)는 읽기 전용으로 참조한다. 이동, 복제, 백업, 원본 코드와 산출물 수정을 금지한다.
- 기존 엔트리포인트의 쓰기 경로, 외부 호출, 의존성을 조사한 뒤 재사용한다. 입력·출력 루트를 안전하게 지정할 수 없는 경로는 실행을 보류하고 어댑터에서 격리한다.
- 임시 파일, 모델, 로그는 `var/` 아래에 둔다(git 제외). 테스트는 합성 입력과 모의 서비스를 사용한다. 기존 테스트가 단일 파일을 임시 픽스처로 복사하는 경우에도 원본과 기존 산출물은 그대로 둔다.
- 완료 판정은 실행 결과와 근거를 포함한다. 미검증·실패 항목과 필요한 입력은 `docs/STATUS.md`와 `docs/REQUIRED-INPUTS.md`에 기록한다. 현재 Goal 완료 후 별도 Goal로 다음 단계를 시작한다.
- 이력(Goal 07 초기 범위, 현재는 Goal 10까지 진행): "현장 설정과 A1-01 읽기 전용 진단만, A1-01 한 대만 실기 조회 대상, Kubernetes 작업 미실행". 현재 LAN 파일럿 대상은 승인된 매핑으로 Registry에 바인딩된 A1-04이며, Kubernetes 렌더는 Goal 03에서 wrk03 고정으로 검증됐다. 위 불변조건(출력 금지, 장비 설정 변경 금지, 읽기 전용 조회)은 그대로 유효하다.

## 구조와 명령
- 검증: `python3 -m unittest discover -s tests`
- CLI: `design`, `render`, `slicing`, `factory`(대기열·Trial·Review) — 사용법은 README의 docs 링크
- 배포: 없음(device). Review 웹은 Ubuntu systemd 서비스로 운영(설치·변경은 승인 후)

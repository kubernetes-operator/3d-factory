# AI 3D Factory

Mac 설계부터 Ubuntu 모델링·생산 데이터, Kubernetes 렌더링, Bambu 출력 승인까지 연결하는 통합 개발 기반이다. 로컬 인박스에서 상자 설계를 등록하고 기본 모델과 변형의 CAD 파일 및 Blender 미리보기를 만들 수 있다.

| 경로 | 용도 |
| --- | --- |
| `docs/`, `config/` | 아키텍처, 기존 구현 조사, 현장 설정 예제 |
| `design`, `render`, `slicing`, `examples/` | 설계·GPU 렌더링·후보 슬라이싱 CLI와 Mac 입력 예제 |
| `contracts/` | 버전 지정 입력·산출물·이벤트 스키마 |
| `workers/cad/`, `workers/render/`, `workers/slicing/` | 기존 코드에 연결하는 어댑터 |
| `factory`, `gateway/`, `tests/` | 오프라인 프린터·대기열 CLI, 승인 및 통합 테스트 |
| `var/` | 입력, 작업 상태, 산출물 및 검증 기록 |

[개발 규칙](AGENTS.md) · [목표](GOALS.md) · [구현 계획](PLANS.md) · [검증 현황](docs/STATUS.md)

[설계 인수 및 CLI 사용법](docs/DESIGN-INTAKE.md)

[Kubernetes CUDA 렌더링 사용법](docs/GPU-RENDER.md)

[후보 슬라이싱 및 생산 비교 사용법](docs/SLICING.md)

[오프라인 대기열 사용법](docs/PRINT-QUEUE.md)

[프린터 읽기 전용 모니터링](docs/PRINTER-MONITORING.md)

## 개발 규칙
- 프로젝트 규칙: [AGENTS.md](AGENTS.md) · 현재 상태: [docs/STATUS.md](docs/STATUS.md) · 공통 규칙: [/ai/CLAUDE.md](/ai/CLAUDE.md)

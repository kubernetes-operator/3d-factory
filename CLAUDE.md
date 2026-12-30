# 3d-factory

@AGENTS.md

공통 규칙: `/ai/CLAUDE.md`(자동 적용) · 현재 상태: [docs/STATUS.md](docs/STATUS.md) · 필요 입력: [docs/REQUIRED-INPUTS.md](docs/REQUIRED-INPUTS.md)

## 빠른 명령
- 검증: `python3 -m unittest discover -s tests`
- 표준 검사: `/ai/scripts/hub check 3d-factory`

## Claude 주의
- 프린터·GPU 노드·장비 설정에 영향을 주는 명령은 AGENTS.md 불변조건을 먼저 확인한다. 테스트 산출물은 `var/`에만 남긴다.

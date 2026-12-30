# CAD 생성기 · partitioned_pen_holder

`DESK-PEN-HOLDER-001` v1은 접수 원문을 보존하고 별도의 CAD 어댑터로 생성한다. DesignSubmission v1의 `partitioned_pen_holder`에는 `parameters`가 필요하다. 기존 업로드 형식의 `metadata.geometry`는 접수 시 정규화한다. 기존 `open_top_box` 계약은 그대로 적용된다.

## v1 검토용 사양

| 항목 | 초안 |
| --- | ---: |
| 외형 | 120 × 80 × 100 mm |
| 외벽 / 바닥 | 2.4 / 3.0 mm |
| 칸막이 / 수납 공간 | 3 / 4개 |
| 칸막이 두께 / 상단 여유 | 2.4 / 1.5 mm |
| 바깥 수직 모서리 | R8 mm |
| 상단 안팎과 바닥 외곽, 칸막이 윗 모서리 | R0.35 mm |

칸막이는 Y축과 평행하며 X축을 따라 균등 배치된다. 상단은 열려 있고 칸막이와 몸체를 하나의 솔리드로 합친다. 바닥 접촉면은 평면이다. R0.35는 이 Goal에서 추가한 검토용 제안값이다. 두께·반지름·칸막이 구성은 `DRAFT`다. 재료와 최종 제조 사양은 설계 검토에서 확인한다.

## 생성과 검증

`design generate` 및 `factory design generate`는 기본형과 명시된 Variation을 같은 파이프라인으로 처리한다. Variation의 치수 덮어쓰기는 제품 파라미터를 상속하며 공간 폭, 두께, 반지름, 필렛 여유를 다시 검사한다. 생성과 Blender 미리보기는 작업공간 내 쓰기 범위에서 실행한다.

독립 검증기는 내보낸 STEP을 다시 읽고 STL 삼각형 단면을 측정한다. STEP 솔리드 수, STL의 연결성·수밀성·일관된 방향, 외형 치수, 벽·바닥·칸막이 두께, 수납 공간 수와 폭, 체적 일치, 베이스 평면을 검사한다. 모서리와 테두리 단면에서 원호상의 실제 표본을 측정해 필렛이 메시에 포함됐는지 확인한다. `manifest.json`은 STEP·STL·BLEND·PNG의 SHA-256과 제품별 측정값을 담는다.

```sh
./factory design status DESK-PEN-HOLDER-001 1
./design status DESK-PEN-HOLDER-001 1
```

v1 매니페스트 상태는 `PENDING_DESIGN_REVIEW`다. 출력용 슬라이스 검수, 실물 검증 및 출력을 위한 승인, 공개 게시 승인은 각각 별도 단계다.

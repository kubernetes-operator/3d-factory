# Goal 08 · 디자인 요청과 Release Manager

`factory design`은 원문과 설계 명세를 `var/design/requests/`에 버전별로 보존한다. CAD는 기존 DesignSubmission v1, Variation, Job 및 ArtifactManifest를 사용한다. `factory release`는 검토용 초안을 `var/releases/print/` 또는 `var/releases/makerworld/`에 작성한다. 승인 이력은 해당 요청 또는 Release의 레코드에 저장하고, 게시 URL도 해당 MakerWorld Release 이력에 기록한다.

## 자연어 접수

```sh
./factory design request KOREAN-DESK-BOX --text '뚜껑 없는 상자, 가로 100mm, 세로 65mm, 높이 35mm, 벽 2.4mm, 바닥 3mm, 재질 PLA, 용도: 소품 정리'
./factory design parse KOREAN-DESK-BOX 1
./factory design generate KOREAN-DESK-BOX 1
./factory design review KOREAN-DESK-BOX 1 --actor <디자인-검토자>
./factory design approve KOREAN-DESK-BOX 1 --actor <디자인-승인자> --review-sha256 <검토-SHA256>
```

위 명령의 `<…>`는 실제 값으로 교체한다. 자유로운 한국어는 `--stdin` 또는 UTF-8 `--file`로도 접수한다. 로컬 파서는 뚜껑 없는 직사각형 상자, 단일 mm 치수, 명시한 재질, 일부 보관 용도를 추출한다. 해석하지 못한 조건과 확정되지 않은 치수·재료·기능은 `NEEDS_INPUT`에 남긴다. 원통 등 알려진 미지원 형상은 `REJECTED`다.

복합 표현이나 Variation 요청은 운영자가 Codex 또는 승인된 LLM으로 변환해 검토한 JSON을 `design parse … --structured var/설계.json`으로 입력할 수 있다. JSON은 DesignSubmission v1 필드를 쓰고, `metadata.material`과 `metadata.function`에 명시된 조건을 넣는다. 확인할 남은 조건이 있으면 최상위 `_unresolved`에 기입한다. 모델 호출과 네트워크 전송은 이 CLI의 동작 범위 밖이다.

수정은 `design request … --previous 1 --text '가로 130mm'`로 새 버전을 만든 다음 파싱한다. 상속할 수 있는 이전 명세와 새 조건을 함께 검토한다. 재료·용도가 기재되기 전의 제품은 현재 요청에서 확인한다. 기존 등록 제품의 같은 CAD 매니페스트를 재사용하는 경우 누락된 레거시 항목은 그대로 기록한다. 기존 JSON과 첨부 파일은 `--submission <var/design/inbox 기준 경로>`, 첫 연결 버전이 1 이외이면 `--version`으로 지정한다. `design status`와 `design history`로 원문, 버전, 검토 및 철회 이력을 확인한다.

## CAD·렌더·슬라이스·대기열

`design generate`는 Goal 02로 STEP/STL/Variation을 생성하거나 검증된 기존 결과를 재사용한다. Release는 같은 디자인 버전과 SKU의 Goal 03 GPU 렌더와 Goal 04 후보 슬라이스를 읽어 해시와 근거를 대조한다. GPU 렌더가 없는 SKU는 CAD 렌더를 쓴다. 별도 승인된 환경에서 렌더나 후보 슬라이스를 생성하려면 기존 `render` 및 `slicing` 명령을 사용한다.

Release 설정의 선택 항목 `job_id`와 `target_printer`에는 기존 Print Queue 작업 ID와 등록 장비 별칭을 넣을 수 있다. 연결 시 SKU, 버전, 매니페스트, 슬라이스 세트와 선택한 프린터·재료·노즐을 검사한다. 장비 상태는 기록된 읽기 전용 관측 중 유효하고 충돌이 없는 값만 표시한다. Mac 인계 승인은 실제 장비·작업별 생산 승인과 독립적이다.

## 로컬 출력 초안과 Mac 인계

샘플 JSON은 표준 인박스에 둔다. [설계 인수 절차](DESIGN-INTAKE.md)

```sh
./factory design request MAC-DESK-BOX --submission mac-open-top-box/design.json
./factory design parse MAC-DESK-BOX 1
./factory design generate MAC-DESK-BOX 1
./factory release create print MAC-DESK-BOX 1 MAC-DESK-BOX-V1-BASE \
  --settings examples/releases/print-draft.json --actor <검토자>
./factory release preview print <Release-ID>
./factory release approve print <Release-ID> --actor <출력-승인자> --review-sha256 <검토-SHA256>
./factory release package print <Release-ID>
```

`release create`는 로컬 검토 초안을 만든다. 디자인 승인과 정확한 목적별 승인이 있어야 `package`와 `handoff`에서 ZIP을 인계한다. `validate`, `status`와 `history`로 결과를 확인한다. 같은 입력의 재시도는 같은 Release ID를 반환한다. 최신 디자인, 파일 또는 구성 해시가 달라지면 승인 스코프를 다시 검토한다. `design approve … --revoke`와 `release approve … --revoke`는 철회를 감사 이력에 추가한다. 이전에 인계한 파일 사본은 운영자가 회수한다.

새 출력 초안에는 STEP·STL·미리보기 PNG·BLEND와 `print-profile-summary.json`이 포함된다. 매니페스트는 후보 3MF와 요약 파일의 SHA-256을 기록하고, 요약은 프린터별 추정치, 프리셋·Studio 버전, 노즐·재료 및 검사 목록을 제공한다. `*.gcode.3mf`는 슬라이스 결과다. Studio 프로젝트는 호환성 확인을 마친 `project.3mf`로 구분한다. 프로젝트 항목이 `BLOCKED`일 때는 Mac의 Studio에서 `model.stl`을 mm 단위로 가져온다. 대상 프린터와 실제 노즐·플레이트·필라멘트를 선택하고, 배치와 지원 구조를 확인한 후 슬라이스를 다시 수행한다. 인계 파일의 해시와 레이어 미리보기를 확인한다. 실제 장비 출력에는 별도의 현장 작업 승인 절차를 적용한다.

## MakerWorld 게시 초안과 수동 인계

```sh
./factory release create makerworld MAC-DESK-BOX 1 MAC-DESK-BOX-V1-BASE \
  --settings examples/releases/makerworld-draft.json --actor <검토자>
./factory release preview makerworld <Release-ID>
```

`WIDE`, `REINFORCED` SKU도 같은 방식으로 검토한다. 게시 초안에는 한·영 설명과 태그·카테고리 후보, 조립·출력 설명, 프린터·재료 정보와 렌더가 있다. 사용자가 사본 설정 파일에서 `license`, `origin` (`ORIGINAL` 또는 `REMIX`), `attribution` (작성자·출처·필요시 원본 URL과 재배포 근거), `public_files`를 선택한다. `model.step`은 배포를 허락한 경우에만 `public_files`에 추가한다.

Studio에서 모델과 프리셋을 검수한 프로젝트와 실제 출력 사진은 `var/design/inbox/`에 둔다. 아래 키를 설정 파일에 추가한다. `file`과 `photo`는 인박스 기준 상대 경로다.

- `project`에 `file`, `sha256`, `stl_sha256`, `checked_by`, `studio_version`, `evidence`, `printer_model`, `nozzle_diameter`, `filament_type`를 입력한다. `evidence`에는 정확한 STL을 가져와 Studio에서 모델·플레이트·프리셋을 확인한 기록 참조를 넣는다.
- `physical_print`에 `photo`, `photo_sha256`, `project_sha256`, `verified_by`, `evidence`를 입력한다. 제출할 동일 프로젝트로 성공적으로 출력한 사진과 확인 기록을 사용한다. 렌더는 `preview.png`로 표시한다.
- `public_files`에는 `model.stl`, `project.3mf`, 해당 `physical-print.jpg` 또는 PNG/JPEG 사진을 선택한다. `model.step`과 `preview.png`는 선택 항목이다.

호환성은 아카이브 구조, 프린터·노즐·필라멘트 설정과 사용자가 제공한 Studio 확인 기록으로 검증한다. 사진의 실제 촬영과 출력 결과는 운영자가 확인한다. 증빙과 공개 파일·라이선스 선택을 추가한 설정으로 `release create`를 다시 실행한다.

```sh
./factory release validate makerworld <새-Release-ID>
./factory release approve makerworld <새-Release-ID> --actor <게시-승인자> --review-sha256 <검토-SHA256>
./factory release handoff makerworld <새-Release-ID>
./factory release record-publication makerworld <새-Release-ID> '<게시된-모델-URL>' --actor <게시-담당자>
```

인계 이후 사용자가 브라우저에서 MakerWorld에 로그인하고 모델 업로드 양식에 공개 선택 파일과 설명을 입력한다. 게시 대상 파일 목록과 라이선스, 출처, 실제 사진, 플랫폼의 최신 규정을 확인한 후 게시한다. 최종 모델 페이지의 HTTPS URL을 기록하면 로컬에 사용자 신고 기준 `PUBLISHED`로 남는다. 업로드 API 상태는 `UNSUPPORTED`다. [Bambu Lab의 실제 출력 사진 요건 안내](https://blog.bambulab.com/makerworld-in-20-days/) · [Bambu Lab 보안 백서](https://cdn1.bambulab.com/trust-center/file/Security-White-Paper%28en%29.pdf) · [MakerWorld 프로파일 업로드 안내](https://wiki.bambulab.com/en/makerworld/tutorials/print-profile-upload)

Mac 브라우저에서도 동일한 검토 해시와 목적별 승인 기록을 사용한다. [인증 웹 검토](MAC-REVIEW.md)

MakerWorld 초안의 비공개 `trial_id` 증빙은 별도 게시용 사진·게시 승인을 대체하지 않는다. [시험 출력 증빙](TRIAL-PRINT.md)

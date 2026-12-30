# Mac → Ubuntu 설계 인수 및 생성

## Ubuntu 실행 환경

Python 3.11 이상과 `requirements.txt`의 jsonschema, Blender, 확인된 `/3d-cad-studio`의 Stage 1~3이 필요하다. CAD는 기본적으로 원본의 `.venv/bin/python`을 사용한다. 실행 파일을 조정할 경우 `FACTORY_CAD_PYTHON`과 `FACTORY_BLENDER_BIN`에 실행 파일의 절대 경로를 지정한다. Linux x86_64 또는 aarch64의 Landlock ABI 3 이상에서 각 실행의 파일 쓰기를 작업 디렉터리로 제한한다. 제한을 설치할 수 없으면 엔진 실행을 중단한다.

```bash
cd /ai/3d-factory
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
. .venv/bin/activate
mkdir -p var/design/inbox
```

## 로컬 샘플 실행

```bash
mkdir -p var/design/inbox/mac-open-top-box
cp examples/mac-open-top-box/design.json var/design/inbox/mac-open-top-box/
./design validate mac-open-top-box/design.json
./design import mac-open-top-box/design.json
./design variations MAC-DESK-BOX 1
./design generate MAC-DESK-BOX 1
./design status MAC-DESK-BOX 1
```

`validate`는 등록 없이 계약, 소스, 형상을 검사한다. `import`는 동일한 검사 후 등록한다. CLI는 성공 시 JSON을 표준 출력에 반환하고 거부 사유는 표준 오류와 종료 코드 1로 반환한다. `variations`는 기본 모델과 변형별 명세를 반환하고 `generate`는 등록된 버전을 생성한다. `status`는 등록, 실행 중, 실패, 중단 또는 검증 완료 상태를 반환한다.

## Mac에서 SSH로 전달

ChatGPT Work에서 작성한 JSON과 원본 자산을 Mac의 한 폴더에 둔다. JSON의 `source_files`는 해당 JSON을 기준으로 한 상대 경로 목록이다. 예를 들어 `["refs/design.FCStd", "refs/scene.blend", "refs/reference.step"]`이면 폴더 안의 `refs/`에 해당 파일을 둔다.

기존 Ubuntu SSH 계정의 호스트 키를 확인하고 키 인증을 구성한 뒤 Mac에서 실행한다. 아래 `factory-user@ubuntu-host`를 실제 계정과 주소로 바꾼다. Ubuntu 계정에는 인박스 쓰기 및 CLI 실행 권한이 필요하다.

```bash
REMOTE=factory-user@ubuntu-host
PACKAGE="mac-box-$(uuidgen)"
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$REMOTE" "mkdir -p '/ai/3d-factory/var/design/inbox/.upload-$PACKAGE'" && \
rsync -rt -e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes' ./mac-open-top-box/ "$REMOTE:/ai/3d-factory/var/design/inbox/.upload-$PACKAGE/" && \
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$REMOTE" "cd /ai/3d-factory && mv -T -- 'var/design/inbox/.upload-$PACKAGE' 'var/design/inbox/$PACKAGE' && .venv/bin/python ./design import '$PACKAGE/design.json'"
```

`rsync`가 성공한 뒤에 디렉터리를 공개하고 등록한다. 등록 후 다음 설계 수정은 JSON의 `version`을 올려 제출한다. 기존 서비스를 사용하는 이 절차에는 신규 SSH 서버 설정이 필요하지 않다.

## 등록과 생성 계약

- [DesignSubmission v1](../contracts/design-submission.v1.schema.json)은 `open_top_box`와 `partitioned_pen_holder`를 mm 단위로 지원한다. 변형은 기본 파라미터를 상속하고 선언한 치수와 두께만 덮어쓴다. SKU는 `<DESIGN_ID>-V<version>-<variation_id>`이고 기본 모델의 ID는 `BASE`다.
- `.FCStd`와 `.blend`는 바이트와 SHA-256을 보관하고 자동으로 열지 않는다. `.step`, `.stp`는 유효 솔리드를 검사하고 `.stl`은 삼각형과 측정 치수 및 watertight 여부를 기록한다. STL 좌표는 mm로 가정했다고 표시한다. 열린 STL도 참조로 보관할 수 있다. 가져온 형상에서 파라미터를 추정하지 않으며 생성에는 JSON의 치수와 두께를 사용한다.
- `var/design/registry/<design_id>/<version>/receipt.json`은 정규화한 입력과 소스 SHA-256을 보관한다. 동일 버전·동일 내용은 `DUPLICATE`를 반환한다. 동일 버전의 다른 파라미터 또는 소스는 충돌이다. 업로더는 인박스에만 쓰고 레지스트리는 실행 계정이 관리한다.
- [ArtifactManifest v1](../contracts/artifact-manifest.v1.schema.json)은 모델별 STEP, STL, BLEND, PNG의 버전 디렉터리 기준 상대 경로, 크기, SHA-256과 엔진 정보, 치수·형상 검사를 보관한다. 각 실행은 같은 버전 아래의 `runs/<id>/`에 로그와 파일을 남긴다.
- 모든 모델의 검사 후 매니페스트가 원자적으로 게시된다. 실패하거나 중단된 실행 뒤에는 새 실행에서 다시 생성한다. 이미 게시된 버전은 해시 검증 후 재사용한다. 등록 자산 또는 산출물의 해시가 바뀌면 오류를 반환한다. 생성 직후의 승인 상태는 `PENDING_DESIGN_REVIEW`다.

## 자동 검증

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`로 실행한다. 통합 테스트는 실제 CPU CAD와 Blender를 사용하며, 작업공간 임시 경로에 시험 산출물을 생성하고 원본 트리의 전후 상태를 비교한다.

## 펜꽂이 요청 접수

프로젝트 루트의 `./design`은 실행 파일이다. 파일을 `var/design/inbox/`에 두고 명령 인자에는 그 폴더 기준 상대 경로를 사용한다. 이전 `var/inbox/`에 보관된 입력과 등록·생성 기록은 제자리에 유지한다. 다시 접수할 입력은 표준 인박스로 제출한다.

```sh
./factory design request DESK-PEN-HOLDER-001 --submission design_request_desk_pen_holder_v1.json
./factory design parse DESK-PEN-HOLDER-001 1
```

이미 업로드된 파일에 다른 이름이 붙어 있으면 첫 명령에 그 이름을 사용한다. 펜꽂이 원문은 요청 이력에 보존한다. 치수와 제품 파라미터가 완비되면 검토용 `DRAFT` CAD를 생성할 수 있다. [펜꽂이 생성 및 검증](PEN-HOLDER-GENERATOR.md)

# Bambu Studio 후보 슬라이싱

```bash
./slicing preflight
./slicing profiles
./slicing submit MAC-DESK-BOX 1 MAC-DESK-BOX-V1-BASE --printer A1
./slicing batch MAC-DESK-BOX 1
./slicing status MAC-DESK-BOX 1
./slicing verify MAC-DESK-BOX 1
./slicing compare MAC-DESK-BOX 1
```

`submit`에서 `--printer A1` 대신 `--profile A1-PLA-04`를 쓸 수 있다. 프린터와 프로파일을 함께 지정했을 때는 서로 일치해야 한다. `batch`는 기본적으로 등록된 모든 SKU와 네 후보 프로파일을 처리한다. 각 조합의 잠금과 결과가 독립되어 있으며, 오류를 수정한 뒤 다시 실행하면 이미 완료된 조합을 검증·재사용한다. `status`, `verify`, `compare`는 선택적으로 SKU를 받을 수 있다.

## 지원 설정과 프리셋 출처

| 후보 ID | 기종 | 0.20 mm Standard 프로세스 | Bambu PLA Basic 프리셋 |
| --- | --- | --- | --- |
| A1-PLA-04 | A1 | `0.20mm Standard @BBL A1` | `Bambu PLA Basic @BBL A1` |
| P1S-PLA-04 | P1S | `0.20mm Standard @BBL X1C` | `Bambu PLA Basic @BBL P1S 0.4 nozzle` |
| P2S-PLA-04 | P2S | `0.20mm Standard @BBL P2S` | `Bambu PLA Basic @BBL P2S` |
| X2D-PLA-04 | X2D | `0.20mm Standard @BBL X2D` | `Bambu PLA Basic @BBL X2D 0.4 nozzle` |

Stage 4.1의 프리셋 리졸버를 사용해 벤더 `inherits`와 `include`를 적용한다. P1S가 공유하는 X1C 이름의 프로세스 파일은 벤더가 P1S 0.4 노즐과 호환되는 것으로 명시한 프로세스다. 실제 기종은 P1S 기계 프리셋과 결과 3MF에서 각각 검사한다. 각 후보의 설정 파일과 프리셋 출처·SHA-256은 `var/profiles/<profile_id>/1/`에 저장한다. 실제 장착 노즐 지름·재질, 실제 재료 및 색상은 `UNKNOWN`이다. 모든 후보의 `verified`와 `approved`는 `false`다. 0.2/0.6/0.8 mm 노즐이나 다른 소재는 별도 기종·노즐·재료·프리셋 조합을 검증한 뒤 프로파일 버전으로 등록한다.

## 실행 격리와 기록

기본 실행 파일은 `/bambu-studio/BambuStudio.AppImage`다. 신뢰할 수 있는 설치본인 경우 `BAMBUSTUDIO_BIN`으로 선택할 수 있다. 기본 프리셋은 기존 설치의 읽기 전용 시스템 프리셋 캐시에서 찾아 해석하고, 동일한 벤더 프리셋 디렉터리는 `FACTORY_BAMBU_PROFILES_ROOT`로 지정할 수 있다. 실행에는 Xvfb, xauth, Linux Landlock ABI 3 이상, `libseccomp.so.2`가 필요하다.

작업마다 별도의 HOME·XDG·임시 디렉터리와 로컬 가상 디스플레이를 사용한다. 슬라이서 프로세스의 쓰기 범위는 작업 디렉터리이며 소켓은 로컬 UNIX 타입으로 제한한다. AppImage는 추출 후 실행하는 모드를 사용한다. 기존 Stage 4~6 셸 래퍼는 원본 출력 경로에 묶여 있으므로 호출을 생략했다.

입력 STL과 프리셋 SHA-256을 확인한 뒤 각 조합을 실행한다. 결과에서 ZIP CRC, XML 3개, 단일 플레이트 G-code와 동봉 MD5, 기록된 프린터·노즐·재료·프로세스를 검증한다. 출력 시간과 필라멘트 무게는 해당 파일에 대한 공식 CLI `Slicer_Info_Report`에서 추출하며 값이 없으면 비워 둔다.

완료된 후보는 `var/slicing/<product>/<version>/<sku>/<profile>/<profile_version>/completed/`에 `candidate.gcode.3mf`, `slicing.log`, `result.json`을 한 디렉터리 단위로 게시한다. 실패의 로그와 상태는 `runs/<run_id>/`에 남는다. 결과에는 Goal 02 매니페스트 및 STL 해시가 포함되며, 제출 당시 같은 SKU의 검증된 Goal 03 렌더가 있으면 렌더 결과 해시를 함께 기록한다. `compare`는 `var/production/<product>/<version>/` 아래 JSON과 CSV를 작성한다.

`STRUCTURE_VERIFIED_CANDIDATE`는 파일 무결성과 후보 설정 일치를 뜻한다. `physical_print_verified`는 `NO`이며 설계 승인 상태는 매니페스트에 기록된 상태를 사용한다.

## 완료 실행의 AppImage 추출물 정리

```sh
./slicing cleanup DESK-PEN-HOLDER-001 1 DESK-PEN-HOLDER-001-V1-BASE --profile A1-PLA-04
```

기본 동작은 해당 SKU·프로파일 한 건의 미리보기다. 결과의 실행 ID와 추출물 수를 확인한 뒤 같은 명령에 `--apply`를 넣으면 그 실행의 AppImage 추출 디렉터리만 제거한다. 완료된 3MF와 로그를 재검증하고 작업 잠금을 잡은 상태에서 게시된 실행만 선택한다. 활성·실패 실행, 심볼릭 링크, 임의 임시 파일, 원본 모델, 완료 3MF, Manifest, 로그와 검증 근거는 보존한다. Release 파일 목록은 Manifest에 등록된 파일에서 가져온다.

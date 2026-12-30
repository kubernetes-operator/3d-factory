# STATUS — 3d-factory
갱신: 2026-12-30 · 역할: integrator · 브랜치: feature/standardize-2026-12

## 현재
- Goal 10(시험 출력·QA·양산 자격)까지 구현. 2026-11-18 이후 작업은 보존 브랜치 `feature/baseline-2026-12`(26d8a0d, push됨)에만 있고 main은 first commit(ab39a91)뿐이다.
- 펜꽂이 v1 Trial `DRAFT`, 디자인 `PENDING_DESIGN_REVIEW`. A1-04 LAN 진단은 TLS 신뢰 CA 부재로 BLOCKED. 시스템의 실제 출력 명령·MakerWorld 업로드 0건(펜꽂이 A1-04 출력은 운영자 수동, 증빙 확인 대기).

## 다음
- [ ] `feature/baseline-2026-12` → main PR 생성·검토(사용자 승인 후 병합). 이 정규화 브랜치(`feature/standardize-2026-12`)는 baseline 위에 쌓여 있으므로 baseline 병합 후 PR
- [ ] [REQUIRED-INPUTS](REQUIRED-INPUTS.md)의 사용자 입력 확보: A1-04 TLS 신뢰 CA·Access Code 로컬 참조, 실제 장착 노즐·소재, 디자인 승인자
- [ ] 펜꽂이 v1 디자인 검토 → Mac Studio GUI 검수 → Trial 실물 증빙·QA 기록(출력 자체는 운영자 수동)
- [ ] Review 계정 `mac-reviewer` 등록(운영자 직접 비밀번호 입력)
- [ ] 별도 Goal: 현장 파일럿(PLANS 12단계) — 별도 사용자 승인 후 한 대·한 건
- [ ] 후속: 브랜드·사업 소개 홈페이지

## 막힘
- main 병합 승인 대기(baseline 브랜치)
- A1-04 TLS/MQTT: 독립 확인된 CA와 Access Code 로컬 참조 필요(사용자 제공) — BLOCKED
- 실제 출력·양산 승인·MakerWorld 게시: 각각 별도 사용자 승인 필요

## 최근 검증
- 2026-12-30 `python3 -m unittest discover -s tests` (feature/standardize-2026-12 worktree) → PASS (108건)
- 이전 기록: Goal 10 자동 테스트 96건 통과(`var/verification/goal10-verification.json`), Review 서비스 98건 통과(`var/verification/review-service-tests.log`)

## 상세
(이하 기존 "구현 및 검증 현황" 원문)

## 인형의 집과 STL 스무딩

- 기존 인형의 집 요청에 200 × 120 × 240 mm PLA Basic 시제품 키트를 생성했다. 13종 STEP·STL과 ZIP 무결성을 확인했다. 닫힌 STL 솔리드의 정점 이동을 제한하는 스무딩을 추가하고 실제 변환을 확인했다. [작업 절차](PRODUCT-WORKSPACE.md)

## 대기 요청 보완과 브라우저 재생성

- 대기 카드에서 생성할 형상, 가로·세로·높이, 벽·바닥, 소재·용도를 입력해 같은 요청의 CAD를 실행한다. 웹 생성은 뚜껑 없는 사각 상자를 지원한다. 서비스 격리 환경에서 합성 요청의 기본·보강 CAD와 변경 후 v2 생성을 확인했다. [작업 절차](PRODUCT-WORKSPACE.md)

## 모델 보관과 요청 진행

- 보관함과 복원, 사용자 카테고리, 한국어 요청 5,000자 한도와 요청 진행·다음 작업을 운영 웹에 반영했다. 운영 요청 1건은 조건 확인 단계이고 프린터 11대의 관측은 UNKNOWN이다. [사용법](PRODUCT-WORKSPACE.md)

## Review 콘솔 확장

- 상단 카테고리와 하위 필터, 메인 모델 카드와 상세 화면, 프린터 관측·수정, 계정 생성, 이미지 첨부, 입체 도형 CAD 예제를 추가했다. 운영 계정은 `admin`으로 변경하고 기존 비밀번호와 역할을 보존했다. [운영 안내](MAC-REVIEW.md)

## Mac 다운로드와 수동 출력

- Review 웹에서 로그인한 사용자의 STL 다운로드, 디자인·출력 역할의 STEP 다운로드, 독립형 상품 소개 ZIP 다운로드를 지원한다. 운영 펜꽂이 STL과 소개 ZIP, 미인증 HTTP 401을 확인했다. [절차](PRODUCT-WORKSPACE.md)
- 출력은 운영자가 Mac Bambu Studio에서 프린터를 선택한다. MakerWorld 보류를 유지하며 Windows Farm Manager는 단일 프린터 파일럿 후보로 문서화했다. 사업 소개 홈페이지는 후속 과제로 남긴다. [운영 비교](BAMBU-ACCESS.md)

## 제품 작업 공간

- 한국어 디자인 요청, 변형 후보, STL·STEP 리폼, 카테고리 필터와 로그인 기반 제품 소개를 추가했다. 격리 환경에서 상자 기본·보강 CAD와 기존 펜꽂이 STEP의 80% 크기 변경을 검증했다.
- Registry의 프린터 11대와 설치된 Bambu Studio 소재 목록 51종을 웹 출력 검토 요청에 연결했다. Mac Bambu Studio로 인계하는 경로를 사용한다. 직접 시작은 현장에 공식 Fleet Hub 연결이 없어 미검증이다.
- 펜꽂이의 A1-04 수동 출력 성공과 프로젝트 3MF 참조를 운영자 보고로 기록했다. 실제 노즐과 Trial 증빙은 확인 대기다. MakerWorld 게시는 보류다. [작업 공간 절차](PRODUCT-WORKSPACE.md)

## Review 로그인 및 Ubuntu 서비스 운영

- **계정 진단** · 운영 저장소의 `mac-reader`에는 `viewer` 역할이 있고 기존 자격을 유지했다. `mac-reviewer`는 `ACCOUNT_MISSING`으로 확인됐다. 새 계정 등록과 실제 로그인은 운영자의 직접 비밀번호 입력을 기다린다. `check --verify`로 계정 누락과 비밀번호 불일치를 구분할 수 있다.
- **서비스 실행** · `ai-3d-factory-review.service`는 `factory-review` 비-root 계정으로 설치했고 `active`·`enabled`다. `0.0.0.0:8765` 리스너, 재시작 후 PID 교체, journal 기동 기록과 미인증 루프백 HTTP 401을 확인했다. 기본 수동 루프백 실행도 별도 포트에서 확인했다. 전체 IPv4 범위가 제시되어 운영 접속에는 기존 SSH 터널 경로를 적용했다. 사내 주소 직접 요청은 차단됐고 방화벽 설정은 변경하지 않았다.
- **권한 및 회귀** · 서비스 마운트 격리 환경에서 펜꽂이 생산 후보 4건과 Trial 1건을 읽었다. 디자인은 `PENDING_DESIGN_REVIEW`로 유지됐고 SQLite 무결성 및 외래 키 검사에 통과했다. 인증·역할·CSRF 검증을 포함한 **98개 테스트가 통과**했다. 로그는 `var/verification/review-service-tests.log`에 있다. [서비스 및 계정 절차](MAC-REVIEW.md)

## Goal 10 · 시험 출력, 품질 검사 및 양산 자격

- **시험 출력 관리** · `factory trial`과 Mac 검토 웹의 시험 출력·QA 탭을 추가했다. 디자인·3MF·프리셋 해시와 Registry·Queue·Print Release·Mac Studio 게이트를 확인한다. 운영자가 확인한 실제 시작, 종료, 사용 3MF와 소재·결과를 기록한다. 실제 장비 전송은 없다.
- **품질·별도 승인** · 운영자가 정한 허용 오차, 육안 기준 및 필수 사진을 사용한다. 실물 사진의 형식과 SHA-256을 검증해 Trial과 연결하며, 알려진 렌더와 일치하면 거부한다. 실패 및 수정 요청을 설계·프로파일 해시에 연결한다. 양산 자격은 별도 승인이고, MakerWorld의 비공개 QA 참조와 게시 사진·승인도 분리한다. [절차](TRIAL-PRINT.md)
- **실제 펜꽂이 초안** · `DESK-PEN-HOLDER-001-V1-TRIAL-01`은 `DRAFT`다. A1-04/0.4 mm/PLA/0.20 mm 후보만 연결했다. 실제 장착 확인, 출력 결과, QA 통과 및 양산 승인은 없다. 디자인은 `PENDING_DESIGN_REVIEW`이며 출력·게시 인계는 차단 상태다. 로컬 Firefox에서 초안과 읽기 전용 접근을 확인했다.
- **자동 테스트 96건 통과** · 신규 6건과 기존 회귀 90건. 실제 운영 Queue·승인·예약·관측 및 이전 감사 기록의 지문을 대조했고 SQLite 무결성을 검사했다. 실제 출력 명령과 MakerWorld 업로드는 0건이다. 근거는 `var/verification/goal10-verification.json`, `goal10-full-tests.log`, `goal10-browser/result.json`에 있다. [필요 입력](REQUIRED-INPUTS.md)

## Review 계정 비밀번호 길이

- `factory review user`의 생성·변경 정책을 줄바꿈 없는 8~256자로 갱신했다. salt와 scrypt 저장 방식 및 기존 인증 경로를 유지했다. 경계값과 기존 해시 인증 테스트 2건, 기존 회귀 88건을 포함해 90건이 통과했다. [계정 설정](MAC-REVIEW.md)

## A1-04 Registry 바인딩 및 LAN 읽기 전용 진단

- **A1-04 바인딩 완료** · 운영자가 장비 화면의 IP·시리얼 일치와 적용을 승인했다. CSV와 이전 매핑의 지문을 대조한 뒤 기존 CLI로 A1-04의 식별 확인과 Registry IP를 기록했다. 기존 장치 참조를 유지하고 Cloud 확인은 별도 감사 항목으로 남겼다. 다른 10대, Queue·승인·예약·관측 및 이전 감사 이력을 보존했다. 근거는 `var/verification/a1-04-binding-result.json`에 있다.
- **라우팅·포트 성공, TLS BLOCKED** · 승인된 A1-04 단일 주소에서 `DIRECT_ROUTE`, ICMP `NETWORK_REACHABLE`, TCP 8883 `PORT_OPEN`을 관측했다. 독립적으로 신뢰한 CA 파일이 없어 `MISSING_LAN_TLS_TRUST`에서 중단했다. MQTT 인증과 구독은 미실시이며 `TELEMETRY_NOT_VERIFIED`다. 근거는 `var/verification/a1-04-lan/result.json`에 있다.
- **테스트 88건 통과** · SQLite 무결성과 외래 키 검사도 통과했다. 프린터 제어, MQTT request 발행, MakerWorld 업로드는 0건이다. [후속 입력](REQUIRED-INPUTS.md)

## 운영 장비 매핑 적용 및 A1-04 파일럿

- **운영 매핑 11건 적용** · 별칭·기종·시리얼 중복·Registry 충돌을 검증했다. 교체가 없는 미리보기를 사용자에게 제시하고 명시적 승인 후 같은 입력에만 기존 CLI를 적용했다. 작업·승인·예약·소재·관측과 이전 감사 이력을 전후 대조했다. 재검토에서 미적용 변경 0건이며 SQLite 무결성·외래 키 검사도 통과했다. 근거는 `var/verification/mapping-activation-result.json`에 있다.
- **A1-04 BLOCKED** · CSV의 IP는 후보값이며 Registry의 IP가 아직 등록되지 않았다. 식별 확인과 Cloud 상태도 미확인이다. 라우팅·TCP 8883·TLS 및 MQTT는 실행 전 차단됐고 관측은 `TELEMETRY_NOT_VERIFIED`다. 근거는 `var/verification/mapping-activation-a1-04.json`에 있다. [필요 입력](REQUIRED-INPUTS.md)
- **Goal 09 재검증** · 인증된 WSGI 요청에서 실제 펜꽂이 v1 목록, PNG·STL, 후보 4건과 릴리스 2건을 확인했다. 두 릴리스 인계는 차단 상태다. Mac GUI는 `PENDING_MAC_REVIEW`다. 전체 테스트 **88건 통과**. 서버 외부 공개, 실제 출력 전송 및 MakerWorld 업로드는 0건이다. 근거는 `var/verification/mapping-activation-goal09.json`과 `mapping-activation-tests.log`에 있다.

## Goal 09 · Mac 디자인 검토와 Release 승인 웹

- **로컬 웹 구현** · `factory review`가 Ubuntu 루프백에서 동작한다. Mac은 인증된 SSH 포트 포워딩과 검토 계정으로 접근한다. 읽기, 디자인, 출력 인계, 게시 권한을 구분하고 동일 출처 승인 요청과 파일 경로를 서버에서 검증한다. [시작·권한](MAC-REVIEW.md)
- **실제 펜꽂이 읽기 검증** · `DESK-PEN-HOLDER-001` v1의 검증 PNG·STL, 치수·필렛, 네 생산 후보와 두 릴리스 초안을 연결했다. Ubuntu 로컬 Firefox에서 실제 STL 회전·확대, 후보 화면과 릴리스 화면을 확인했다. 검증 환경은 Canvas 2D 소프트웨어 렌더러를 사용했다. 운영 Mac SSH 연결과 계정 생성은 미실시다.
- **승인과 증빙** · 기존 검토 SHA-256을 사용해 디자인 승인과 출력·게시 승인을 구분한다. Mac Studio 확인 기록은 후보 3MF 및 프로파일 해시에 결합한다. MakerWorld 입력은 렌더와 실물 사진을 구분하며 초안 수정 시 이전 릴리스를 대체해 인계를 차단한다. 승인·철회와 수동 게시 URL은 기존 감사 흐름에 연결한다.
- **전체 테스트 88건 통과** · 신규 웹 5건과 기존 83건. 인증과 권한, 동일 출처 확인, 읽기 전용 미리보기, 버전 비교, Mac Studio 기록, 해시 변조, 디자인·릴리스 철회, 미승인 ZIP 차단과 게시 초안 변경을 시험했다. 실제 펜꽂이는 `PENDING_DESIGN_REVIEW`이며 두 초안의 인계는 차단 상태다. 실기 출력·외부 업로드 0건이다.
- 검증 근거는 `var/verification/goal09-browser/result.json`, `goal09-real-model.json`, `goal09-full-tests.log`에 있다. [남은 입력](REQUIRED-INPUTS.md)

## 인벤토리 11대, A1-04 LAN 파일럿 및 펜꽂이 Release QA

- **인벤토리 정정** · A1 7대, P1S 2대, P2S 1대, X2D 1대다. 실제 Registry에 A1-07만 추가했다. 기존 장비 행 10개와 작업·승인·예약·소재·매핑·관측 행을 전후 대조했다. SQLite 무결성과 외래 키 검사 통과, 재실행에서 추가 변경 0건이다. Mock 11대와 11행 예제·현장 CSV를 검증했다. 실제 값이 있던 CSV는 소유자 전용 `var/gateway/studio-device-mapping.csv`에 보존했다. [매핑 절차](DEVICE-MAPPING.md)
- **A1-04 실기 BLOCKED** · 현장 행에 IP 후보는 있으나 시리얼과 장치 식별 확인이 없고 Registry IP도 미등록이다. 매핑을 적용하지 않았다. 라우팅·TCP 8883·TLS·MQTT 수신은 미실시다. A1-04 LAN 경로는 등록 IP와 승인된 매핑 IP, 시리얼 지문과 인증정보를 대조한다. [LAN 절차](A1-WIFI-PILOT.md) · [필요 입력](REQUIRED-INPUTS.md)
- **펜꽂이 수치 QA** · v1 STEP·STL·BLEND·PNG 해시와 네 후보 3MF를 재검증했다. 0.20 mm 레이어 중심 500곳에서 형상 단면을 검사했다. 칸막이 구간 477개 레이어에서 네 후보 모두 6개 접합부 인근의 압출 끝점을 확인했다. Z=2.2 mm 브리지, Floating vertical shell 37–38구간, 베드 접촉 약 9,410 mm², 서포트·브림 경로 0건을 기록했다. 실제 강도·서포트 적합성은 미검증이다.
- **Release QA** · 펜꽂이 v1의 출력 초안 1건, MakerWorld 초안 1건의 파일, 해시, 승인 상태 및 필요한 사용자 입력을 `var/verification/pen-holder-release-qa.json`·`.md`에 기록했다. 두 인계 모두 차단 상태이며 실제 출력·게시·ZIP 인계는 0건이다.
- **임시 추출물 정리 및 자동 검증** · `slicing cleanup`은 단일 게시 실행의 AppImage 추출물만 선택한다. 운영 데이터는 미리보기만 실행했다. 신규 3건과 회귀 80건, 총 **83건 통과**했다. 근거는 `var/verification/fleet11-continuity.json`, `fleet11-a1-04-pilot.json`, `fleet11-release-qa-tests.log`에 있다. [정리 절차](SLICING.md)

## 펜꽂이 v1 생산 후보 및 Release 초안

- **CAD 무결성 확인** · 기존 `DESK-PEN-HOLDER-001-V1-BASE`의 STEP·STL·BLEND·PNG와 매니페스트의 SHA-256을 대조했다. STEP/STL을 재측정해 120 × 80 × 100 mm, 단일 STEP 솔리드, 수밀 STL, 칸막이 3개·공간 4개, 실제 R8/R0.35 형상을 확인했다. 실행 전후 CAD 및 읽기 전용 원본 지문이 일치했다.
- **실제 CLI 후보 4/4 통과** · Bambu Studio 02.09.01.70의 A1·P1S·P2S·X2D PLA 0.4 mm 후보는 ZIP CRC, G-code MD5, 기계·노즐·필라멘트·공정 프리셋, 파일 해시 및 빌드 영역 검증을 통과했다. 예상 시간과 재료는 A1 15,008.5초/166.603g, P1S 12,567.3초/166.625g, P2S 12,836.1초/166.516g, X2D 12,656.1초/166.516g이다. 첫 Xvfb 로컬 소켓 실패는 승인된 격리 실행으로 해결했다.
- **출력 적합성 수치 검토** · 평면 접촉 면적 약 9,410 mm²와 Z=0 정방향 배치, 0.20 mm 레이어 500개, 서포트·브림 경로 0건을 확인했다. Z=2.2 mm의 브리지 및 `Floating vertical shell` 구간은 Mac Studio에서 검토할 항목이다. 상세 보고서는 `var/production/DESK-PEN-HOLDER-001/1/printability-review.md`와 JSON에 있다.
- **로컬 출력·게시 초안** · Mac용 초안에 STEP·STL·PNG·BLEND·네 후보 G-code 3MF·프로파일 요약·해시·체크리스트를 넣었다. 별도 A1 편집용 3MF를 Linux CLI에서 내보내고 다시 열어 동일 메시·배치를 검증했다. 재슬라이스 추정치 차이는 +17.3초, +0.006g이다. Mac GUI와 MakerWorld 수락은 미검증이다. MakerWorld에는 한·영 소개, STL, 렌더 미리보기와 편집 프로젝트를 넣었다. STEP 공개는 사용자가 선택한다. [인계 절차](RELEASES.md)
- **승인 차단 및 회귀** · 디자인은 `PENDING_DESIGN_REVIEW`이며 출력·게시 초안은 각각 `PRINT_RELEASE_REVIEW`, `PUBLICATION_REVIEW`다. 후보 승인과 실물 검증 플래그는 기존대로 유지했다. 두 초안의 ZIP 인계가 차단됐고 재실행은 후보 4건과 초안 2건의 기존 ID를 반환했다. 신규 1건과 기존 회귀 79건을 합쳐 **80건 통과**했다. 실제 출력 및 게시 0건이다. 검증 근거는 `var/verification/pen-production-final-verification.json`와 `pen-production-tests.log`에 있다. [남은 입력](REQUIRED-INPUTS.md)

## Pen Holder CAD Generator 및 A1 실장비 파일럿

- **펜꽂이 CAD 생성 완료** · 원본 요청 `DESK-PEN-HOLDER-001` v1에서 검토용 STEP·STL·BLEND·PNG를 생성했다. 기존 DesignSubmission·Variation·Manifest와 연결했고 업로드 원문과 제품 파라미터를 보존했다. 치수와 구성을 `DRAFT`, 매니페스트를 `PENDING_DESIGN_REVIEW`로 기록했다. [생성 및 측정 방법](PEN-HOLDER-GENERATOR.md)
- **실제 형상 검증 통과** · 120 × 80 × 100 mm, 외벽 2.4 mm, 바닥 3.0 mm, 칸막이 2.4 mm 세 개와 27 mm 공간 네 개를 각각 측정했다. STEP은 한 솔리드이고 STL은 하나의 연결된 수밀 체적이다. STL 단면에서 외부 수직 모서리 R7.9996, 상단 안팎·바닥 외곽·칸막이 윗 모서리 R0.35와 평면 베이스 약 9,410 mm²를 확인했다. 파일과 매니페스트의 SHA-256을 대조했다. 결과는 `var/verification/pen-holder-v1-sha256.json`에 있다.
- **A1-01 실기 BLOCKED** · Registry에 IP·장치 식별 참조와 Cloud 확인이 없고, 매핑도 `REGISTERED` 단계에 머물러 있다. 미적용 현장 표에서 앞서 전달된 주소는 A1-04 행에 있으며, A1-07을 포함한 11행은 기존 10대 규격과 다르다. 표는 보존했다. 현재 Goal에서는 실기 라우트·TCP 8883·TLS·MQTT를 실행하지 않았다. 기기 펌웨어·상태·AMS는 `UNKNOWN`이며 `TELEMETRY_NOT_VERIFIED`다. [LAN 절차](A1-WIFI-PILOT.md) · [필요 입력](REQUIRED-INPUTS.md)
- **운영 경계** · 실제 프린터 제어, MQTT 발행, 외부 업로드 및 자동 승인 0건. A1 판정 근거는 `var/verification/pen-holder-a1-pilot.json`에 있다.
- **테스트 79건 통과** · 신규 2건과 기존 회귀 77건. 합성 기본형·넓은형의 CAD 생성, 필렛과 수납 공간 측정, 해시 변조 차단과 외부 원본 보존을 검증했다. 장비 매핑 회귀는 현장 주소가 포함된 작업 파일 대신 합성 CSV로 재현했다. 로그는 `var/verification/pen-holder-full-tests.log`에 있다.

## Design Intake 경로 수정 및 A1 Wi-Fi 파일럿

- **입력 경로** · 기존 `./design` 실행 파일의 SHA-256과 CLI 동작을 대조했다. 표준 경로를 `var/design/inbox/`로 바꿨고, 기존 DesignSubmission v1과 MAC-DESK-BOX 등록 데이터를 조회했다. 업로드된 `DESK-PEN-HOLDER-001` v1을 원문과 함께 접수해 `NEEDS_NEW_GENERATOR`로 기록했다. 실제 제품 CAD 생성은 0건이다. [접수 절차](DESIGN-INTAKE.md) · [생성기 계획](PEN-HOLDER-GENERATOR.md)
- **Ubuntu 라우팅 확인 · 실기 BLOCKED** · 입력한 A1 주소에 대해 승인된 커널 라우트 조회가 `DIRECT_ROUTE`를 반환했다. A1-01 레지스트리의 IP와 장치 식별 참조가 비어 있어 `MISSING_REGISTERED_DEVICE_ADDRESS`에서 차단됐다. ICMP, TCP 8883, TLS 및 MQTT 실기 수신은 미검증이고 저장 관측은 `TELEMETRY_NOT_VERIFIED`다. 추적 근거는 `var/verification/a1-wifi-route.json`과 `a1-wifi-observation.json`에 있다.
- **선택적 구독 구현** · 검증된 TLS와 등록된 장치만 정확한 report 토픽으로 구독한다. MQTT 인증 거부·구독 거부·오래된 관측·무응답은 차단한다. LAN 관측은 HTTPS와 Mock에서 분리했다. Cloud·Developer Mode·네트워크 설정 변경, 프린터 명령, 업로드는 0건이다. [LAN 진단](A1-WIFI-PILOT.md) · [필요 입력](REQUIRED-INPUTS.md)
- **자동 검증 77건 통과** · 신규 12건과 기존 65건. 표준 인박스, 기존 스키마, 펜꽂이 생성 차단, 미등록·불일치 주소, TCP·TLS·MQTT 실패, report 토픽 제한 및 TTL을 검증했다. 검증 전후 운영 Registry와 대기열·승인·예약 및 관측 행이 일치했다. 근거는 `var/verification/intake-a1-wifi-full-tests.log`와 `a1-wifi-registry-check.json`에 있다.

## Goal 08 · 한국어 디자인 요청과 Release Manager

- **구현 완료** · 한국어·JSON 설계 접수, 검토된 Codex/LLM JSON 선택 입력, 원문·버전 보관, 미확정 조건 처리, open_top_box CAD·Variation, 기존 GPU 렌더 및 후보 슬라이스 검증 연동을 구현했다. 기존 대기열 작업과 승인된 읽기 전용 장비 관측을 연결할 수 있다.
- **Release와 승인** · Mac 출력 인계와 MakerWorld 게시 초안을 만들고, 디자인·출력 인계·게시 승인 및 철회를 각 목적과 파일 해시에 결합한다. MakerWorld 게시 인계는 수동 웹 업로드와 사용자가 신고한 모델 URL 기록을 지원한다. Mac Studio 프로젝트가 없을 때 STL 수동 가져오기 안내를 제공한다.
- **실제 파일 검증** · MAC-DESK-BOX v1 기본형·넓은형·강화형에 출력용과 게시용 초안 각 3건을 작성했다. STEP/STL 세 쌍과 한국어 신규 상자 한 쌍의 치수와 체적, 단일 STEP 솔리드, watertight STL을 다시 검사했다. 네 프린터 모델의 G-code 포함 후보 3MF 12건, 생산 추정치, 대기열 작업 3건, 기본형 CUDA 렌더와 나머지 두 변형의 CAD 렌더를 대조했다. 새 한국어 요청의 생성, 미정 입력의 `NEEDS_INPUT`, 원통형 요청의 `REJECTED`를 확인했다.
- **실제 인계 BLOCKED** · 사용자 디자인 및 목적별 승인, Mac Studio 프로젝트 호환성 확인, MakerWorld 실물 사진·출력 기록·라이선스·공개 파일 선택이 필요하다. 6개 초안의 미승인 ZIP 인계가 차단됐다. 후보 프로파일은 `verified=false`, `approved=false`, `physical_print_verified=NO`다. 실제 프린터 전송·MakerWorld 업로드·Kubernetes 작업은 0건이며 Release 검증 전후 운영 대기열 DB의 SHA-256이 일치했다.
- **자동 검증 65건 통과** · 신규 9건과 기존 회귀 56건. 설계·출력·게시 승인 분리, G-code 아카이브와 Studio 프로젝트 구분, 라이선스 및 사진 게이트, 파일 변조, 철회·감사, 중복 생성, 실패 후 재시도와 Goal 02~07B 전체 회귀를 검증했다. 승인 후 ZIP 인계와 게시 URL 기록의 성공 경로는 합성 입력으로 확인했다.

실행 근거는 `var/verification/goal08-full-tests.log`, `goal08-example-summary.json`, `goal08-geometry.json`, `goal08-queue-unchanged.log`에 있다. [사용법](RELEASES.md) · [미확정 입력](REQUIRED-INPUTS.md)

## Goal 07B · Bambu Device Group Mapping

- Studio 목록의 10대 별칭 CSV/JSON 검증, 기존 Registry의 일치 검사, 중복 시리얼 차단, 변경 미리보기, 명시적 적용 및 상태 표시를 구현했다. UNKNOWN 값은 기존 매핑을 지우지 않는다.
- 실제 식별·IP 등 원문은 운영자 소유의 `var/gateway/` 입력 파일에만 둔다. Registry에는 불투명 참조와 키 기반 지문을 연결한다. 실제 정보 미입력 상태에서 예제 10행을 검증·미리보기했으며 운영 데이터에는 합성 매핑을 적용하지 않았다.
- 신규 7건과 회귀 49건, 총 **56건**이 통과했다. 합성 시리얼 10건의 적용, 교체·미리보기 충돌·UNKNOWN·Git 제외·상태·무통신을 확인했다. Fleet Hub는 공식 지원을 문서화하고 비활성 처리했다. Cloud/Handy, 기존 승인·원본 상태에 변경이 없다.

[입력 및 공식 API 검토](DEVICE-MAPPING.md) · [필요 입력](REQUIRED-INPUTS.md). 검증 결과는 `var/verification/goal07b-*`에 있다.

## Goal 07 · 현장 설정 및 A1-01 연결 진단

- **구현 완료** — `site config validate`, `site devices`, `site preflight`, `site connectivity`, `site diagnostics`. 등록 A1-01과 중계기 주소의 binding, 승인 CIDR 내 DNS, 단일 주소 라우팅 및 포트, TLS 체인·호스트, 인증·상태 응답을 단계별로 구분한다. 기존 Goal 06 HTTPS GET 전송기와 관측·TTL·감사를 재사용한다. 연결 성공만으로 관측 성공을 부여하지 않는다.
- **실기 BLOCKED** — A1-01에 주소와 식별 참조가 없고 로컬 중계기 설정도 없었다. `--probe` 진단은 `MISSING_REGISTERED_DEVICE_ADDRESS`에서 중단됐다. Ubuntu에서 프린터 LAN 접근 가능 여부 및 현장 중계기 존재는 미확인이다. 실제 DNS·포트·TLS·상태 조회는 대상 정보 부재로 시작하지 않았다.
- **테스트 49건 통과** — 신규 7건과 Goal 02~06 회귀 42건. 미등록·범위 밖 주소, DNS·라우팅·TCP·TLS·인증 실패, 연결 후 API 부재, 장비 식별 불일치, 확정 IP 고정 및 개인정보 마스킹을 포함한다. 합성 응답으로만 성공 경로를 확인했다. 기존 대기열 3건은 `BLOCKED`이고 실제 출력 명령은 0건이다.
- **배치 결정 보류** — 승인된 소스가 Ubuntu에서 직접 접근 가능한지 확인한 뒤 별도 현장 Gateway가 필요한지 판단한다. 새 서버·컨테이너 및 제조사 지원이 확인되지 않은 어댑터는 추가하지 않았다. Cloud/펌웨어/장비 설정, Kubernetes, 기존 CAD·3MF 및 출력 승인 필드는 유지했다.

실행 근거는 `var/verification/goal07-*`에 저장했다. [현장 설정 예제](../config/site.monitor.example.json) · [진단 및 배치 절차](PRINTER-MONITORING.md) · [공식 지원 검토](BAMBU-ACCESS.md) · [필요한 입력](REQUIRED-INPUTS.md)

## Goal 06 · 프린터 읽기 전용 모니터링

- **구현 완료** — 등록된 별칭만 열거하는 CLI 8개, 분리된 Mock 관측 저장소와 승인된 HTTPS 중계기 GET 전송기, 신뢰 체인·호스트 검증, 소유자 전용 인증 파일, 장비 식별·관측 시각 검증, 장비별 잠금·재시도·백오프·TTL, 상태 변경 감사와 필드별 출처를 구현했다. 관측은 수동 레지스트리와 분리했고 대기열은 오프라인·오류·만료·미확인 및 수동 정보 충돌을 차단한다.
- **자동 테스트 42건 통과** — 신규 8건과 Goal 02~05 회귀 34건. A1/P1S/P2S/X2D Mock 10대, 중복 수집·오프라인 후 재연결, 주소 부재·인증 오류·타임아웃, TTL·충돌·감사, TLS 강제·리디렉션 거부·GET 전용, 인증정보 마스킹, 기존 승인 게이트 유지가 포함됐다. CLI 8개를 각각 `--mock --all`로 확인했다.
- **A1-01 실기 미검증 · BLOCKED** — 로컬 사전 점검이 `MISSING_REGISTERED_DEVICE_ADDRESS`를 반환했다. 실제 주소·식별 참조·승인된 HTTPS 상태 중계기가 없고 Ubuntu에서 장비 LAN에 접근 가능한지 확인되지 않았다. 실제 기기 접속 및 장비 상태 관측은 0건이다. Mock 결과는 분리했으며 실제 출력 명령도 0건이다.
- **후속 검증** — 승인된 중계기 경로와 장비 식별·TLS 신뢰·최소 권한을 확인한 뒤 A1-01 한 대만 검증한다. 기존 원본, CAD 및 3MF, 승인 필드와 장비 설정은 유지했다.

[사용 및 연결 절차](PRINTER-MONITORING.md) · [제조사 기능 비교](BAMBU-ACCESS.md) · [현장 입력](REQUIRED-INPUTS.md). 로그와 사전 점검 결과는 `var/verification/goal06-*`에 있다.

## Goal 05 · Printer Registry 및 Print Queue

- **구현 완료** — 수동 장비 레지스트리와 AMS·외부 스풀 소재 등록, SQLite WAL 대기열, 추천과 승인·예약 분리, 조합별 해시 재검증, 일곱 승인 게이트의 만료·철회·중복·감사, 격리 Mock Gateway. 오프라인 DB는 `var/queue/factory.sqlite3`다.
- **실제 산출물 연동** — A1 6대·P1S 2대·P2S 1대·X2D 1대 별칭을 초기화하고 미확인 시리얼·IP·펌웨어·소재는 `UNKNOWN`으로 유지했다. Goal 02의 BASE·WIDE·REINFORCED 요청 3건에 Goal 04 후보 4개씩을 연결했다. 총 12개 3MF와 매니페스트 해시, 생산 비교, BASE의 Goal 03 렌더 참조를 사용했다. 세 작업 모두 미승인 후보로 인해 10대 각각에서 거부됐으며 추천·예약은 0건이다.
- **검증 통과** — 신규 10건과 Goal 02~04 회귀 24건을 합쳐 34건 통과. 잘못된 기종·노즐·재료·빌드 영역, 확인되지 않은 잔량 및 부족, 오프라인·점유, 해시 변조, 중복·동시 예약, 승인 철회·만료·변경, 프로세스 중단 후 트랜잭션 복구, 감사 변경 거부 및 네트워크 소켓 생성 0회를 시험했다. 원본 테스트 전후 경로·메타데이터 및 검증 해시가 일치했다.
- **외부 전송 0건** — Mock의 일곱 승인 후 예약만 확인했다. 실제 프린터 조회, 로그인, 전송, 펌웨어 및 Kubernetes 변경은 수행하지 않았다. Goal 04의 `verified=false`, `approved=false`, `physical_print_verified=NO`를 재확인했다.

실행 증거는 `var/verification/goal05-*.json` 및 `goal05-tests.log`에 있다. 다음 단계는 제조사 지원 방식과 권한이 확인된 기기 한 대의 읽기 전용 상태 검증이다. [CLI 사용법](PRINT-QUEUE.md) · [제조사 지원 범위](BAMBU-ACCESS.md) · [필요한 현장 정보](REQUIRED-INPUTS.md)

## Goal 04 · Bambu Studio 후보 슬라이싱

- **Stage 4~6 및 8 조사** — Stage 4는 검증된 프로파일을 요구하는 배치 진입점이고 Stage 4.1은 벤더 `inherits`와 `include`를 해석한다. Stage 6의 `stage6-profile.sh`, `stage6-candidate-slice.sh`, `stage6-compare.sh`는 각각 프리셋 해석, 모델별 후보 슬라이스, 비교를 실행하며 출력 경로가 원본에 고정돼 있다. 새 작업자는 Stage 4.1 리졸버, Stage 6의 아카이브 검사, Stage 5 `collect-production.py`의 공식 CLI 추정치 파서만 재사용한다. Stage 8의 비교 형식을 기반으로 SKU·프로파일·출력 시간·필라멘트·입력/출력 해시·물리 검증 상태를 기록한다.
- **구현 완료** — `slicing preflight/profiles/submit/status/verify/batch/compare`, 버전 지정 후보 프리셋 및 공급원 해시, CAD ArtifactManifest와 STL 해시, 같은 SKU의 검증된 Goal 03 결과 참조, 조합별 잠금·재시도·원자적 게시, CSV·JSON 생산 비교.
- **환경 및 실제 검증** — 기본 샌드박스에서 Xvfb가 UNIX 소켓을 바인딩하지 못했다. 승인된 재실행에서 Xvfb·xauth와 AppImage 추출 실행이 통과했다. 슬라이서는 작업 디렉터리만 쓰도록 Landlock을 적용하고 비로컬 소켓 생성은 seccomp로 차단했다. Bambu Studio CLI `02.09.01.70` 및 AppImage SHA-256 `668dabb1be53c758189ed6bc89935285dea5e0af46216546b1bafd6882e9aff0`를 기록했다.
- **실제 후보 12/12 통과** — `BASE × A1-PLA-04`를 먼저 실행한 뒤 나머지 11개를 실행했다. 입력 STL 및 출력 3MF SHA-256, ZIP CRC, XML 3개, 단일 플레이트 G-code와 동봉 MD5, 내장 기계·노즐·필라멘트·프로세스 설정이 모두 일치했다. 12건 모두 공식 CLI 로그에서 양의 시간·무게 추정치를 가져왔고, 재실행에서 12건 모두 `REUSED`였다. BASE의 네 결과에 Goal 03 렌더 해시를 연결했다.
- **자동 테스트 24건 통과** — Goal 04 7건과 Goal 02·03 회귀 17건. 오매핑과 프로파일 승인 플래그 변경 거부, 3MF CRC·XML·G-code MD5 손상, STL 및 렌더 링크 해시 변조, 모의 12건 배치, 실패 후 재실행, 동시 중복 및 오프라인 쓰기 범위를 검증했다. 모의 테스트 전후 원본 메타데이터와 해시가 일치했고, 실제 실행 검증 시 최초 사전 점검보다 ctime이 최신인 원본 항목은 0개였다.

### 실제 생산 추정

| 변형 | 기종 | 예상 출력 시간 (초) | 예상 필라멘트 (g) |
| --- | --- | ---: | ---: |
| BASE | A1 | 5569.67 | 62.888 |
| BASE | P1S | 4790.36 | 62.9099 |
| BASE | P2S | 4777.52 | 62.8147 |
| BASE | X2D | 4654.7 | 62.8121 |
| WIDE | A1 | 6972.29 | 86.3266 |
| WIDE | P1S | 6081.38 | 86.3469 |
| WIDE | P2S | 6118.61 | 86.2518 |
| WIDE | X2D | 6014.21 | 86.2518 |
| REINFORCED | A1 | 5855.25 | 66.8217 |
| REINFORCED | P1S | 5030.79 | 66.8421 |
| REINFORCED | P2S | 5032.7 | 66.7484 |
| REINFORCED | X2D | 4914.91 | 66.7484 |

결과는 `var/slicing/MAC-DESK-BOX/1/`의 각 조합별 `completed/`에서 확인할 수 있다. 생산 비교 JSON과 CSV는 `var/production/MAC-DESK-BOX/1/`에 저장했다. 후보는 모두 `verified=false`, `approved=false`, `physical_print_verified=NO`이며, 실제 장착 노즐과 필라멘트는 `UNKNOWN`이다. 디자인 승인 상태는 `PENDING_DESIGN_REVIEW`로 유지했다. 프린터 로그인·전송 및 Kubernetes 작업은 실행하지 않았다. [사용법](SLICING.md) · [필요한 운영 정보](REQUIRED-INPUTS.md) · [후속 계획](../PLANS.md)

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

## Goal 01 당시 기반 상태와 미해결

- **완료** — 디렉터리, Git main 초기화, 제외 규칙, 개발 규칙, 플랫폼 목표, 단계별 완료 조건, 인터페이스 및 환경 설정 예제.
- **확인 필요** — 정식 원본 경로. 후보 존재와 구현 상태는 확인했으며 지정 원본에 대한 직접 검증은 경로 부재로 차단됐다.
- **미검증** — 실제 Bambu Studio 재슬라이싱과 GUI 검수, 라이브 CUDA 재실행, 물리 출력과 장비 접근. 이번 검증에 프린터 전송이나 인프라 변경은 포함하지 않았다.
- **미구현** — Mac 인수 어댑터, Variation 계약, 통합 작업 대기열·산출물 레지스트리, Gateway·원격 승인 및 현장 인벤토리. 다음 Goal에서는 오프라인 인수와 CAD/Blender를 연결한다. [구현 계획](../PLANS.md) · [필요한 환경 정보](REQUIRED-INPUTS.md)

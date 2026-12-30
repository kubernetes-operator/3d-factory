# Bambu Studio 장비 목록 매핑

Bambu Cloud 계정에 연결된 장비 목록은 제조사의 Cloud/Handy 인벤토리다. Studio의 Multi-device는 그 설치본에서 장비를 선택해 보는 UI이며 버전이나 기종에 따라 표시 범위가 달라질 수 있다. 이 프로젝트의 **로컬 장비 그룹**은 그 UI에서 운영자가 직접 확인한 정보를 A1-01~07, P1S-01~02, P2S-01, X2D-01에 대응시킨다. 이 매핑은 Bambu 계정 바인딩에 영향을 주지 않는다. [Studio Multi-device 문서](https://wiki.bambulab.com/en/software/bambu-studio/multi-device-management)

## 운영자 입력

1. 기존에 연결된 Bambu Studio에서 Multi-device 목록을 연다. 목록에 나타나지 않는 장비는 같은 계정의 Device 선택 화면에서 보완한다. 기종과 표시 이름을 확인하고, 시리얼·펌웨어는 개별 장비의 정보 화면 또는 장비 자체에서 대조한다. 표시 이름이나 목록 순서로 시리얼을 추정하지 않는다.
2. [11대 CSV 예제](../config/device-mapping.example.csv)를 처음 사용할 때 `install -m 600 config/device-mapping.example.csv var/gateway/studio-device-mapping.csv`로 복사한다. 현장에서 확인한 필드만 입력한다. IP가 화면에 나오지 않으면 `UNKNOWN`으로 둔다. 시리얼과 별칭을 직접 대조했을 때만 `identity_verified=true`를 기록한다.
3. 입력은 소유자 전용 파일로 `var/gateway/` 바로 아래에 둔다. JSON도 지원한다. 동일한 필드명을 가진 11개 객체의 배열이며 `identity_verified`는 JSON 불리언이다. 모르는 문자열 필드는 `UNKNOWN`으로 둘 수 있다.

```bash
./factory mapping validate var/gateway/studio-device-mapping.csv
./factory mapping preview var/gateway/studio-device-mapping.csv
./factory mapping import var/gateway/studio-device-mapping.csv --apply --preview-token PREVIEW_TOKEN
./factory mapping status
```

미리보기에는 변경될 필드명과 기존 값 교체 여부만 나온다. 적용 전 입력 또는 Registry가 변경되면 새 미리보기가 필요하다. 기존에 매핑된 값이나 수동 식별 참조를 교체할 때는 `--replace`도 지정한다. `UNKNOWN`은 적용된 값을 지우지 않는다. 시리얼을 교체하면 Registry의 불투명 참조가 바뀌므로 해당 장비의 연결 설정과 신원을 다시 확인한다.

실제 시리얼, 표시 이름, IP·펌웨어 입력값은 작성한 로컬 파일에만 저장한다. Registry에는 별칭, 불투명 참조, 키를 사용한 필드 지문만 연결한다. 적용한 로컬 입력 파일을 장비 정보의 근거로 유지한다. 입력 파일·키·장비 정보는 Git에서 제외한다. 매핑 자체는 기존 Registry IP, 연결 모드 및 승인 필드를 수정하지 않는다. IP·펌웨어가 입력돼도 연결 권한이나 현장 상태가 확인된 것으로 보지 않는다.

| 상태 | 의미 |
| --- | --- |
| REGISTERED | 별칭이 있고 수동 매핑 신원이 아직 확인되지 않았다. |
| IDENTITY_VERIFIED | 운영자가 시리얼을 대조했으며 IP가 미입력이다. |
| CONNECTION_PENDING | 신원 대조와 IP 입력을 마쳤고 실제 상태 관측을 기다린다. |
| MONITORING_ACTIVE | 해당 참조에 대해 신선한 실제 온라인 관측이 있다. |
| BLOCKED | Registry와 식별 참조가 달라졌거나 관측이 실패·만료되었거나 수동 정보와 충돌한다. |

## 공식 연동 범위

| 방식 | Goal 07B에서 사용할 수 있는 범위 |
| --- | --- |
| Bambu Studio Multi-device | Cloud 연결을 유지하면서 운영자가 장비 정보를 확인한다. 자동 장비 목록 수집 계약은 확인되지 않았다. [제조사 Multi-device 문서](https://wiki.bambulab.com/en/software/bambu-studio/multi-device-management) |
| Bambu Farm Manager | 제조사 로컬 서버·클라이언트의 별도 장비 관리 제품이다. 기존 계정 그룹의 동기화 인터페이스로 사용하지 않는다. [제조사 출시 자료](https://blog.bambulab.com/bambu-lab-introduces-local-fleet-control-with-bambu-farm-manager/) |
| Bambu Connect | 제조사가 제공하는 클라이언트 연동 경로다. 이 프로젝트가 쓰는 자동 인벤토리 계약은 확인되지 않았다. [제조사 안내](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) |
| Bambu Fleet Hub HTTP API | 물리 Hub가 관리하는 장비 조회를 문서화한다. Hub 관리 프린터는 Cloud/Handy로 접근할 수 없다고 명시돼 있어 현재 구성에는 적용하지 않는다. [API v1.0.0](https://portal.bblmw.com/fleet-hub/wb76oog4i8k/files/Bambu%20Fleet%20Hub%20HTTP%20API%20EN%20v1.0.0.pdf) · [기술 백서](https://portal.bblmw.com/fleet-hub/wb76oog4i8k/Fleet%20Hub%20Technical%20White%20Paper%20EN%20v1.0.pdf) |

### Fleet Hub API v1.0.0 검토

- `GET /v1/hub/devices`와 `GET /v1/hub/devices/{dev_sn}`는 Hub가 관리하는 전체 또는 한 대의 상태를 조회한다. 식별자·기종·펌웨어, 연결·출력 상태와 제공되는 센서·AMS 필드를 해석할 수 있다. Cloud 계정 등록 장비 목록을 조회하는 API가 아니다. [공식 API §4](https://portal.bblmw.com/fleet-hub/wb76oog4i8k/files/Bambu%20Fleet%20Hub%20HTTP%20API%20EN%20v1.0.0.pdf)
- 클라이언트 인증서 mTLS, Hub 활성화, Hub 로컬 API 계정의 티켓 교환으로 발급되는 세션 토큰이 필요하다. 바인딩 가능 장비는 Handy에 연결되지 않았고 LAN Only가 아니며 다른 Hub/Farm Manager에 점유돼 있지 않아야 한다. Hub 바인딩 뒤에는 farm 연결 모드가 적용된다. [공식 API §§2–3](https://portal.bblmw.com/fleet-hub/wb76oog4i8k/files/Bambu%20Fleet%20Hub%20HTTP%20API%20EN%20v1.0.0.pdf)
- 기술 백서 v1.0의 최소 펌웨어는 A1 **01.08.00.00**, P1S **01.09.00.00**, P2S **01.02.00.00**, X2D **01.01.00.00**이다. 이는 문서상 지원 조건이며 현장 펌웨어는 미확인이다. [기술 백서 지원표](https://portal.bblmw.com/fleet-hub/wb76oog4i8k/Fleet%20Hub%20Technical%20White%20Paper%20EN%20v1.0.pdf)

2026-11-18 조사 시 물리 Hub와 운영 권한은 확인되지 않았다. `FleetHubTransport`는 기존 `SnapshotTransport`에서 사용하는 신원·상태·기능·소재 읽기 계약을 따르며, 사전 점검과 연결은 비활성화했다. 향후 권한과 별도 배치가 승인되면 어댑터가 공식 응답을 기존 관측 구조로 변환하고, 매핑을 기준으로 허용 장비만 반환할 수 있다. 기존 Goal 07 HTTPS 중계기와 인증 정책은 그대로 사용한다.

A1-04만 매핑 변경 승인을 받은 경우 11행 형식에서 A1-04 정보만 기입하고 다른 행의 민감 필드는 `UNKNOWN`으로 둔다. 미리보기의 변경 대상이 A1-04 한 대인지 확인한 뒤 승인된 토큰을 사용한다. 이전 현장값이 들어 있던 예제 파일은 소유자 전용 로컬 입력 경로로 옮겼다.

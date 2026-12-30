# 프린터 읽기 전용 모니터링

```bash
./factory gateway discover --mock --all
./factory gateway monitor --mock --all
./factory gateway status A1-01
./factory gateway preflight A1-01 --live
```

| 명령 | 동작 |
| --- | --- |
| `gateway discover [ID\|--all]` | 등록된 별칭과 사전 점검 결과를 반환한다. 네트워크 검색은 발생하지 않는다. |
| `gateway preflight [ID\|--all]` | 주소, 장비 참조, 승인된 중계기 설정, CA 및 비밀정보 파일 조건을 로컬에서 검사한다. |
| `gateway connect [ID\|--all]` | 선택된 모드로 상태를 한 번 수집한다. 통신 세션은 명령 내부에서 닫힌다. |
| `gateway status [ID\|--all]` | 모드를 생략하면 로컬 관측을 반환한다. 모드를 지정하면 선택한 전송기로 새로 수집한다. |
| `gateway monitor [ID\|--all]` | 명시한 모드로 한 회 수집한다. 정기 실행은 운영자가 별도로 설정할 수 있다. |
| `gateway capabilities [ID\|--all]` | 모델 기준 정보와 실제 응답에서 확인된 상태·소재 전달 기능을 표시한다. |
| `gateway materials [ID\|--all]` | 관측된 AMS와 소재를 표시한다. 수동 재고는 `printer materials`에서 조회한다. |
| `gateway disconnect [ID\|--all]` | 로컬 현재 관측을 해제한다. 프린터에 연결 해제 명령을 보내지 않는다. |

각 명령은 `--mock` 또는 `--live`를 지원한다. Mock은 전용 SQLite에 분리되며 11대 별칭의 합성 관측을 반환한다. 기기를 명시하지 않으면 기본값은 A1-01이며, 발견은 전체 등록을 기본으로 한다. Goal 05의 인수 없는 `gateway preflight/status`는 기존 오프라인 요약을 제공한다.

## A1-01 연결 준비

1. 운영자가 Ubuntu에서 실제 A1-01의 주소와 접근 권한을 확인한다. IP는 레지스트리의 `ip_address`, 고정 호스트는 `monitor_host`에 기록한다. `device_serial_ref`는 시리얼에 대응하는 내부 `ref:...` 별칭이다.
2. 제조사에서 문서화하거나 허용한 조회 방식으로 동작하는 상태 중계기를 운영자가 확인한다. 구현한 라이브 인터페이스는 그 중계기의 HTTPS JSON 스냅샷에 대한 GET이다. Bambu 프린터 내장 API 사양으로 간주하지 않는다. 직접 접근의 설정 변경 또는 조회용 메시지 송신이 필요하면 그 방식은 지원 범위에서 제외한다.
3. `var/gateway/monitor-endpoints.json`에 소유자만 읽을 수 있는 모드로 `A1-01` 항목을 만든다. 항목은 `approved=true`, `kind=HTTPS_TELEMETRY_RELAY_V1`, 등록값과 일치하는 `device_address`, `device_serial_ref`, 승인된 고정 HTTPS `url`, 필요 시 `ca_file`과 `secret_ref`를 갖는다. 이 파일은 로컬 실행 계정이 소유한다.
4. 중계기가 인증을 요구하면 전용 읽기 권한 토큰을 Ubuntu에서 직접 `var/gateway/secrets/<secret_ref>`에 입력하고 소유자 전용 권한 `0600`으로 저장한다. Bambu 계정 토큰이나 LAN 접근 코드는 여기에 넣지 않는다. 사설 CA일 때는 독립적으로 신뢰를 확인한 CA 파일을 같은 디렉터리에 두고 `ca_file`에 파일명만 적는다. 중계기 호스트 이름 또는 IP SAN을 검증하며 인증서 오류와 리디렉션을 거부한다. 중계기와 프린터 간 신뢰 정책도 운영자가 확인한다.
5. `./factory gateway preflight A1-01 --live`를 실행한다. 통과하고 Ubuntu에서 승인된 경로의 접근이 확인되면 `./factory gateway monitor A1-01 --live`를 실행한다. 나머지 기기는 최초 실기 결과를 확인한 뒤 별도의 승인을 거쳐 추가한다.

중계기 계약은 `schema_version: 1`, `identity`, `status`, 선택적 `capabilities`, `materials` JSON 객체다. `identity`는 등록된 `printer_id`, `printer_model`, `device_serial_ref`가 모두 일치해야 하며 `firmware_version`을 제공할 수 있다. `status`는 UTC 오프셋을 포함한 장비 관측 `observed_at`, `connection_status`, `printer_status`와 확인된 추가 상태를 담는다. `capabilities`에서 `status`와 `materials`는 불리언이다. 소재는 `filament_type`, `filament_color`, `ams_slots`로 전달한다. 장비와 중계기의 시계를 동기화한다. 허용 필드만 저장하고 작업 이름은 마스킹한다.

## 상태, 대기열과 감사

장비별 잠금으로 동시 수집을 합치고 네트워크 오류에는 최대 세 번 시도한다. 실패 후 이전 성공 시각은 남지만 이전 온도·진행률·장비 상태를 현재 값으로 표시하지 않는다. 성공 관측은 기본 120초 후 `STALE`이 된다. 수동 레지스트리와 별도의 관측 레코드에 필드별 출처를 남기며, 확인된 수동값과 다르면 충돌로 표시한다.

대기열은 신선한 온라인 상태를 요구하고, 오류·오프라인·만료·미확인 및 인벤토리 충돌 장비를 차단한다. 호환 프로파일과 수동 소재·베드·운영자 승인 조건도 적용한다. 필라멘트 잔량과 베드 준비는 자동 관측으로 승인하지 않는다. 출력 전송과 상태 변경 메서드는 제공하지 않는다. [제조사 지원 범위](BAMBU-ACCESS.md) · [현장 입력](REQUIRED-INPUTS.md)

## Goal 07 현장 연결 진단

현장 입력은 [설정 예제](../config/site.monitor.example.json)를 기준으로 `var/gateway/site-monitor.json`에 작성한다. 최초 생성은 `install -m 600 config/site.monitor.example.json var/gateway/site-monitor.json`으로 할 수 있다. 항목별로 확인한 값만 넣고 나머지는 `UNKNOWN`으로 둔다.

| 설정 | 이 환경에서의 의미 |
| --- | --- |
| `site_id` | 운영 현장의 내부 ID |
| `printer_alias`, `printer_model` | 검증 대상 `A1-01`, `A1` |
| `printer_host`, `device_serial_ref` | 등록된 장비 IP/호스트와 시리얼의 내부 `ref:...` 참조. `printer update`로 확인된 수동 관측을 등록한다. |
| `connection_mode` | 현장 기록과 레지스트리 양쪽에서 기존 `CLOUD` 상태를 확인한다. |
| `gateway_network` | 프린터가 속한 승인된 CIDR을 기록한다. 이 범위 전체를 탐색하지 않는다. |
| `gateway_host`, `relay_network` | 승인된 상태 중계기 HTTPS 호스트와 그 CIDR. 중계기도 같은 CIDR이면 `relay_network`를 생략한다. |
| `monitoring_method` | 지원 경로가 확인되면 `HTTPS_TELEMETRY_RELAY_V1`을 지정한다. 중계기의 존재와 권한은 운영자가 확인한다. |
| `auth_secret_ref`, `tls_ca_ref` | 기존 승인 중계기 설정과 일치하는 로컬 파일 이름. 인증이 필요 없거나 시스템 CA를 사용하는 경우 각각 `NONE`. |
| `printer_probe_port` | 선택 사항. 운영자가 명시적으로 승인한 장비 포트 한 개에서 TCP 열기·닫기만 하고 장비 명령 바이트를 보내지 않는다. |

```bash
./factory site config validate
./factory site devices
./factory site preflight
./factory site diagnostics
# 등록 주소와 중계기 권한이 확인됐을 때에만 실행
./factory site connectivity --probe
./factory site preflight --probe
```

`site config validate`는 부분 입력을 `INCOMPLETE`로 표시한다. `site devices`는 11대의 등록 여부를 보여 준다. `site preflight`와 `site diagnostics`는 기본적으로 로컬 파일과 레지스트리만 검사한다. 진단 명령에는 작업공간 내부 별도 파일을 `--config`로 지정할 수 있다. `--probe`는 등록 프린터와 승인된 중계기 호스트만 해석하고, 모든 DNS 답이 해당 승인 CIDR에 속하는지 검사한다. Linux 라우팅 조회는 하나의 확정된 주소만 사용한다. 중계기의 TCP·TLS 연결과 후속 HTTPS GET은 동일한 승인 IP로 고정하면서 TLS 호스트 이름을 계속 검증한다.

`site connectivity --probe`의 `CONNECTIVITY_VERIFIED`는 중계기의 승인 포트와 TLS만 확인했다는 뜻이다. `site preflight --probe` 또는 `site diagnostics --probe`는 이어서 읽기 전용 GET을 수행하고 신원·신선도·장비 상태까지 확인해야 `VERIFIED_READ_ONLY`를 반환한다. 인증 실패, 조회 API 없음, 응답 장비 불일치와 오래된 상태는 별도로 차단한다. 실제 관측은 기존 TTL·감사 저장소에 연결되며 출력 권한을 바꾸지 않는다.

### 배치 결정

| 현장 진단 결과 | 배치 |
| --- | --- |
| Ubuntu에서 승인된 프린터 조회 경로에 직접 접근 가능 | 별도 현장 서버 없이 Ubuntu에서 운영한다. 공식 인터페이스 또는 승인된 기존 중계기가 제공하는 권한과 상태 응답을 검증한다. 라우팅 항목만으로 직접 접근을 판정하지 않는다. |
| Ubuntu에서 프린터에 접근할 수 없으며 현장에 확인된 수집 경로가 있음 | 프린터 LAN에 읽기 전용 최소 권한 수집기를 둔다. 수집기는 이미 허용된 소스로부터 상태만 얻고, Ubuntu가 접근할 수 있는 단일 인증 HTTPS GET 엔드포인트에 A1-01 관측 시각, 내부 ID 참조 및 허용 필드만 노출한다. 토큰과 사설 CA 정책은 위 구성과 동일하게 적용한다. |
| 승인된 수집 경로나 장비 주소가 없음 | 배치를 보류한다. 엔드포인트와 수집 방식이 확인되기 전에는 서버 또는 컨테이너를 생성하지 않는다. |

Goal 07에서는 중계기 설정 파일과 A1-01 주소 및 식별 참조가 없음을 확인했다. Ubuntu에서 프린터 LAN까지의 실제 접근은 미검증 상태다. [필요한 현장 입력](REQUIRED-INPUTS.md)

이번 A1-04 전용 LAN 진단은 [LAN 읽기 전용 파일럿](A1-WIFI-PILOT.md)을 참고한다.

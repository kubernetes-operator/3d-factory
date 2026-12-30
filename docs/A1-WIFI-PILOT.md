# A1-04 Wi-Fi 읽기 전용 파일럿

LAN 진단은 기존 HTTPS 중계기와 독립적으로 동작한다. A1-04에 등록된 사설 IPv4와 명령에 전달한 단일 IPv4가 같고, 등록된 장치 참조와 승인된 Studio 매핑의 IP가 일치하고 Cloud 유지가 확인됐을 때만 장비에 접속한다. IPv4 범위, DNS 이름, 다른 프린터를 대상으로 받지 않는다.

Bambu Lab은 LAN 모드에서 MQTTs를 언급하며, Developer Mode의 서드파티 통신 프로토콜을 공식 지원 범위 밖으로 설명한다. 이를 근거로 현재 A1 펌웨어의 Cloud 모드에서 8883과 수동 상태 구독이 허용된다고 가정할 수 없다. 이 파일럿은 Cloud를 유지하며, 해당 환경에서 제공되는 읽기 전용 상태만 관측한다. [Bambu Lab 지원 범위](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) · [Bambu Lab 보안 백서](https://cdn1.bambulab.com/trust-center/file/bambulab-security-whitepaper-en.pdf)

## 입력

1. A1-04의 현재 IPv4와 프린터 화면 또는 관리 기록의 장치 식별을 대조한다. 기존 레지스트리에 IPv4, 불투명한 `device_serial_ref`, `connection_mode` 값 `CLOUD`가 필요하다. 직접 대조한 시리얼과 IP를 사용자 승인 아래 Studio 매핑에 적용한다. LAN 명령은 이 값과 등록 IP의 지문을 대조하며 기존 Registry 값을 변경하지 않는다.
2. TLS 검증에는 소유자가 쓰기 권한을 관리하는 `var/gateway/secrets/a1-04-lan-ca.pem`에 독립적으로 확인한 신뢰 인증서가 필요하다. 8883 서버가 그 신뢰 경로와 등록 IPv4의 인증서 식별을 모두 만족해야 한다. 처음 응답한 인증서를 자동으로 신뢰하지 않는다.
3. MQTT 상태 구독 시 `ref:my-a1`에 대응하는 실제 장치 시리얼을 `var/gateway/secrets/my-a1.serial`에, Access Code를 같은 디렉터리의 `a1-04-lan-access-code`에 저장한다. 둘 다 실행 계정 소유의 모드 `0600` 일반 파일로 작성한다. 로컬 시리얼은 승인된 매핑의 시리얼 지문과 일치해야 한다. 시리얼과 Access Code는 명령행이나 로그에 넣지 않는다. 라이브 구독 실행 환경에 선택적 의존성을 `python3 -m pip install -r requirements-lan.txt`로 설치한다. [Paho MQTT Python 문서](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html)

## 실행과 판정

```sh
./factory printer lan preflight A1-04 --ip "$A1_IP"
./factory printer lan preflight A1-04 --ip "$A1_IP" --probe --confirm-cloud
./factory printer lan tls A1-04 --ip "$A1_IP" --confirm-cloud
./factory printer lan status A1-04 --ip "$A1_IP" --live --confirm-cloud
./factory printer lan status A1-04
```

`A1_IP`는 등록된 값을 사용한다. `--confirm-cloud`는 현장 운영자가 Cloud 유지 상태를 확인한 경우에만 넣는다. 첫 명령은 커널 라우팅 테이블을 조회한다. 조회 성공만으로 프린터 도달 여부가 입증되지는 않는다. 마지막 명령은 캐시만 조회한다.

| 판정 | 근거 |
| --- | --- |
| `NETWORK_REACHABLE` | 단일 대상 ICMP 응답 또는 TCP 연결 성공. ICMP 무응답과 TCP 결과를 따로 기록한다. |
| `PORT_OPEN` | 같은 주소의 TCP 8883 연결 성공. |
| `TLS_VERIFIED` | 최소 TLS 1.2, 신뢰 체인 및 등록된 IP의 인증서 식별 검증 성공. |
| `TELEMETRY_RECEIVED` | 인증·구독 성공 후, 등록 시리얼의 정확한 `device/<serial>/report`에서 유효한 비보존 상태를 수신했다. |
| `TELEMETRY_NOT_VERIFIED` | 관측된 상태가 없거나 TTL이 지났다. 실제 장비의 Idle 여부는 `UNKNOWN`이다. |

TCP 무응답은 Ubuntu 및 Wi-Fi VLAN 라우팅, AP/클라이언트 격리·방화벽·주소 변경 여부를 점검할 근거다. TCP 거부는 포트 서비스 및 펌웨어의 Cloud 모드 LAN 제한을 점검할 근거다. 단일 진단으로 원인을 단정하지 않는다. 로컬 MQTT 관측은 120초 TTL과 레지스트리 버전에 결합하여 HTTPS 및 Mock 관측과 분리한다. 이 관측은 생산 승인과 예약에 사용되지 않는다. MQTT 발행과 상태 요청은 0건이다.

기존 Goal 07의 A1-01 HTTPS 중계기 경로는 별도 절차다. 이번 LAN 파일럿은 A1-04만 대상으로 한다.

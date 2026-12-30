# Bambu 장비 접근 검토

2026-11-18 기준 공개 제조사 자료의 범위다. 현장 펌웨어나 계정 권한은 별도 확인이 필요하다.

| 방식 | 계정과 인증 | 로컬 접근 및 클라우드 | 상태 조회, 설정 및 제한 |
| --- | --- | --- | --- |
| Bambu Studio | 클라우드에서는 Bambu 계정과 바인딩. LAN에서는 장비가 제공하는 로컬 인증과 펌웨어 승인 정책 적용. | 클라우드 사용 가능. LAN Only 구성을 이미 한 기기는 해당 LAN에서 접근한다. | 공식 Device 화면에서 상태·진행률 등을 확인할 수 있다. 이 화면과 네트워크 플러그인의 기능을 Gateway용 공개 API로 간주하지 않는다. [펌웨어 승인 정책](https://blog.bambulab.com/firmware-update-introducing-new-authorization-control-system-2/) · [P1S 가이드](https://cdn1.bambulab.com/documentation/quick-start-59b0cefdc0fc4/P1S/English%20version-Quick%20Start%20Guide%20for%20P1S.pdf) |
| Bambu Handy | Bambu 계정 및 기기 바인딩. | 클라우드 앱 경로. LAN Only에서는 Handy 클라우드 기능을 사용할 수 없다. | 공식 Device 페이지에는 상태·진행률·노즐 온도·소재 관리 UI가 있다. 앱 조회 권한을 무인 서비스 자격으로 사용하지 않는다. [제조사 앱 발표](https://forum.bambulab.com/t/bambu-handy-update-next-gen-ui-smarter-controls-and-filament-inventory/254777) · [P2S 매뉴얼](https://csm.bblcdn.com/hub/9425242c00344b0e801b6179f9a243aa.pdf) |
| Bambu Farm Manager | 제조사 서버·클라이언트와 해당 버전의 장비 등록 절차를 따른다. | 로컬 네트워크에서 동작하며 도구는 클라우드에 의존하지 않는다. 별도 등록 절차의 기존 클라우드 바인딩 영향은 현장 버전 문서에서 확인한다. | 모니터링, 큐, 그룹 제어를 제공한다. 공식 출시 자료는 Windows 및 A1·P1 계열을 명시한다. P2S·X2D의 현재 지원 버전과 공개 조회 API 여부는 확인되지 않았다. [제조사 출시 자료](https://blog.bambulab.com/bambu-lab-introduces-local-fleet-control-with-bambu-farm-manager/) · [제조사 지원 문서](https://wiki.bambulab.com/en/software/bambu-farm-manager) |
| Bambu Connect | 공식 클라이언트와 펌웨어 승인 흐름. 표준 LAN 모드에서는 인터넷이나 계정이 필요 없다고 설명한다. | 제조사가 안내하는 LAN 클라이언트 연동. 기존 클라우드 설정은 현장 기기에서 확인한다. | 타사 슬라이서 파일 전달 및 보호된 장비 작업의 연결 수단이다. 무인 Ubuntu 조회 서비스의 기능·권한 계약은 확인되지 않았다. [Connect 연동 안내](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) |
| 제조사 SDK / 파트너 | 공식 Trust Center는 SDK 접근 파트너 신청을 안내한다. 프로젝트 승인 및 범위가 필요하다. | 로컬/Cloud 지원, 인증 및 기기 설정 요구사항은 승인 후 계약을 확인해야 한다. | A1·P1S·P2S·X2D에서 Ubuntu 무인 읽기 전용 지원을 확인할 공개 명세와 현장 파트너 권한이 없어 어댑터를 추가하지 않았다. [SDK 파트너 안내](https://blog.bambulab.com/the-bambu-lab-trust-center-for-complete-security-and-privacy-transparency/) · [제조사 개발 연동 공지](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) |
| LAN Only | 기기 로컬 자격과 펌웨어 승인 정책. | 기기 설정이며 활성화 시 프린터의 클라우드 연결이 끊긴다. | 로컬 상태 접근 범위는 기종·펌웨어·클라이언트에 따라 확인한다. 이 Gateway가 해당 설정을 활성화하지 않는다. [제조사 모드 설명](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) |
| Developer Mode | 해당 펌웨어가 제공하는 별도 기기 설정. | 지원 기기의 LAN Only에 종속된다. | 제조사는 일부 로컬 채널을 열 수 있다고 설명하며 해당 프로토콜에 대한 공식 지원을 제공하지 않는다. 커뮤니티 구현의 성공 사례는 공개 API 계약이나 이 프로젝트의 조회 권한을 입증하지 않는다. [제조사 모드 설명](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) |

| 기종 | 제조사 자료에서 확인한 차이 | 이 Gateway의 읽기 전용 상태 |
| --- | --- | --- |
| A1 | A 계열은 제조사 LAN/Developer Mode 공지와 Farm Manager 출시 지원 목록에 포함된다. [모드 공지](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) · [Farm Manager 출시](https://blog.bambulab.com/bambu-lab-introduces-local-fleet-control-with-bambu-farm-manager/) | 단일 노즐 모델 스키마 및 Mock 지원. 실기 후보는 A1-01로 제한하며 주소와 승인된 중계기가 필요하다. |
| P1S | 공식 Device 화면과 P 계열 LAN/Developer Mode 및 Farm Manager 출시 지원을 확인했다. [P1S 가이드](https://cdn1.bambulab.com/documentation/quick-start-59b0cefdc0fc4/P1S/English%20version-Quick%20Start%20Guide%20for%20P1S.pdf) · [모드 공지](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) · [Farm Manager 출시](https://blog.bambulab.com/bambu-lab-introduces-local-fleet-control-with-bambu-farm-manager/) | 단일 노즐 모델 스키마 및 Mock 지원. 실기는 A1 검증 이후 재검토한다. |
| P2S | 장비 매뉴얼에 LAN Only와 인쇄용 Developer Mode가 기재되어 있다. [P2S 매뉴얼](https://csm.bblcdn.com/hub/9425242c00344b0e801b6179f9a243aa.pdf) | 단일 노즐 모델 스키마 및 Mock 지원. 펌웨어별 상태 필드와 연동 권한은 미확인이다. |
| X2D | 듀얼 노즐 장비이며 매뉴얼에 LAN Only와 인쇄용 Developer Mode가 기재되어 있다. [X2D 제품 매뉴얼](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf) | 듀얼 노즐 모델 스키마 및 Mock 지원. 장착 노즐과 AMS 구성 및 조회 가능 필드는 미확인이다. |

제조사는 일부 타사 도구의 비핵심 상태 수신을 언급하면서 Cloud를 사설 서비스로 설명한다. 이 공지는 자체 Gateway의 공개 API 문서나 승인으로 취급하지 않는다. [제조사 Cloud 상태 공지](https://forum.bambulab.com/t/a-postmortem-on-this-weeks-cloud-traffic-anomaly/262567)

구현된 라이브 어댑터의 계약은 운영자가 허용한 HTTPS 상태 중계기 전용이다. 중계기의 프린터 조회 기능과 권한을 별도로 확인하며, 현재 현장에 해당 중계기가 있는지는 미확인이다. [구성 절차](PRINTER-MONITORING.md) · [필요한 현장 정보](REQUIRED-INPUTS.md)

Fleet Hub API v1.0.0의 바인딩·mTLS·세션 및 기종별 지원은 [Goal 07B 검토](DEVICE-MAPPING.md)에 정리했다.

## Mac 수동 출력과 Windows 파일럿 선택

Ubuntu는 모델과 소개 파일을 제공하고 Mac Studio 운영자가 프린터를 선택한다. 벌크 대기열을 시험할 때는 Windows PC에 공식 Farm Manager Server와 Client를 설치하고, 운영에 쓰지 않는 A1 또는 P1S 1대로 해당 버전의 등록 요구사항과 Cloud/Handy 영향을 먼저 확인한다. 작동 확인 후 등록된 A1·P1S에 확대한다. P2S·X2D는 설치 버전의 공식 지원표와 요구 펌웨어를 확인할 때까지 Studio에서 운영한다. [Farm Manager 공식 문서](https://wiki.bambulab.com/en/software/bambu-farm-manager)

Fleet Hub는 별도 물리 장비이며, 기존 시스템과 연동하는 HTTPS API와 개발자 활성화 및 인증서가 필요하다. 지원 펌웨어는 [기기 매핑 문서](DEVICE-MAPPING.md)에 있다. 국내 공식 구매 가능 여부는 확인되지 않았다. 웹에서 직접 전송이 필요해지고 국내 조달·지원 및 Cloud/Handy 영향이 확인될 때 검토한다.

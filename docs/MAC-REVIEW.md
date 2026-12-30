# Goal 09 · Mac 디자인 검토와 릴리스 승인

`factory review serve`의 기본 주소는 Ubuntu의 `127.0.0.1`이다. 운영 systemd 서비스는 `0.0.0.0:8765`에 바인딩하고 루프백 클라이언트만 허용한다. Mac은 SSH의 인증된 포트 포워딩으로 접근하고, 브라우저에서도 로컬 검토 계정으로 로그인한다. 웹 호스팅, CDN, 클라우드 계정 연결은 사용하지 않는다.

## 시작

Ubuntu에서 운영 서비스와 같은 OS 계정으로 검토 계정을 관리한다. `check`는 계정 존재 여부와 역할을 표시한다. `--verify`는 터미널 입력을 scrypt 인증 경로로 검사해 `INVALID_PASSWORD` 또는 `AUTHENTICATED`를 반환한다.

```sh
cd /ai/3d-factory
sudo -u factory-review ./factory review check mac-reader
sudo -u factory-review ./factory review check admin
sudo -u factory-review ./factory review check admin --verify
```

`user`는 생성과 재설정에 공통으로 쓰며 지정한 계정의 역할 목록도 갱신한다. 비밀번호는 줄바꿈 없이 8~256자로 터미널에서 두 번 입력한다. `var/review/accounts.json`은 salt와 scrypt 해시를 저장하며 파일 모드는 `0600`, 디렉터리는 `0700`이다. 변경은 요청마다 읽히므로 서비스 재시작이 필요 없다. 브라우저가 이전 로그인 정보를 재사용하면 비공개 창에서 다시 확인한다.

Mac에서 기존의 확인된 SSH 호스트와 계정을 사용한다.

```sh
ssh -N -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes \
  -L 127.0.0.1:8765:127.0.0.1:8765 factory-user@ubuntu-host
```

브라우저에서 `http://127.0.0.1:8765/`를 열고 검토 계정으로 로그인한다. 다른 포트를 사용하면 서버, 터널 양쪽 포트와 브라우저 URL을 같은 값으로 지정한다. 공유 Mac에서는 브라우저의 비공개 창을 사용하고 작업 후 닫는다. Ubuntu 운영 계정과 검토 계정의 접근 권한은 운영자가 관리한다.

## Ubuntu systemd 운영

서비스는 전용 비-root 계정 `factory-review`와 `/usr/bin/python3`으로 실행하며, 작업 디렉터리는 `/ai/3d-factory`다. 재설치 시 기존 포트 소유자를 확인하고 짧은 전환 시간을 확보한다. 준비 스크립트는 현재 계정 파일이 있는 운영 호스트에서 사용한다. 프로젝트 소스와 모델 산출물은 서비스에서 읽기 전용이며, 검토 기록·잠금 파일·SQLite 접근에 필요한 경로만 쓰기를 허용한다.

```sh
cd /ai/3d-factory
sudo systemd-analyze verify "$PWD/config/systemd/ai-3d-factory-review.service"
sudo bash config/systemd/prepare-review-service.sh
sudo install -m 0644 config/systemd/ai-3d-factory-review.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ai-3d-factory-review.service
systemctl status ai-3d-factory-review.service
sudo journalctl -u ai-3d-factory-review.service -n 30 --no-pager
```

운영 관리는 `sudo systemctl start|stop|restart ai-3d-factory-review.service`에서 동작 하나를 선택한다. 기존 root 작업이 private 디렉터리 또는 파일을 새로 만들거나 교체하면 준비 스크립트를 다시 실행해 서비스 읽기 권한을 부여한다. 운영 Registry와 Queue는 서비스와 CLI가 동일한 SQLite 파일을 사용한다.

### 접속 정책

수동 실행은 `./factory review serve --port 8765`가 기본이다. `--host 0.0.0.0`을 명시하면 전체 인터페이스에 바인딩하며 루프백 클라이언트만 허용한다. 사내 직접 연결이 승인된 경우에만 `--allow-from <승인된 IPv4/CIDR>`과 `--allowed-host <서버 IPv4 또는 DNS 이름>`을 함께 지정한다. systemd로 운영할 때는 drop-in에서 `ExecStart`를 교체하고 동일한 범위를 `IPAddressAllow=`에도 추가한다. 운영 방화벽 변경에는 별도 승인이 필요하다.

HTTP 직접 접속에서는 Basic 인증 정보와 데이터가 네트워크에서 평문으로 전송된다. 외부망에서는 SSH 터널 또는 승인된 HTTPS 리버스 프록시를 사용한다. HTTPS 프록시 배포에는 외부 요청 출처와 백엔드 CSRF 검증의 별도 통합 확인이 필요하다. 백엔드는 실제 소켓 클라이언트 주소를 검증하고, 허용된 Host와 요청 Origin을 비교한다.

## 검토 및 인계

- 로그인 계정은 등록된 모델의 검증된 PNG와 STL, 형상 치수, 이전 버전, 프린터별 후보 및 릴리스 해시를 읽을 수 있다. STL을 열어 드래그나 방향키로 회전하고 휠 또는 버튼으로 확대한다.
- `designer`는 최신 검토 버전과 승인 대상 해시를 확인해 디자인 승인 또는 철회를 기록한다. 웹에서 수행한 변경은 CLI와 같은 승인 이력에 기록된다.
- `print`는 정확한 후보 3MF·설정 해시에 Mac Studio GUI 검수 기록을 붙인다. 별도 출력 인계 승인을 한 뒤 ZIP을 다운로드할 수 있다. GUI 검수 기록은 실물 출력이나 생산 프로파일 승인을 부여하지 않는다.
- `publisher`는 MakerWorld 초안에서 제목, 한·영 설명, 라이선스, 출처, 공개 파일 선택과 실제 출력 사진을 기록한다. 사진은 8 MiB 이하 PNG 또는 JPEG이며 해당 Studio 프로젝트로 실제 출력했음을 운영자가 확인한다. 변경을 저장하면 새 릴리스 ID가 생기고 이전 초안은 대체된다. 별도 게시 승인을 거친 ZIP은 브라우저 수동 업로드에 사용한다. 사용자가 직접 게시한 이후 모델 HTTPS URL을 기록할 수 있다.
- 초기 릴리스와 검증된 프로젝트 3MF는 기존 CLI로 준비한다. 현재 `DESK-PEN-HOLDER-001` v1에는 두 초안이 연결돼 있다. [초안 생성 및 프로젝트 검수](RELEASES.md)

동일 출처 POST와 역할 권한을 서버에서 검증한다. 파일은 Registry와 Manifest에 정의된 경로에서 읽고, 검토 파일과 인계 ZIP의 해시는 다운로드 시 다시 검사한다. 화면에서 보이는 승인 상태는 현재 디자인·파일 해시와 대조한다. 출력 전송 및 MakerWorld 자동 업로드 경로는 없다.

시험 출력·QA 탭의 기록과 권한은 [시험 출력 절차](TRIAL-PRINT.md)를 따른다.

## 상단 메뉴와 운영 권한

- **모델**은 전체 목록으로 시작한다. 상단 생활 카테고리를 선택하면 하위 카테고리가 표시된다. 카드에서 CAD·렌더·슬라이싱·승인 상태를 확인하고 모델 상세로 이동한다.
- **디자인 요청**에서 한국어 프롬프트와 PNG/JPEG 참고 이미지, 하위 카테고리를 등록할 수 있다. 다각통·다각뿔통·원통·원뿔대의 예시문과 별도 CAD 스크립트를 제공한다. 참고 이미지는 검토 자료로 저장한다.
- **프린터**는 Registry와 기존 읽기 전용 수집기의 관측 상태를 보여준다. `fleet` 역할은 표시 이름, 위치와 노즐 정보를 수정할 수 있다. 장비 정보를 바꾸면 기존 Registry의 검증·승인 무효화 규칙이 적용된다.
- **계정**은 `admin`에게 표시된다. 기존 `mac-reviewer`를 비밀번호와 역할을 유지해 `admin`으로 변경했다. 관리자 화면에는 비밀번호 해시가 표시되지 않으며 새 계정에 열람·설계·출력·게시·시험 출력·품질·양산·프린터 관리 권한을 따로 지정한다. [기존 로그인 절차](#시작)

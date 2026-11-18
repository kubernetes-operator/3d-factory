# Kubernetes CUDA 렌더링

## 실행

```bash
./render preflight --manifest-only
./render preflight
./render submit MAC-DESK-BOX 1 MAC-DESK-BOX-V1-BASE
./render status MAC-DESK-BOX 1
./render verify MAC-DESK-BOX 1 MAC-DESK-BOX-V1-BASE
./render batch MAC-DESK-BOX 1
./render verify MAC-DESK-BOX 1
```

`preflight --manifest-only`는 로컬에서 Pod 설계를 출력한다. 실제 사전 점검은 현재 kubeconfig 또는 `FACTORY_KUBE_CONTEXT`의 컨텍스트와 권한, 노드 상태·정확한 taint·GPU 용량·작업 점유, 이미지 가용성을 확인한다. GPU 점유 검사는 wrk03에 배정된 모든 네임스페이스의 활성 Pod를 조회한다. 같은 작업공간의 제출은 노드별 파일 잠금으로 직렬화하고, Kubernetes 스케줄러에는 GPU 1개를 요청한다.

후보 이미지는 `registry.local.cloud:5000/3d/blender-gpu:5.0.1`이다. 기본 경로는 HTTPS로 후보 매니페스트의 digest를 확인한다. 사설 CA를 사용하는 현장에서는 기존 신뢰 번들을 `SSL_CERT_FILE`로 제공할 수 있다. 승인된 후보 digest를 `FACTORY_RENDER_IMAGE_DIGEST=sha256:…`에 지정하면 wrk03의 캐시에서 같은 digest가 확인되는 경우 캐시를 사용한다. 캐시에 없으면 HTTPS로 확인한 후보 digest와 일치해야 한다. 실제 Pod 이미지는 digest로 고정한다.

`submit`은 SKU 한 건을 다룬다. `batch`는 등록된 매니페스트 순서대로 BASE, WIDE, REINFORCED를 실행하고 첫 오류를 반환한다. 다시 배치를 실행하면 이전에 완료된 SKU는 해시와 샘플 수를 확인한 뒤 재사용한다. `--samples`의 기본값은 32이며 `--wait-seconds`, `--render-seconds`로 시간 제한을 조정할 수 있다.

## 원본, 산출물과 상태

Goal 02의 등록 레코드와 ArtifactManifest에서 버전, SKU, BLEND 경로와 SHA-256을 검증한다. Stage 7의 `gpu_render.py`를 읽어 작업 Pod에 전송하고, 등록된 BLEND를 Blender 자동 스크립트 실행을 비활성화한 상태로 연다. 기존 Stage 7 셸과 오케스트레이터는 원본 디렉터리에 출력이 고정되어 있어 호출을 생략했다.

Pod는 `model-factory`의 `playcekubewrk03`에만 배치된다. CUDA 장치가 할당된 RTX 2070 SUPER Max-Q 한 개인지 `nvidia-smi`와 Blender 보고서에서 확인한다. 작업 결과는 `var/render/<design_id>/<version>/<sku>/runs/<run_id>/`에 `preview.png`, `render-report.json`, `render.log`, Kubernetes 실행 경로 로그와 상태로 저장한다. 소유 Pod 정리를 확인한 후 `<sku>/result.json`을 게시한다. 결과에는 원본 ArtifactManifest 및 BLEND SHA-256, GPU 이름과 UUID, Blender 버전, 렌더 시간, 이미지 참조, 산출물 해시가 포함된다. 설계 승인 상태는 기존 ArtifactManifest에서 읽는다.

`status`는 제출 또는 완료 상태를 표시한다. `verify`는 로컬 Goal 02 입력, 결과의 해시와 CUDA 보고서를 다시 검사한다. 작업이 실패하거나 타임아웃에 걸리면 소유자 표식과 UID를 확인한 뒤 지정된 Pod를 정리한다. API 장애로 정리를 확인하지 못한 경우 기존 시도를 기록하고 같은 SKU를 다시 제출할 때 먼저 정리를 재시도한다. Pod에는 별도의 실행 시간 제한을 둔다.

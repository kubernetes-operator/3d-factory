import {parseSTL, setupViewer} from "/viewer.js";
import {loadTrials} from "/trial.js";

const byId = id => document.getElementById(id);
const root = byId("content");
const tabs = [["design","디자인 검토"],["production","생산 후보"],["release","릴리스"],["trial","시험 출력·QA"],["presentation","제품 소개"]];
const labels = {
  PENDING_DESIGN_REVIEW:"디자인 승인 대기", DESIGN_APPROVED:"디자인 승인",
  DESIGN_REVIEW:"디자인 검토 중", GENERATED:"CAD 생성 완료", VERIFIED:"검증 완료",
  BLOCKED:"차단", NOT_SUBMITTED:"후보 없음", STRUCTURE_VERIFIED_CANDIDATE:"후보 무결성 확인",
  PRINT_RELEASE_REVIEW:"출력 인계 검토", PRINT_RELEASE_APPROVED:"출력 인계 승인",
  PUBLICATION_REVIEW:"게시 검토", PUBLICATION_APPROVED:"게시 승인", PUBLISHED:"게시 URL 기록됨",
  CAD_RENDER:"CAD 렌더", GPU_RENDER:"GPU 렌더", DESIGN_APPROVAL:"디자인 승인 필요",
  COMPATIBLE_PROJECT_3MF:"호환 프로젝트 3MF 필요", PHYSICAL_PRINT_VERIFICATION_AND_PHOTO:"실물 출력 기록·사진 필요",
  EXPLICIT_PUBLIC_FILES:"공개 파일 선택 필요", license:"라이선스 선택 필요",
  attribution:"출처·배포 권리 확인 필요", origin:"원본 또는 리믹스 확인 필요",
  PUBLICATION_ON_HOLD:"게시 보류",
  SUPERSEDED_RELEASE:"새 초안으로 대체됨", PASSED:"통과", ISSUES_FOUND:"문제 있음",
};
const label = value => labels[value] || value || "—";
let list = [], roles = new Set(), current, activeTab = "design", viewer, sequence = 0;
const can = role => roles.has(role);

function node(tag, attrs={}, ...children) {
  const el = document.createElement(tag);
  for (const [key,val] of Object.entries(attrs)) {
    if (val == null || val === false) continue;
    if (key === "class") el.className = val;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2),val);
    else if (val === true) el.setAttribute(key,"");
    else el.setAttribute(key,val);
  }
  for (const child of children.flat(Infinity)) if (child != null) el.append(child);
  return el;
}
const code = value => node("code",{},value || "—");
const card = (...children) => node("section",{class:"card"},children);
const status = value => node("span",{class:"status"+(/APPROVED|VERIFIED|PASSED|PUBLISHED/.test(value || "") ? " good":"")},label(value));
const act = (caption, handler, options={}) => node("button",
  {class:"action "+(options.style || ""), type:options.type || "button", disabled:options.disabled,
   "aria-pressed":options.pressed, onclick:handler},caption);
const actions = (...children) => node("div",{class:"actions"},children);
const details = (title,...children) => node("details",{},node("summary",{},title),children);
const rows = values => node("dl",{},values.flatMap(([name,value]) => [node("dt",{},name),node("dd",{},String(value ?? "—"))]));
const jsonText = value => node("pre",{},JSON.stringify(value,null,2));
const query = (item, extra={}) => new URLSearchParams({design:item.design,version:item.version,sku:item.sku,...extra});
const localURL = path => new URL(path,location.origin).href;
const asset = (item,kind) => localURL("/api/asset?"+query(item,{asset:kind}));

async function get(path) {
  const response = await fetch(localURL(path));
  if (!response.ok) throw Error("검증된 데이터를 불러올 수 없습니다.");
  return response.json();
}
async function post(path, body, download=false) {
  const response = await fetch(localURL("/api/"+path),{method:"POST",headers:{"Content-Type":"application/json","X-Factory-Review":"1"},
                                            body:JSON.stringify(body)});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw Error(data.error || "작업이 차단됐습니다.");
  }
  return download ? response.blob() : response.json();
}
function message(text,error=false) {
  const box = byId("message"); box.hidden = !text; box.textContent = text;
  box.className = error ? "error" : "";
}
async function run(operation, text, refresh=true) {
  try {
    await operation();
    if (refresh) await select(current, false);
    message(text);
  } catch (err) { message(err.message,true); }
}
function table(headers, data) {
  return node("div",{class:"table-scroll"},node("table",{},
    node("thead",{},node("tr",{},headers.map(h => node("th",{scope:"col"},h)))),
    node("tbody",{},data.map(row => node("tr",{},row.map(value => node("td",{},value)))))));
}
function audit(history) {
  if (!history.length) return node("p",{class:"subtle"},"기록 없음");
  return node("ul",{class:"audit-list"},history.map(item =>
    node("li",{},node("strong",{},label(item.action)), " · "+item.actor+" · "+item.at,
         item.replacement_release_id ? node("p",{},"대체 릴리스 ",code(item.replacement_release_id)) : null,
         item.scope ? details("감사 대상",jsonText(item.scope)) : null)));
}
let catalogCategory="", catalogSubcategory="", catalogTerm="", archivedOnly=false, catalogCategories=[];
const subcategoryLabels={open_top_box:"상자",partitioned_pen_holder:"펜꽂이"};
function catalog() {
  ++sequence;
  viewer?.close(); viewer=null;
  const categories=[...new Set([...catalogCategories,...list.map(item=>item.category).filter(Boolean)])].sort();
  const subcategories=[...new Set(list.filter(item=>item.category===catalogCategory)
    .map(item=>item.subcategory).filter(Boolean))].sort();
  const filter=(title,values,selected,onchange)=>node("label",{},title,node("select",{onchange},
    [["","전체"],...values.map(value=>[value,subcategoryLabels[value] || value])]
      .map(([value,name])=>node("option",{value,selected:value===selected},name))));
  const results=node("section",{class:"product-grid","aria-label":"모델 목록"});
  const search=node("input",{type:"search",value:catalogTerm,placeholder:"Design ID 또는 SKU",oninput:event=>{
    catalogTerm=event.target.value; update();
  }});
  function update() {
    const shown=list.filter(item=>Boolean(item.archived)===archivedOnly && (!catalogCategory || item.category===catalogCategory) &&
      (!catalogSubcategory || item.subcategory===catalogSubcategory) &&
      [item.design,item.sku].join(" ").includes(catalogTerm.trim().toUpperCase()));
    results.replaceChildren(...shown.map(item=>card(
      item.sku ? node("img",{class:"release-image",src:asset(item,"PNG"),alt:item.sku+" 미리보기",loading:"lazy"}) : null,
      node("h2",{},item.design),node("p",{class:"mono"},"v"+item.version+" · "+(item.variation || "검증 차단")),
      rows([["CAD",label(item.cad)],["렌더",label(item.render)],
        ["슬라이싱 후보",item.candidate_count],["디자인 승인",label(item.approval)]]),
      actions(act("모델 상세",()=>select(item),{disabled:!item.sku}),
        can("designer") && item.sku ? act(item.archived?"복원":"목록에서 삭제",()=>{
          if (!item.archived && !confirm("모델을 보관함으로 옮길까요?")) return;
          return run(async ()=>{
            const result=await post("model-archive",{design:item.design,version:item.version,sku:item.sku,archived:!item.archived});
            item.archived=result.archived; catalog();
          },item.archived?"모델을 복원했습니다.":"모델을 보관함으로 옮겼습니다.",false);
        }) : null))));
    if (!shown.length) results.append(node("p",{},"해당 조건의 모델이 없습니다."));
  }
  root.replaceChildren(node("h1",{},"모델"),
    node("div",{class:"form-grid catalog-filters"},
      filter("생활 카테고리",categories,catalogCategory,event=>{
        catalogCategory=event.target.value; catalogSubcategory=""; catalog();
      }),
      catalogCategory ? filter("하위 카테고리",subcategories,catalogSubcategory,event=>{
        catalogSubcategory=event.target.value; update();
      }) : null,
      node("label",{},"모델 검색",search)),
    actions(act("사용 중",()=>{archivedOnly=false; catalog();},{pressed:!archivedOnly}),
      act("보관함",()=>{archivedOnly=true; catalog();},{pressed:archivedOnly}),
      act("모델 새로고침",()=>run(async()=>{await refreshModels(); catalog();},"",false))),
    can("designer") ? details("카테고리 추가",node("form",{onsubmit:async event=>{
      event.preventDefault();
      const name=new FormData(event.currentTarget).get("name");
      await run(async()=>{
        const result=await post("categories",{name}); catalogCategories=result.categories;
        catalogCategory=name.trim(); catalogSubcategory=""; catalog();
      },"카테고리를 추가했습니다.",false);
    }},input("name","상위 카테고리 이름"),act("추가",null,{type:"submit"}))) : null,results);
  update();
  byId("main").setAttribute("aria-busy","false");
}
async function select(item, switchTab=true) {
  if (!item?.sku) return;
  const attempt = ++sequence;
  if (switchTab) activeTab = "design";
  byId("main").setAttribute("aria-busy","true");
  message("");
  try {
    const data = await get("/api/model?"+query(item));
    if (attempt !== sequence) return;
    current = data;
    const summary = list.find(row => row.sku === data.sku);
    if (summary) Object.assign(summary, {approval:data.design_state, render:data.render});
    render();
  } catch (err) { if (attempt===sequence) message(err.message,true); }
  finally { if (attempt===sequence) byId("main").setAttribute("aria-busy","false"); }
}
function preview(item) {
  const photo = node("img",{src:asset(item,"PNG"),alt:item.sku+" CAD 미리보기"});
  const canvas = node("canvas",{tabindex:0,hidden:true,"aria-label":"STL 보기. 드래그 또는 방향키로 회전합니다."});
  const panel = node("div",{class:"viewport"},photo,canvas);
  const png = act("PNG",() => { canvas.hidden=true; photo.hidden=false; png.setAttribute("aria-pressed","true"); stl.setAttribute("aria-pressed","false"); },{pressed:"true"});
  const stl = act("STL 3D",async () => {
    stl.disabled=true;
    try {
      if (!canvas.isConnected) return;
      if (!viewer) {
        const response = await fetch(asset(item,"STL"));
        if (!response.ok) throw Error("STL 무결성 검증에 실패했습니다.");
        const mesh = parseSTL(await response.arrayBuffer());
        if (!canvas.isConnected) return;
        canvas.hidden=false;
        viewer=setupViewer(canvas,mesh);
      }
      canvas.hidden=false; photo.hidden=true; viewer.draw();
      stl.setAttribute("aria-pressed","true"); png.setAttribute("aria-pressed","false");
    } catch (err) { canvas.hidden=true; photo.hidden=false; message(err.message,true); }
    finally { stl.disabled=false; }
  },{pressed:"false"});
  const adjust = (name,factor) => act(name,() => { if (!canvas.hidden) viewer?.scale(factor); });
  return card(node("div",{class:"card-head"},node("h2",{},"모델 미리보기"),status(item.render)),panel,modelDownloads(item),
    node("div",{class:"viewport-actions"},png,stl,adjust("확대",1.18),adjust("축소",.85),
         act("보기 초기화",() => { if (!canvas.hidden) viewer?.reset(); }),node("small",{},"드래그로 회전 · 휠로 확대")));
}
const METRICS = {width_mm:"가로",depth_mm:"세로",height_mm:"높이",wall_mm:"벽 두께",bottom_mm:"바닥 두께",
   outer_corner_radius_mm:"외부 모서리 반경",edge_fillet_mm:"필렛 반경",divider_count:"칸막이 수",
   divider_thickness_mm:"칸막이 두께",divider_top_inset_mm:"칸막이 상단 여유"};
const measure = (name,value) => value == null ? "—" : value+(name.endsWith("_mm") ? " mm":"");
function designPage(item) {
  const spec = {...item.spec,...item.parameters};
  const values = Object.entries(spec).map(([k,v]) => [METRICS[k] || k, measure(k,v)]);
  function designAction(action) {
    if (action==="approve" && !confirm("표시된 해시의 디자인을 승인하시겠습니까?")) return;
    if (action==="revoke" && !confirm("이 디자인의 승인을 철회하시겠습니까?")) return;
    return run(() => post("design/"+action,{design:item.design,version:item.version,review_sha256:item.review_sha256}),"검토 기록을 저장했습니다.");
  }
  const metric = card(node("h2",{},"치수 및 형상"),rows(values),
    details("측정 근거",jsonText(item.validation)),details("CAD 파일 SHA-256",jsonText(item.files)));
  const comparisons = item.previous.length ? item.previous.map(old => {
    const previous = {...old.spec,...old.parameters};
    return details("v"+old.version+" · "+old.sku,table(["항목","이전","현재","차이"],
      [...new Set([...Object.keys(previous),...Object.keys(spec)])].map(k => [
        METRICS[k] || k,measure(k,previous[k]),measure(k,spec[k]),
        typeof previous[k]==="number" && typeof spec[k]==="number" ? measure(k,Number((spec[k]-previous[k]).toFixed(4))) : "—"
      ])));
  }) : node("p",{class:"subtle"},"같은 변형의 이전 버전이 없습니다.");
  return node("div",{},node("div",{class:"overview"},preview(item),metric),
    card(node("h2",{},"이전 버전과 비교"),comparisons),
    card(node("div",{class:"card-head"},node("h2",{},"디자인 승인"),status(item.design_state)),
      node("p",{class:"subtle"},"디자인 승인 후 각 릴리스를 별도로 승인할 수 있습니다."),
      node("p",{},"검토 SHA-256 ",code(item.review_sha256)),
      can("designer") ? actions(
        act("검토 시작",() => designAction("review"),{disabled:item.request_state!=="GENERATED"}),
        act("디자인 승인",() => designAction("approve"),{style:"primary",disabled:!item.latest || item.request_state!=="DESIGN_REVIEW"}),
        act("승인 철회",() => designAction("revoke"),{style:"danger",disabled:item.design_state!=="DESIGN_APPROVED"})) : null,
      details("디자인 감사 기록",audit(item.design_history))));
}
function formatTime(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  const total = Math.round(seconds);
  return [Math.floor(total/3600),Math.floor(total/60)%60,total%60].map(n => String(n).padStart(2,"0")).join(":");
}
function input(name,caption,value="",type="text") {
  return node("label",{},caption,node("input",{name,type,value,maxlength:4096,step:type==="number"?"any":null}));
}
function selectInput(name,caption,values,selected) {
  return node("label",{},caption,node("select",{name},values.map(([value,text]) =>
    node("option",{value,selected:value===selected},text))));
}
function area(name,caption,value="") {
  return node("label",{},caption,node("textarea",{name,maxlength:4096},value || ""));
}
function productionPage(item) {
  const summary = card(node("h2",{},"프린터별 후보 비교"),table(
    ["기종 / 프로파일","예상 시간","필라멘트","3MF 무결성","Mac Studio"],
    item.candidates.map(c => [
      node("span",{},node("strong",{},c.printer_model),node("br"),code(c.profile_id)),
      formatTime(c.estimated_print_seconds),Number.isFinite(c.estimated_filament_g) ? c.estimated_filament_g.toFixed(3)+" g":"—",
      status(c.status),label(c.gui?.at(-1)?.result || "검수 기록 없음")
    ])));
  const entries = item.candidates.filter(c => c.review_sha256).map(c => {
    const form = node("form",{onsubmit:event => {
      event.preventDefault();
      const body=Object.fromEntries(new FormData(event.currentTarget));
      return run(async () => { await post("gui-review",{design:item.design,version:item.version,sku:item.sku,
        profile_id:c.profile_id,review_sha256:c.review_sha256,...body});
        localStorage.setItem("factory-studio-version",body.studio_version); },"Mac Studio 검수 결과를 기록했습니다.");
    }},node("div",{class:"form-grid"},
      input("studio_version","Mac Studio 버전",c.gui?.at(-1)?.studio_version || localStorage.getItem("factory-studio-version") ||
        item.releases.find(r=>r.profile_id===c.profile_id && r.project_studio_version)?.project_studio_version || ""),
      selectInput("result","검수 결과",[["","선택"],["PASSED","통과"],["ISSUES_FOUND","문제 있음"]],""),
      area("note","검수 메모")),actions(act("검수 결과 기록",null,{type:"submit",style:"primary"})));
    form.querySelector("input").required=true;
    form.querySelector("select").required=true;
    return card(node("h3",{},c.profile_id),rows([["기계 프리셋",c.profile],["Studio CLI",c.slicer_version],
      ["ZIP CRC",c.archive_validation.crc],["G-code MD5",c.archive_validation.gcode_md5],
      ["설정 일치",c.archive_validation.project_settings],["실물 출력 검증",c.physical_print_verified]]),
      node("p",{class:"subtle"},c.warnings?.length ? c.warnings.join(" · ") : "기록된 검수 경고 없음"),
      details("후보 파일 SHA-256",code(c.sliced_3mf_sha256)),
      can("print") ? form : null,details("Mac Studio 검수 이력",audit(c.gui || []),
        (c.gui || []).map(e => node("p",{class:"subtle"},e.studio_version+" · "+label(e.result)+" · "+(e.note || "메모 없음")))));
  });
  return node("div",{},summary,node("div",{class:"grid"},entries));
}
function encodePhoto(file,evidence,confirmed) {
  if (!file || !file.size) return Promise.resolve(null);
  if (file.size > 8*1024*1024) return Promise.reject(Error("실물 사진은 8 MiB 이하여야 합니다."));
  return new Promise((resolve,reject) => {
    const reader=new FileReader();
    reader.onerror=()=>reject(Error("사진을 읽을 수 없습니다."));
    reader.onload=()=>resolve({content:String(reader.result).split(",",2)[1],evidence,confirmed});
    reader.readAsDataURL(file);
  });
}
function makerForm(item,release) {
  const listing=release.listing || {};
  const display = name => listing[name] || "";
  const selected = new Set((listing.public_files || []).map(v=>v.startsWith("physical-print.") ? "photo":v));
  const photos = node("label",{},"실물 출력 사진 (PNG/JPEG)",node("input",{type:"file",name:"photo",accept:"image/png,image/jpeg"}));
  const choices = [["model.stl","STL"],["model.step","STEP"],["preview.png","렌더 미리보기"],["project.3mf","프로젝트 3MF"],["photo","실물 사진"]];
  const form = node("form",{onsubmit:event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const settings = Object.fromEntries(fields);
    settings.public_files=fields.getAll("public_files");
    const trial_id=fields.get("trial_id"); delete settings.trial_id;
    const file=fields.get("photo");
    for (const key of ["photo","photo_evidence","photo_confirmed"]) delete settings[key];
    return run(async () => post("release/revise",{kind:"makerworld",id:release.id,listing:settings,trial_id,
      photo:await encodePhoto(file,fields.get("photo_evidence"),fields.has("photo_confirmed"))}),"게시 초안을 갱신했습니다.");
  }},
  node("div",{class:"form-grid"},input("title","제목",display("title")),area("description_ko","한국어 설명",display("description_ko")),
    area("description_en","영어 설명",display("description_en")),input("category","카테고리",display("category")),
    input("tags","태그 (쉼표로 구분)",(listing.tags || []).join(", ")),
    area("assembly","조립 안내",display("assembly")),area("printing","출력 안내",display("printing")),
    area("attribution","작성자·출처·권리",display("attribution")),
    input("trial_id","비공개 QA Trial ID",release.trial_evidence?.trial_id || ""),
    selectInput("license","라이선스",[["","미선택"],...item.licenses.map(v=>[v,v])],display("license")),
    selectInput("origin","원본·리믹스",[["","미확인"],["ORIGINAL","원본"],["REMIX","리믹스"]],display("origin"))),
  node("fieldset",{},node("legend",{},"공개 파일 선택"),choices.map(([value,name]) =>
    node("label",{},node("input",{type:"checkbox",name:"public_files",value,checked:selected.has(value)}),name))),
  node("fieldset",{},node("legend",{},"실물 출력 증빙"),node("p",{class:"subtle"},release.has_photo ? "실물 사진이 등록되어 있습니다." : "실물 사진이 필요합니다."),
    node("div",{class:"form-grid"},photos,input("photo_evidence","출력 기록 또는 증빙")),
    node("label",{},node("input",{type:"checkbox",name:"photo_confirmed"}),"동일 프로젝트로 실제 출력한 사진임을 확인합니다.")),
  actions(act("게시 초안 저장",null,{type:"submit",style:"primary"})));
  return details("게시 정보와 공개 파일 편집",form);
}
function releasePage(item) {
  return node("div",{},item.releases.length ? item.releases.map(r => {
    const maker=r.kind==="makerworld", role=maker?"publisher":"print";
    const scope={kind:r.kind,id:r.id,review_sha256:r.review_sha256};
    const image = kind => localURL("/api/release-image?"+new URLSearchParams({id:r.id,image:kind}));
    const held=r.blockers.includes("PUBLICATION_ON_HOLD");
    const disabled=held || !r.approval_active;
    async function download() {
      const blob=await post("release/download",scope,true);
      const url=URL.createObjectURL(blob);
      const link=node("a",{href:url,download:r.id+".zip"});
      link.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
    }
    const publishedForm = node("form",{onsubmit:event => {
      event.preventDefault();
      const url=new FormData(event.currentTarget).get("url");
      return run(()=>post("release/record-publication",{...scope,url}),"수동 게시 URL을 기록했습니다.");
    }},input("url","게시된 MakerWorld HTTPS URL","","url"),
    actions(act("게시 URL 기록",null,{type:"submit",disabled})));
    const state=card(node("div",{class:"card-head"},node("h2",{},maker?"MakerWorld 게시":"MacBook 출력 인계"),status(r.state)),
      node("p",{class:"mono"},r.id),
      r.blockers.length ? node("p",{class:"subtle"},r.blockers.map(label).join(" · ")) : null,
      maker ? node("h3",{},r.listing?.title || "제목 미입력") : null,
      maker ? node("img",{class:"release-image",src:image("preview"),alt:"게시용 렌더 미리보기"}) : null,
      maker && r.has_photo ? details("실물 출력 사진",node("img",{class:"release-image",src:image("photo"),alt:"실물 출력 사진"})) : null,
      maker ? node("p",{},r.listing?.description_ko || "") : null,
      maker ? node("p",{lang:"en"},r.listing?.description_en || "") : null,
      r.trial_evidence ? details("비공개 시험 출력 증빙",jsonText(r.trial_evidence)) : null,
      details("승인 대상 파일 SHA-256",table(["파일","역할","SHA-256"],
        Object.entries(r.files).map(([name,f])=>[name,f.role,code(f.sha256)]))),
      details("승인·철회 기록",audit(r.history)),
      can(role) ? actions(
        act(maker?"공개 게시 승인":"출력 인계 승인",()=> {
          if (confirm("이 릴리스 파일의 해시와 승인 목적을 확인했습니까?")) {
            run(()=>post("release/approve",scope),"목적별 승인을 기록했습니다.");
          }
        },{style:"primary",disabled:r.readiness!=="READY" || r.approval_active}),
        act("승인 철회",()=> {
          if (confirm("이 릴리스의 승인을 철회하시겠습니까?")) run(()=>post("release/revoke",scope),"승인을 철회했습니다.");
        },{style:"danger",disabled:!r.history.some(e=>e.action==="APPROVED") || (r.history.at(-1)?.action==="REVOKED")}),
        act(maker?"수동 업로드 ZIP":"출력 패키지 다운로드",()=>run(download,"승인된 ZIP을 다운로드했습니다.",false),{disabled})) : null,
      maker && can(role) && !r.blockers.includes("SUPERSEDED_RELEASE") && !r.url ? makerForm(item,r) : null,
      maker && can(role) && !r.url ? details("수동 게시 URL",publishedForm) : null,
      r.url ? node("p",{},"등록된 게시 URL ",code(r.url)) : null);
    return state;
  }) : card(node("p",{class:"subtle"},"이 모델의 릴리스 초안이 없습니다.")));
}
async function sourcePayload(file) {
  if (!file?.size) return null;
  if (file.size > 8*1024*1024) throw Error("모델 파일은 최대 8 MiB입니다.");
  const content=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",",2)[1]);
    reader.onerror=()=>reject(Error("모델 파일을 읽을 수 없습니다."));
    reader.readAsDataURL(file);
  });
  return {filename:file.name,content};
}
const requestProgress={
  NEEDS_INPUT:["조건 확인 필요","명세 초안에서 누락된 치수, 소재, 용도를 확인하세요. 형상과 필요한 항목을 확인한 뒤 재생성을 누르세요."],
  NEEDS_SOURCE_DOWNLOAD:["원본 파일 대기","MakerWorld에서 다운로드한 파일을 첨부하세요."],
  NEEDS_REFORM_REVIEW:["리폼 검토 대기","변경 배율을 선택해 검토용 모델을 만들 수 있습니다."],
  READY_FOR_CAD_REVIEW:["CAD 생성 대기","조건을 확인하고 재생성을 누르세요."],
  CAD_QUEUED:["CAD 생성 대기열","CAD 작업을 시작하는 중입니다."],
  CAD_GENERATING:["CAD 생성 시작됨","생성 작업이 끝나면 새로고침해 결과를 확인하세요."],
  CAD_FAILED:["CAD 생성 실패","아래 오류를 확인하고 조건을 수정한 다음 다시 실행하세요."],
  GENERATED:["모델 생성 완료","모델 목록을 갱신하고 상세 화면에서 디자인 검토를 시작하세요."],
};
function regenerationForm(item) {
  const draft=item.specification_draft || {};
  const dimensions=["width_mm","depth_mm","height_mm","wall_mm","bottom_mm"];
  const form=node("form",{onsubmit:async event=>{
    event.preventDefault();
    const fields=Object.fromEntries(new FormData(event.currentTarget));
    for (const key of dimensions) if (key in fields) fields[key]=Number(fields[key]);
    const button=form.querySelector('button[type="submit"]');
    button.disabled=true;
    try {
      await post("workspace/regenerate",{id:item.id,specification:fields});
      await showWorkspace();
      message("CAD 생성 작업을 접수했습니다.");
    } catch (err) { message(err.message,true); }
    finally { button.disabled=false; }
  }},node("div",{class:"form-grid"},
    selectInput("product_type","생성할 형상",[["","선택"],["open_top_box","뚜껑 없는 사각 상자"],["dollhouse","2층 인형의 집"]],draft.product_type),
    dimensions.map(key=>input(key,METRICS[key]+" (mm)",draft[key] ?? "","number")),
    input("material","소재",draft.metadata?.material || ""),
    input("function","용도",draft.metadata?.function || "")),
    draft._unresolved || draft.product_type==="unsupported" ?
      node("p",{class:"subtle"},"아래 조건으로 생성할 모델을 확인하세요. 기존 요청 원문은 보관됩니다.") : null,
    actions(act("재생성",null,{type:"submit",style:"primary"})));
  const shape=form.elements.product_type;
  const kitNote=node("p",{class:"subtle"},"층당 방 2칸과 큰 창 2개. 앞이 열린 층 2개, 원형 로비 바닥, 칸막이, 장식 벽난로와 가구 8종을 분리합니다. 층과 부품을 놓는 방식의 검토용 시제품입니다.");
  form.insertBefore(kitNote,form.lastChild);
  for (const field of form.querySelectorAll("input, select")) field.required=true;
  function showShape() {
    const kit=shape.value==="dollhouse";
    kitNote.hidden=!kit;
    for (const key of ["wall_mm","bottom_mm","function"]) {
      const field=form.elements[key];
      field.disabled=kit;
      field.closest("label").hidden=kit;
      field.required=!kit;
    }
  }
  shape.addEventListener("change",showShape);
  showShape();
  for (const field of form.querySelectorAll('input[type="number"]')) {field.min="0.001";field.max="10000";}
  return form;
}
async function showWorkspace() {
  const attempt=++sequence;
  viewer?.close(); viewer=null;
  const data=await get("/api/workspace");
  if (attempt!==sequence) return;
  const counter=node("small",{class:"subtle","aria-live":"polite"},"0 / "+data.prompt_limit+"자");
  const prompt=node("textarea",{name:"prompt",required:true,rows:8,
    oninput:event=>{counter.textContent=Array.from(event.target.value).length+" / "+data.prompt_limit+"자";}});
  const form=node("form",{onsubmit:async event=>{
    event.preventDefault();
    const fields=new FormData(event.currentTarget);
    if (Array.from(prompt.value).length>data.prompt_limit) {
      message("디자인 요청은 최대 "+data.prompt_limit+"자입니다.",true); return;
    }
    await run(async ()=>{
      await post("workspace",{prompt:fields.get("prompt"),category:fields.get("category"),
        subcategory:fields.get("subcategory"), reference:await sourcePayload(fields.get("reference")),
        url:fields.get("url"),rights:fields.get("rights"),source:await sourcePayload(fields.get("file"))});
      await showWorkspace();
    },"디자인 요청을 저장했습니다.",false);
  }},node("label",{},"한국어 디자인 또는 수정 요청",prompt,counter),
  selectInput("category","생활 카테고리",data.categories.map(value=>[value,value])),
  input("subcategory","하위 카테고리"),
  node("label",{},"디자인 참고 이미지",node("input",{name:"reference",type:"file",accept:"image/png,image/jpeg"})),
  input("url","MakerWorld 모델 주소 (선택)","","url"),
  node("label",{},"원본 STL 또는 STEP",node("input",{name:"file",type:"file",accept:".stl,.step,.stp"})),
  input("rights","소유권 또는 리믹스 라이선스 (원본 사용 시)"),
  act("요청 저장",null,{type:"submit",style:"primary"}));
  const briefs=data.briefs.slice().reverse().map(item=>card(
    node("h3",{},item.category),status(requestProgress[item.state]?.[0] || item.state),
    rows([["요청 ID",item.id],["갱신 시각",item.updated_at || item.created_at],["다음 작업",requestProgress[item.state]?.[1]]]),
    item.pending_fields?.length ? node("p",{class:"subtle"},"확인 필요 · "+item.pending_fields.map(key=>
      METRICS[key] || ({material:"소재",function:"용도"}[key]) || key).join(" · ")) : null,
    node("p",{},item.prompt),
    item.source_url ? node("a",{href:item.source_url,target:"_blank",rel:"noopener noreferrer"},"MakerWorld에서 원본 열기") : null,
    item.state==="NEEDS_SOURCE_DOWNLOAD" ? node("form",{onsubmit:async event=>{
      event.preventDefault();
      const file=new FormData(event.currentTarget).get("file");
      await run(async ()=>{
        await post("workspace/attach",{id:item.id,source:await sourcePayload(file)});
        await showWorkspace();
      },"다운로드한 원본을 첨부했습니다.",false);
    }},node("label",{},"공식 페이지에서 다운로드한 원본",node("input",{name:"file",type:"file",required:true,accept:".stl,.step,.stp"})),
    act("원본 첨부",null,{type:"submit"})) : null,
    item.build_error ? node("p",{class:"error",role:"status"},item.build_error) : null,
    ["CAD_QUEUED","CAD_GENERATING"].includes(item.state) && !data.cad_worker_busy ?
      node("p",{class:"subtle"},"실행 중인 웹 생성 작업이 없습니다. 조건을 확인하고 재생성할 수 있습니다.") : null,
    (["NEEDS_INPUT","READY_FOR_CAD_REVIEW","CAD_FAILED","GENERATED"].includes(item.state) ||
      (!data.cad_worker_busy && ["CAD_QUEUED","CAD_GENERATING"].includes(item.state))) && !item.source && !item.source_url ?
      regenerationForm(item) : null,
    item.state==="GENERATED" && item.kit ? node("a",{class:"action",href:"/api/workspace/kit?"+new URLSearchParams({id:item.id})},
      "인형의 집 STEP·STL ZIP 다운로드 ("+item.kit.parts+"종)") : null,
    item.state==="GENERATED" && !item.kit ? act("생성된 모델 열기",()=>run(async()=>{
      await refreshModels();
      await select({design:item.design_id,version:item.design_version,sku:item.design_id+"-V"+item.design_version+"-BASE"});
    },"",false)) : null,
    item.source ? rows([["원본",item.source.filename],["SHA-256",item.source.sha256]]) : null,
    item.source ? node("form",{onsubmit:async event=>{
      event.preventDefault();
      const fields=new FormData(event.currentTarget);
      const scale=Number(fields.get("scale"));
      const smoothing_mm=Number(fields.get("smoothing_mm") || 0);
      await run(async ()=>{
        const blob=await post("workspace/reform",{id:item.id,scale,smoothing_mm},true);
        const url=URL.createObjectURL(blob);
        node("a",{href:url,download:item.source.storage.endsWith(".stl")?"reformed.stl":"reformed.step"}).click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      },"검토용 모델을 생성했습니다.",false);
    }},input("scale","모델 균일 배율","1","number"),
    item.source.storage.endsWith(".stl") ? input("smoothing_mm","표면 스무딩 최대 이동량 (0~2 mm)",/부드럽|매끄럽|스무딩/.test(item.prompt)?"0.5":"0","number") : null,
    act("검토용 모델 다운로드",null,{type:"submit"})) : null,
    table(["옵션","표면","벽 두께 변경 (mm)","색상","모서리"],item.variants.map(v=>[
      v.name,v.surface,String(v.wall_delta_mm),v.color,v.edge])),
    item.specification_draft ? details("설계 명세 초안",jsonText(item.specification_draft)) : null));
  const examples=[
    ["다각통", "육각 다각통으로 책상용 펜꽂이를 설계해 주세요. 바깥쪽 마주 보는 면의 거리는 86 mm, 높이는 105 mm로 하고 벽 2.4 mm, 바닥 3 mm를 유지해 주세요. 상단은 열어 두고 내부에 돌출부를 만들지 마세요. 바닥 외곽에 0.6 mm 모따기를 주고 입구는 R1.2로 둥글게 처리해 주세요. 측면이 평평한 기본형과 벽 3.2 mm 보강형을 제안해 주세요. 단위는 mm로 기록하고, PLA Basic 기준으로 바닥을 베드에 두었을 때 서포트 필요 여부를 검토해 주세요."],
    ["다각뿔통", "잘린 사각뿔 형태의 소품통을 설계해 주세요. 바닥은 70×70 mm, 입구는 105×105 mm, 높이는 85 mm입니다. 벽 두께는 경사면에 수직으로 2.8 mm, 바닥은 4 mm로 하고 네 모서리의 곡률을 R2로 맞춰 주세요. 주 형상과 내부 빈 공간을 각각 명세하고, 내측 바닥 모서리의 청소 가능 여부와 경사면의 출력성을 검토해 주세요. 기본형과 낮은 55 mm 버전을 분리해 치수와 바닥 접촉면을 알려 주세요."],
    ["원통", "작업대에 세울 원통형 비트 보관통을 설계해 주세요. 외경 78 mm, 높이 95 mm, 벽 두께 3 mm, 바닥 4 mm로 지정하고 입구에 R1 라운딩을 넣어 주세요. 바닥은 수평이고 안쪽 바닥에는 분리 가능한 인서트를 넣을 여유를 남겨 주세요. 인서트는 별도 부품으로 계획하고 체결을 위한 틈새 후보 0.25 mm와 0.40 mm의 차이를 제안해 주세요. 실물 간섭이 확인될 때까지 틈새를 확정하지 마세요."],
    ["원뿔", "탁상 정리용 원뿔대 받침을 설계해 주세요. 아래 지름 100 mm, 위 지름 42 mm, 높이 65 mm로 만들고, 위쪽 중심에 지름 26 mm와 깊이 22 mm의 막힌 수납공을 넣어 주세요. 외부 수직 방향으로 튀어나온 구조를 피하고 베드 접촉면을 평평하게 유지해 주세요. 상단 테두리는 R1.5, 바닥 외곽은 0.8 mm 모따기를 적용해 주세요. PETG Basic 후보를 기록하고 기본형과 짧은 45 mm 버전의 안정성을 비교해 주세요."],
  ];
  root.replaceChildren(card(node("h1",{},"디자인 요청"),form),
    actions(act("진행 상태 새로고침",()=>run(showWorkspace,"",false))),
    card(node("h2",{},"기본 입체 도형 프롬프트 예시"),
      node("a",{class:"action",href:"/primitive-tools.py",download:"primitive-tools.py"},"CAD 예제 스크립트 다운로드"),examples.map(([title,example])=>
      details(title,node("p",{},example),act("프롬프트에 넣기",()=>{prompt.value=example;prompt.dispatchEvent(new Event("input"));prompt.focus();})))),
    ...briefs);
  if (data.cad_worker_busy && data.briefs.some(item=>["CAD_QUEUED","CAD_GENERATING"].includes(item.state))) {
    setTimeout(()=>{ if (attempt===sequence) run(showWorkspace,"",false); },2500);
  }
}
function printQueueForm(item) {
  const panel=card(node("h2",{},"보유 프린터 출력 요청"));
  if (!can("print")) return panel;
  get("/api/fleet").then(({printers,filaments})=>{
    if (!printers.length) { panel.append(node("p",{},"등록된 프린터가 없습니다.")); return; }
    panel.append(node("form",{onsubmit:async event=>{
      event.preventDefault();
      const data=new FormData(event.currentTarget);
      await run(async ()=>{
        const result=await post("print-request",{filament_product:data.get("product"),filament_family:filaments.find(f=>f.product===data.get("product"))?.family || data.get("family"),
          request:{design_id:item.design,design_version:item.version,sku:item.sku,requested_quantity:1,
            requested_color:data.get("color"),requested_nozzle:Number(data.get("nozzle")),
            quality_profile:"STANDARD_020",target_printer:data.get("printer")}});
        panel.append(node("p",{},"대기열 ID "+result.queue.job_id+" · "+result.transport_state));
      },"출력 검토를 요청했습니다.",false);
    }},selectInput("printer","보유 프린터",printers.map(p=>[p.printer_id,p.printer_id+" · "+p.printer_model])),
    node("label",{},"필라멘트 제품",node("input",{name:"product",list:"preferred-filaments",value:"PLA Basic",required:true}),
      node("datalist",{id:"preferred-filaments"},filaments.map(({product})=>node("option",{value:product})))),
    input("family","카탈로그 외 제품의 소재 계열","PLA"),input("color","장착 필라멘트 색상 식별자","WHITE"),
    input("nozzle","장착 노즐 지름 (mm)","0.4"),act("출력 검토 요청",null,{type:"submit",style:"primary"})));
  }).catch(err=>panel.append(node("p",{},err.message)));
  return panel;
}
function modelDownloads(item) {
  const link = (kind, caption) => node("a",{class:"action",href:"/api/model-download?"+query(item,{asset:kind})},caption);
  return actions(link("STL","STL 다운로드"),can("designer") || can("print") ? link("STEP","STEP 다운로드") : null);
}
function presentationPage(item) {
  const variants=list.filter(row=>row.design===item.design && row.version===item.version && row.sku && !row.archived);
  return node("div",{},card(node("h2",{},"제품 소개"),
    node("a",{class:"action",href:"/api/presentation-download?"+query(item)},"상품 소개 ZIP 다운로드")),
    node("div",{class:"product-grid"},variants.map(v=>card(
    node("img",{class:"release-image",src:asset(v,"PNG"),alt:v.sku+" 미리보기",loading:"lazy"}),
    node("h2",{},v.variation),node("p",{class:"mono"},v.sku),
    modelDownloads(v),act("모델 검토",()=>select(v))))));
}
byId("workspace").addEventListener("click",()=>run(showWorkspace,"",false));
function render() {
  viewer?.close(); viewer=null;
  if (!current) return;
  const item=current;
  const header=node("div",{class:"hero"},node("div",{},node("p",{class:"subtle"},"디자인 작업 공간"),
    node("h1",{},item.design),node("p",{class:"mono"},"v"+item.version+" · "+item.sku)),status(item.design_state));
  const navigation=node("div",{class:"tabs",role:"tablist","aria-label":"검토 화면"},
    tabs.map(([key,title])=>node("button",{class:"tab",type:"button",role:"tab","aria-selected":String(activeTab===key),
      onclick:()=>{activeTab=key; message(""); render();}},title)));
  const trialPanel = activeTab==="trial" ? node("section",{},node("p",{class:"empty"},"시험 출력 기록을 불러오는 중입니다.")) : null;
  const screen=trialPanel || (activeTab==="production" ? node("div",{},productionPage(item),can("print") ? printQueueForm(item) : null) : activeTab==="release" ? releasePage(item) : activeTab==="presentation" ? presentationPage(item) : designPage(item));
  const report=item.operator_report?.result==="OPERATOR_REPORTED_SUCCESS" ?
    node("p",{class:"subtle"},"운영자 보고 · Mac 수동 출력 성공 · Trial 증빙 대기") : null;
  root.replaceChildren(act("모델 목록으로",catalog),header,...(report?[report]:[]),navigation,screen);
  if (trialPanel) loadTrials(trialPanel,item,{node,card,rows,act,actions,details,table,input,area,selectInput,can,post,get,query,message,encodePhoto,jsonText});
}
async function refreshModels() {
  const info=await get("/api/models");
  list=info.models; catalogCategories=info.categories; roles=new Set(info.roles);
  byId("workspace").hidden=!can("designer");
  byId("accounts").hidden=!can("admin");
  byId("identity").textContent=info.user+" · "+info.roles.join(" / ");
}
try {
  await refreshModels();
  catalog();
} catch (err) { message(err.message,true); }
finally { byId("main").setAttribute("aria-busy","false"); }

byId("home").addEventListener("click",catalog);
byId("fleet").addEventListener("click",()=>run(showFleet,"",false));
byId("accounts").addEventListener("click",()=>run(showAccounts,"",false));

async function showFleet() {
  const attempt=++sequence;
  const {printers}=await get("/api/fleet-status");
  if (attempt!==sequence) return;
  viewer?.close(); viewer=null;
  root.replaceChildren(node("h1",{},"프린터"),
    act("관측 상태 새로고침",()=>run(showFleet,"",false)),
    node("p",{class:"subtle"},"Registry의 승인된 읽기 전용 관측을 표시합니다."),
    node("div",{class:"product-grid"},printers.map(p=>card(
      node("h2",{},p.printer_id+" · "+p.printer_model),
      rows([["표시 이름",p.display_name],["위치",p.location],["노즐",p.nozzle_diameter_mm],["노즐 재질",p.nozzle_material],
        ["관측",p.observation.state],["출처",p.observation.data_source],["연결",p.observation.connection_status],
        ["장비 상태",p.observation.printer_status],["관측 펌웨어",p.observation.firmware_version],
        ["관측 노즐",p.observation.nozzle_diameter],["AMS",p.observation.ams_attached],["관측 시각",p.observation.observed_at]]),
      can("fleet") ? details("프린터 정보 수정",node("form",{onsubmit:async event=>{
        event.preventDefault();
        const values=Object.fromEntries(new FormData(event.currentTarget));
        if (values.nozzle_diameter_mm!=="UNKNOWN") values.nozzle_diameter_mm=Number(values.nozzle_diameter_mm);
        const changes=Object.fromEntries(Object.entries(values).filter(([key,value])=>value!==p[key]));
        if (!Object.keys(changes).length) return;
        await run(async ()=>{
          await post("fleet-status",{printer_id:p.printer_id,changes}); await showFleet();
        },"프린터 정보를 수정했습니다. 장비 확인과 승인 상태를 다시 검토하세요.",false);
      }},input("display_name","표시 이름",p.display_name),input("location","위치",p.location),
      input("nozzle_diameter_mm","노즐 지름 (mm) 또는 UNKNOWN",p.nozzle_diameter_mm),
      input("nozzle_material","노즐 재질",p.nozzle_material),act("저장",null,{type:"submit"}))) : null))));
}

async function showAccounts() {
  const attempt=++sequence;
  const data=await get("/api/accounts");
  if (attempt!==sequence) return;
  viewer?.close(); viewer=null;
  const names={viewer:"열람",designer:"설계",print:"출력",publisher:"게시",trial:"시험 출력",qa:"품질 검사",
               production:"생산 승인",fleet:"프린터 관리",admin:"계정 관리"};
  const form=node("form",{onsubmit:async event=>{
    event.preventDefault();
    const fields=new FormData(event.currentTarget);
    await run(async ()=>{
      await post("accounts",{username:fields.get("username"),password:fields.get("password"),
        confirmation:fields.get("confirmation"),roles:fields.getAll("role")});
      await showAccounts();
    },"계정을 추가했습니다.",false);
  }},input("username","계정 이름"),input("password","비밀번호 (8~256자)","","password"),
  input("confirmation","비밀번호 확인","","password"),
  node("fieldset",{},node("legend",{},"권한"),data.roles.map(role=>node("label",{},
    node("input",{type:"checkbox",name:"role",value:role,checked:role==="viewer"}),names[role] || role))),
  act("계정 추가",null,{type:"submit",style:"primary"}));
  for (const field of form.querySelectorAll('input[type="password"]')) {
    field.autocomplete="new-password"; field.required=true; field.minLength=8; field.maxLength=256;
  }
  root.replaceChildren(card(node("h1",{},"계정"),table(["이름","권한"],data.accounts.map(account=>
    [account.username,account.roles.map(role=>names[role] || role).join(" · ")]))),card(node("h2",{},"계정 추가"),form));
}

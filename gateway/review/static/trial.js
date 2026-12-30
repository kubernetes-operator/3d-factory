const fieldLabel = {
  x:"X 외형", y:"Y 외형", z:"Z 외형", wall:"벽 두께", flatness:"바닥 평탄도",
  fillet:"필렛", divider_joint:"칸막이 접합", layer_adhesion:"레이어 접착",
  bridge:"브리지", overhang:"오버행", surface:"표면 결함", bed_marks:"베드 접착 흔적",
  overall:"전체", front:"정면", side:"측면", top:"상단", bottom:"바닥", defect:"결함 확대",
};

export async function loadTrials(container, model, ui) {
  const {node,card,rows,act,actions,details,table,input,area,selectInput,can,post,get,query,message,encodePhoto,jsonText} = ui;
  const url = "/api/trials?" + query(model);
  try {
    const catalog = await get(url);
    if (!container.isConnected) return;
    const select = (name,label,values) => selectInput(name,label,values.map(value =>
      Array.isArray(value) ? value : [value,fieldLabel[value] || value]), "");
    function form(title,fields,submit) {
      const element = node("form",{onsubmit:async event => {
        event.preventDefault();
        const button = element.querySelector("button[type=submit]");
        button.disabled=true;
        try {
          await submit(new FormData(event.currentTarget));
          message("시험 출력 기록을 저장했습니다.");
          await loadTrials(container,model,ui);
        } catch (err) { message(err.message,true); }
        finally { button.disabled=false; }
      }},node("div",{class:"form-grid"},fields),actions(act(title,null,{type:"submit",style:"primary"})));
      return details(title,element);
    }
    const present = model.candidates.filter(c => c.review_sha256);
    const create = can("trial") && present.length ? card(node("h2",{},"신규 시험 출력"),
      form("초안 생성",[
        input("trial_id","Trial ID"),
        select("printer_id","등록 프린터",catalog.devices.map(d=>[d.id,d.id+" · "+d.model])),
        select("profile_id","후보 프로파일",present.map(c=>c.profile_id)),
      ],data => post("trial/create",{...Object.fromEntries(data),design_id:model.design,version:model.version,sku:model.sku}))) : null;
    const results = catalog.trials.map(t => {
      const {request:r,source:s,actual,qa,output,photos} = t;
      const change = (action,data) => post("trial/"+action,{trial_id:r.trial_id,data});
      const state = t.state;
      const checkbox = (name,title) => node("label",{},title,node("input",{name,type:"checkbox"}));
      const timeField = (name,title) => input(name,title+" (ISO 8601, 시간대 포함)");
      const zeroOrMore = (name,label) => {
        const control=input(name,label,"","number");
        const element=control.querySelector("input");
        element.step="any"; element.min="0";
        return control;
      };
      const forms = [];
      if (can("trial") && ["DRAFT","READY_FOR_REVIEW","APPROVED_FOR_MANUAL_PRINT"].includes(state)) {
        forms.push(form("실제 장착·작업 확인",[
          input("job_id","Queue Job ID",actual?.job_id),
          select("print_release_id","출력 인계 Release",model.releases.filter(v=>v.kind==="print").map(v=>[v.id,v.id])),
          zeroOrMore("nozzle_mm","실제 노즐 (mm)"),
          input("filament_type","실제 필라멘트 종류",actual?.filament_type),
          input("filament_color","실제 필라멘트 색상",actual?.filament_color),
          area("evidence","장착 확인 근거"),
          checkbox("confirmed","실제 장비와 소재를 확인했습니다."),
        ],f=>change("prepare",{...Object.fromEntries(f),nozzle_mm:Number(f.get("nozzle_mm")),confirmed:f.has("confirmed")})));
      }
      if (can("print") && state==="READY_FOR_REVIEW") {
        forms.push(form("수동 시험 출력 승인",[
          node("p",{},"검토 SHA-256 ",node("code",{},t.review_sha256)),
          checkbox("confirmed","이 조합의 수동 시험 출력을 승인합니다."),
        ],f=>{if (!f.has("confirmed")) throw Error("승인 확인이 필요합니다.");
              return change("approve",{review_sha256:t.review_sha256});}));
      }
      if (can("trial") && state==="APPROVED_FOR_MANUAL_PRINT" && t.manual_approval_status==="ACTIVE") {
        forms.push(form("실제 출력 시작 보고",[timeField("started_at","시작 시각"),
          input("used_3mf_sha256","실제 사용한 3MF SHA-256"),area("evidence","시작 확인 근거")],
          f=>change("start",Object.fromEntries(f))));
      }
      if (can("trial") && state==="PRINTING_REPORTED") {
        forms.push(form("실제 출력 종료 보고",[
          timeField("ended_at","종료 시각"),
          select("result","실제 결과",[["SUCCESS","성공"],["FAILURE","실패"]]),
          select("failure","실패 분류",["",...catalog.failures]),
          zeroOrMore("filament_g","실제 필라멘트 (g)"),area("evidence","결과 확인 근거"),
        ],f=>change("finish",{...Object.fromEntries(f),filament_g:f.get("filament_g") ? Number(f.get("filament_g")) : null})));
      }
      if (can("qa") && ["PRINT_COMPLETED","PRINT_FAILED","QA_PENDING","QA_FAILED"].includes(state)) {
        forms.push(form("실물 사진 등록",[
          select("role","사진 구분",catalog.photos),
          node("label",{},"PNG 또는 JPEG",node("input",{type:"file",name:"photo",accept:"image/png,image/jpeg",required:true})),
          timeField("captured_at","촬영 시각"),
          checkbox("confirmed","이 시험 출력물의 실제 사진입니다."),
        ],async f=>{
          const image=await encodePhoto(f.get("photo"),"",f.has("confirmed"));
          if (!image) throw Error("사진을 선택하세요.");
          return change("photo",{...image,role:f.get("role"),captured_at:f.get("captured_at")});
        }));
      }
      if (can("qa") && ["PRINT_COMPLETED","QA_PENDING","QA_FAILED"].includes(state)) {
        forms.push(form("QA 기준 등록",[
          ...catalog.numeric.map(k=>zeroOrMore(k,fieldLabel[k]+" 허용 오차 (mm)")),
          ...catalog.visual.map(k=>area(k,fieldLabel[k]+" 합격 기준")),
          node("fieldset",{},node("legend",{},"필수 실물 사진"),catalog.photos.map(role=>
            node("label",{},node("input",{name:"required_photos",type:"checkbox",value:role,checked:role==="overall"}),fieldLabel[role]))),
        ],f=>{
          const tolerance_mm=Object.fromEntries(catalog.numeric.map(k=>[k,f.get(k)==="" ? null : Number(f.get(k))]));
          return change("qa-policy",{tolerance_mm,criteria:Object.fromEntries(catalog.visual.map(k=>[k,f.get(k)])),
                                    required_photos:f.getAll("required_photos")});
        }));
      }
      if (can("qa") && state==="QA_PENDING") {
        const outcome = k => select(k+"-result",fieldLabel[k]+" 판정",[["","선택"],"PASS","FAIL"]);
        forms.push(form("QA 결과 저장",[
          timeField("inspected_at","검사 시각"),
          ...catalog.numeric.flatMap(k=>[zeroOrMore(k,fieldLabel[k]+" 측정값 (mm)"),outcome(k)]),
          ...catalog.visual.flatMap(k=>[area(k,fieldLabel[k]+" 검사 기록"),outcome(k)]),
        ],f=>change("inspect",{inspected_at:f.get("inspected_at"),items:Object.fromEntries([
          ...catalog.numeric.map(k=>[k,{value_mm:f.get(k)==="" ? null : Number(f.get(k)),result:f.get(k+"-result")}]),
          ...catalog.visual.map(k=>[k,{measurement:f.get(k),result:f.get(k+"-result")}]),
        ])})));
      }
      if (can("qa") && ["PRINT_FAILED","QA_FAILED"].includes(state)) {
        forms.push(form("수정 요청 등록",[
          select("kind","수정 대상",[["DESIGN_CHANGE_REQUEST","설계"],["PROFILE_CHANGE_REQUEST","슬라이싱 프로파일"]]),
          select("cause","실패 원인",catalog.failures),
          area("description","수정 요청 내용"),
        ],f=>change("correction",Object.fromEntries(f))));
      }
      if (can("production") && state==="QA_PASSED" && !t.qualification) {
        forms.push(form("양산 자격 승인",[
          node("p",{},"QA SHA-256 ",node("code",{},t.qa_sha256)),
          area("evidence","별도 양산 승인 근거"),
        ],f=>change("qualify",{qa_sha256:t.qa_sha256,evidence:f.get("evidence")})));
      }
      return card(node("div",{class:"card-head"},node("h2",{},r.trial_id),node("code",{},state)),
        rows([["장비·후보",r.printer_id+" · "+s.printer_model+" · "+r.profile_id],
              ["후보 조건",s.candidate_nozzle_mm+" mm · "+s.candidate_filament+" · "+s.layer_height_mm+" mm 레이어"],
              ["실제 장착",actual ? actual.nozzle_mm+" mm · "+actual.filament_type+" · "+actual.filament_color:"미확인"],
              ["수동 출력 승인",t.manual_approval_status],["양산 자격",t.qualification_status]]),
        model.design==="DESK-PEN-HOLDER-001" ? node("p",{class:"subtle"},
          "검수 항목 · Z=2.2 mm 브리지, Floating vertical shell, 칸막이 접합부, 바닥 평탄도") : null,
        details("승인 대상과 3MF 해시",jsonText(s)),
        output ? details("실제 출력 보고",jsonText(output)) : null,
        t.policy ? details("등록된 QA 기준",jsonText(t.policy)) : null,
        qa ? details("QA 검사 결과",node("p",{},qa.inspector+" · "+qa.inspected_at),
            table(["항목","판정","측정","허용 기준"],Object.entries(qa.items).map(([k,v])=>
              [fieldLabel[k],v.result,v.value_mm==null ? v.measurement : v.value_mm+" mm",v.criterion || v.tolerance_mm+" mm"]))) : null,
        Object.keys(photos).length ? details("실물 사진",Object.entries(photos).map(([role,record])=>
          node("div",{},node("img",{class:"release-image",alt:fieldLabel[role]+" 실물 사진",loading:"lazy",
            src:"/api/trial-photo?"+new URLSearchParams({id:r.trial_id,role})}),node("p",{class:"mono"},record.sha256)))) : null,
        t.corrections.length ? details("실패 원인과 수정 요청",jsonText(t.corrections)) : null,
        t.qualification ? details("양산 자격 기록",jsonText(t.qualification)) : null,
        forms,details("시험 출력 감사 기록",jsonText(t.history)));
    });
    container.replaceChildren(...[create,...results].filter(Boolean));
    if (!results.length) container.append(card(node("p",{class:"subtle"},"이 모델의 시험 출력 기록이 없습니다.")));
  } catch (err) { message(err.message,true); }
}

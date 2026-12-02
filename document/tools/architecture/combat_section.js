
  (function(){
    const root=document.getElementById('toktogi-combat-flow');
    const descriptions={
      input:['공격 입력','F/X는 직접 단발 공격. E는 적격한 적·가시가 사거리 안에 있을 때 공격을 선택합니다. X UP은 공격을 끊지 않습니다.'],
      guard:['수락·거절·예약','Playing·접지·경직 해제·필수 지지발 필요. 준비 중·기존 공격 중이면 거절. Q/Z 전환 중에는 종료 후 조건을 재검사합니다.'],
      pre:['준비 구간','본편 0 ≤ t < 78ms. 보행 제동 뒤 본편 시계를 시작합니다. 섭식 진입 연결은 타격창을 늦추지 않습니다.'],
      active:['활성 구간','78ms 포함·162ms 제외. 매 물리 틱의 유효 구간을 조회하고, 최초 유효 대상 하나만 확정합니다.'],
      recovery:['회복 구간','162 ≤ t < 360ms. 새 타격 없이 자세를 정리합니다. 공격 도중 다른 공격을 중복 수락하지 않습니다.'],
      idle:['자연 종료','360ms에 공격을 자연 종료하고 Idle로 복귀합니다.'],
      shell:['가시 명중','월드 선분과 x±19px·y−18..+3px 상자를 조회. 제거는 도전 동안 유지하며 점수·경험치·드롭 보상은 없습니다.'],
      npc:['NPC 반격 명중','NPC 피격 유예 0.45초·최소 재공격 대기 0.9초. 공격 위협은 마지막 관측 뒤 0.9초간 회피에 반영합니다.'],
      'fish-result':['C261 반격 명중','공통 apply_counter()에서 한 번 확정한 뒤, 서식지 물고기의 recover()·노출종료 선택을 실행합니다.'],
      cancel:['공격 취소·전환','Space DOWN·피격·지지 상실·실패/클리어·Pause·검수(/) 전환은 미실행 효과를 취소합니다. 확정된 제거는 유지하며 F2는 취소하지 않습니다.'],
      contact:['피격 조건·우선순위','재피격 방지가 해제된 유효 접촉만 처리. 가시는 코스 경계 실패·가시 접촉·새 입력/효과 순서로 검사합니다.'],
      clear:['상태 정리','공격·작업·예약 도약·회전·발사 준비·탄성 기회·공중제비를 정리합니다. 지상/공중 피격 자세를 구분합니다.'],
      knock:['넉백','위험 반대 방향 vx=±160px/s, vy=−165px/s. 지지를 해제하고 중력·지형 충돌을 계속 적용합니다.'],
      stun:['피격 경직','피격 뒤 360ms 동안 접지 이동 갱신·도약·작업 개시를 제한합니다.'],
      immune:['재피격 방지','피격 뒤 850ms까지 추가 피격을 차단합니다. 360ms 경직·착지 회복과 별도 시계입니다.'],
      normal:['재피격 방지 해제','850ms 이후에는 재피격이 가능합니다. 피격 자체가 실패를 뜻하지 않으며, 코스 경계를 이탈하면 별도로 실패합니다.'],
      failure:['복귀·실패','피격 자체는 Failed가 아닙니다. legacy 경계 x<−68, x>1028, y>585 이탈 시 실패합니다.'],
      static:['정적 조회 입구','Pond.counter()가 선분·현재 Hurt의 교차를 확인한 후 공통 후처리를 호출합니다.'],
      continuous:['연속 조회 입구','Game.resolve_strike()가 같은 틱의 대상 시작/종료 Hurt와 공격 궤적을 조회합니다. 선형 이동·변형, 허용 오차 0.0001px.'],
      'fish-guard':['확정 조건','Playing·attack·아직 반격되지 않음. 같은 반격을 중복 확정하거나 미확인 접촉을 적용하지 않습니다.'],
      apply:['공통 반격 확정','Pond.apply_counter()가 repel을 1회 기록하고 복귀 상태를 확정합니다. 두 조회 경로가 같은 메서드를 사용합니다.'],
      recover:['서식지 복귀 초기화','HabitatFish.recover(): kind=submerge·age=0, 현재 입 위치를 target_x·return_y로 저장합니다.'],
      exposure:['행동 트리 복귀','choose(노출종료)로 사실·의도·복귀 행동을 함께 갱신합니다. 테스트용 Pond는 기존 water_reentry를 유지합니다.'],
      pose:['물 접촉 포즈','반격 후처리가 끝난 현재 포즈로 E01 물 접촉을 준비합니다.'],
      register:['최종 물리 형상','복귀 포즈의 Hurt를 등록합니다. F2는 타격 당시 형상과 현재 형상을 구분합니다.']
    };
    function select(key){
      const d=descriptions[key];if(!d)return;
      root.querySelectorAll('[data-combat-node]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.combatNode===key)));
      root.querySelector('#tc-selected').textContent=d[0];root.querySelector('#tc-description').textContent=d[1];

    }
    function attack(){const t=Number(root.querySelector('#tc-time').value),key=t<78?'pre':t<162?'active':t<360?'recovery':'idle';root.querySelector('#tc-time-value').textContent=t+'ms · '+descriptions[key][0];root.querySelector('#tc-query').textContent=t>=78&&t<162?'타격 조회 가능':'새 타격 조회 없음';select(key);}
    function hit(){const t=Number(root.querySelector('#tc-hit-time').value);root.querySelector('#tc-hit-value').textContent=t+'ms · '+(t<360?'경직 + 재피격 방지':t<850?'경직 해제 · 재피격 방지 유지':'재피격 방지 해제');select(t<360?'stun':t<850?'immune':'normal');}
    root.querySelectorAll('[data-combat-node]').forEach(b=>b.addEventListener('click',()=>select(b.dataset.combatNode)));
    root.querySelectorAll('[data-time]').forEach(b=>b.addEventListener('click',()=>{root.querySelector('#tc-time').value=b.dataset.time;attack();}));
    root.querySelector('#tc-time').addEventListener('input',attack);root.querySelector('#tc-hit-time').addEventListener('input',hit);
    root.querySelector('#tc-attack-tab').addEventListener('click',attack);
    root.querySelector('#tc-hit-tab').addEventListener('click',hit);
    root.querySelector('#tc-fish-tab').addEventListener('click',()=>select('apply'));
    const tabs=[...root.querySelectorAll('[role=tab]')];
    tabs.forEach((tab,index)=>{
      tab.addEventListener('click',()=>tabs.forEach(t=>{const active=t===tab;t.setAttribute('aria-selected',String(active));t.setAttribute('tabindex',active?'0':'-1');t.classList.toggle('active',active);root.querySelector('#'+t.getAttribute('aria-controls')).hidden=!active;}));
      tab.addEventListener('keydown',e=>{const next={ArrowRight:(index+1)%tabs.length,ArrowLeft:(index+tabs.length-1)%tabs.length,Home:0,End:tabs.length-1}[e.key];if(next!==undefined){e.preventDefault();tabs[next].focus();tabs[next].click();}});
    });
    attack();
  })();

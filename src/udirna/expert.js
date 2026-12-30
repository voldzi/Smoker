(() => {
  "use strict";
  const root = document.querySelector("#expert");

  const L = (cs,en) => document.documentElement.lang === "cs" ? cs : en;
  const el = (parent, tag, text = "") => {
    const node = document.createElement(tag); node.textContent = text; parent.append(node); return node;
  };
  const button = (parent, title, action) => {
    const node = el(parent, "button", title); node.type = "button";
    node.addEventListener("click", async () => {
      node.disabled = true;
      try { await action(); } catch (e) { message.textContent = e.message; }
      finally { node.disabled = false; }
    });
    return node;
  };
  const field = (form, title, name, value, type = "text", values) => {
    const label = el(form, "label", title);
    const input = el(label, values ? "select" : "input");
    input.name = name;
    if (values) {
      for (const [k,v] of Object.entries(values)) el(input,"option",v).value = k;
    } else {
      input.type = type;
      if (type === "number") input.step = "any";
      if (type === "checkbox") input.checked = !!value;
    }
    input.value = value ?? "";
    return input;
  };
  const pick = (form,key,name,values,value) => field(form,name,key,value,"",{"":"—",...values});
  const number = (parent,key,name,value) => field(parent,name,key,value,"number");
  const val = (x,unit="") => x == null ? "—" : x.toLocaleString(document.documentElement.lang,{maximumFractionDigits:2})+unit;
  const time = x => val(x == null ? null : x/60, " min");
  const request = async (url, body) => {
    const response = await fetch(url, {cache:"no-store",signal:AbortSignal.timeout(15000),
      ...(body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {})});
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : L("Ověř údaje.","Check the values."));
    return result;
  };
  const guide = document.querySelector("#guide");
  const advance = document.querySelector("#advance");
  const message = el(root || guide || document.createDocumentFragment(),"p");
  message.setAttribute("role","status");
  if (advance) buttonReplacement();
  function buttonReplacement(){
    advance.onclick = async () => {
      if (!confirm(L("Přejít na další fázi?","Move to next phase?"))) return;
      advance.disabled=true;
      try { await request("/advance/"+advance.dataset.session,{phase:Number(advance.dataset.phase)}); location.reload(); }
      catch(e) { advance.after(document.createTextNode(e.message)); }
    };
  }
  if (guide) {
    const status=el(guide,"p");
    guide.ontoggle=async()=>{
      if(!guide.open || guide.dataset.loaded) return;
      try {
        const d=await request("/guide");
        guide.dataset.loaded="1";
        const box=el(guide,"div");box.className="settings-grid";
        const name=field(box,L("Sestava","Equipment"),"name",d.name);
        const wood=field(box,L("Palivo","Fuel"),"wood",d.wood);
        const position=field(box,L("Umístění sond","Probe positions"),"position",d.position);
        const goal=number(box,"goal",L("Sauna · cíl °C","Sauna · goal °C"),d.sauna_goal);
        const top=field(box,L("Sauna · horní","Sauna · top"),"top",d.sauna_top);
        const bottom=field(box,L("Sauna · dolní","Sauna · bottom"),"bottom",d.sauna_bottom);
        const extras=field(box,L("Další čidla Pi","Pi auxiliary sensors"),"extras",d.extras,"checkbox");
        const enabled=field(box,L("Použít při zahájení uzení","Use at start of smoking"),"enabled",d.enabled,"checkbox");
        el(guide,"p",L("Fáze nemění meze výstrah. Přechod potvrdíš ručně.","Phase ranges leave alarm limits unchanged. Advance manually."));
        const rows=el(guide,"div");
        const addPhase = (p={name:"",minutes:30,lower:65,upper:95,condition:"timer"})=>{
          if(rows.children.length>=8) return;
          const row=el(rows,"section");row.className="settings-grid";
          field(row,L("Fáze","Phase"),"name",p.name);
          number(row,"minutes","min",p.minutes);
          number(row,"lower",L("Dolní °C","Low °C"),p.lower);
          number(row,"upper",L("Horní °C","High °C"),p.upper);
          field(row,L("Připomenout","Prompt"),"condition",p.condition,"",{timer:L("Čas","Timer"),band:L("Pásmo","Band"),both:L("Obojí","Both")});
          button(row,L("Odebrat","Remove"),()=>row.remove());
        };
        d.phases.forEach(addPhase);
        button(guide,L("Přidat fázi","Add phase"),()=>addPhase());
        button(guide,L("Uložit novou verzi","Save new version"), async()=>{
          const phases=Array.from(rows.children,row=>Object.fromEntries(Array.from(row.querySelectorAll("input,select"), f=>[f.name,f.type==="number"?f.valueAsNumber:f.value])));
          if(!confirm(name.value+" · "+phases.map(p=>p.name+" "+p.minutes+" min "+p.lower+"–"+p.upper+" °C").join(" / "))) return;
          try {
            const saved=await request("/guide",{revision:d.revision,name:name.value,wood:wood.value,position:position.value,enabled:enabled.checked,phases,sauna_goal:goal.valueAsNumber,sauna_top:top.value,sauna_bottom:bottom.value,extras:extras.checked});
            d.revision=saved.revision;status.textContent=L("Uložena verze ","Saved version ")+d.revision;
          } catch(e) {status.textContent=e.message;}
        });
      } catch(e) {status.textContent=e.message;}
    };
  }
  if (!root) return;
  const history = document.querySelector("#history-session");
  const id = () => history?.value || root.dataset.session;

  const content = el(root,"div");
  let generation = 0;
  const save = async (data,change) => {
    if (data.id !== id()) return;
    await request("/journal/"+data.id,{revision:data.revision,...change});
    await refresh();
    message.textContent = L("Uloženo na Pi.","Saved to Pi.");
  };
  function edit(data,record) {
    const details = el(content,"details");
    const rating = !record;
    el(details,"summary",rating ? L("Zopakoval bych?","Would I repeat it?") : L("Upřesnit zápis","Edit entry"));
    const form = el(details,"div"); form.className = "settings-grid";
    if (rating) {
      const r = data.result || {};
      field(form,L("Zopakovat","Repeat"),"repeat",r.repeat,"checkbox");
      for (const [key,label] of [["juice",L("Šťavnatost","Juiciness")],["smoke",L("Kouř","Smoke")],["colour",L("Barva","Colour")]]) {
        const input = number(form,key,label+" (1–5)",r[key]); input.min=1; input.max=5; input.step=1;
      }
      field(form,L("Poznámka","Note"),"note",r.note).maxLength=240;
    } else {
      if (record.kind === "refuel") {
        pick(form,"amount",L("Množství","Amount"),{small:L("Malé","Small"),normal:L("Obvyklé","Usual"),large:L("Velké","Large")},record.amount);
        number(form,"pieces",L("Počet","Pieces"),record.pieces).step=1;
        number(form,"kg","kg",record.kg);
        field(form,L("Dřevo","Wood"),"wood",record.wood).maxLength=40;
        number(form,"moisture",L("Vlhkost (%)","Moisture (%)"),record.moisture);
        pick(form,"draft",L("Tah","Draft"),{same:L("Beze změny","Same"),open:L("Otevřít","Open"),close:L("Přivřít","Reduce")},record.draft);
        pick(form,"timing",L("Načasování","Timing"),{early:L("Brzy","Early"),right:L("Včas","On time"),late:L("Pozdě","Late")},record.timing);
      }
      const actual = number(form,"at",L("Čas od začátku (s)","Elapsed time (s)"),record.at);
      actual.max=record.recorded; actual.min=0;
      field(form,L("Chybný zápis","Invalid entry"),"void",record.void,"checkbox");
    }
    button(details,L("Uložit","Save"),async () => {
      const payload = {};
      for (const f of form.querySelectorAll("input,select")) {
        if (!f.reportValidity()) return;
        if (f.type === "checkbox") payload[f.name]=f.checked;
        else if (f.value) payload[f.name]=f.type === "number" ? f.valueAsNumber : f.value;
      }
      await save(data,rating ? {result:payload} : {entry:{event:record.seq,...payload}});
    });
  }
  function comparison(host,data) {
    const wood = d => d.actions.filter(a=>a.kind==="refuel" && !a.void);
    const alignment = el(host,"select"); alignment.ariaLabel=L("Zarovnat","Align");
    el(alignment,"option",L("Od začátku","From start")).value=-1;
    wood(data).forEach((_,i)=>el(alignment,"option",L("Přiložení ","Refuel ")+(i+1)).value=i);
    const selector = el(host,"select"); selector.ariaLabel=L("Vzor","Reference");
    el(selector,"option",L("Bez vzoru","No reference")).value="";
    for (const option of history?.options || []) {
      if (option.value!==data.id && option.dataset.profile === data.profile && option.dataset.state==="FINISHED")
        selector.append(option.cloneNode(true));
    }
    if (selector.length===1) selector.hidden=true;
    const hint = el(host,"p");
    const plot=el(host,"div");
    let other;
    function draw() {
      const i=+alignment.value;
      const overlay = other && (i<0 || wood(other)[i]) ? other : null;
      const tracks=[data,overlay].filter(Boolean);
      const origin=d=>wood(d)[i]?.at || 0;
      const visible=t=>i<0 || (t>=-300 && t<=900);
      const slice=d=>d.points.filter(p=>Number.isFinite(p.c) && visible(p.t-origin(d)));
      const points=tracks.flatMap(slice);
      plot.replaceChildren();
      if (!points.length) return;
      const min=Math.min(...points.map(p=>p.c),data.lower)-2;
      const max=Math.max(...points.map(p=>p.c),data.upper)+2;
      const left=i<0 ? 0 : -300;
      const right=i<0 ? Math.max(...tracks.map(d=>d.duration_s),1) : 900;
      const x=t=>65+(t-left)*688/(right-left);
      const y=c=>270-(c-min)*248/(max-min);
      const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
      const shape=(tag,attrs,text="")=>{
        const node=document.createElementNS(svg.namespaceURI,tag);
        for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
        node.textContent=text;svg.append(node);
      };
      svg.setAttribute("viewBox","0 0 780 320");svg.setAttribute("role","img");
      svg.setAttribute("aria-label",L("Teplota v čase, přerušovaně vzor","Temperature over time, dashed reference"));
      if (data.profile==="smoker") shape("rect",{x:65,y:y(data.upper),width:688,height:y(data.lower)-y(data.upper),fill:"#52a071",opacity:.18});
      for (const c of [min,(min+max)/2,max]) shape("text",{x:1,y:y(c),fill:"currentColor"},Math.round(c)+" °C");
      for (const t of [left,(left+right)/2,right]) shape("text",{x:x(t)-25,y:303,fill:"currentColor"},Math.round(t/60)+" min");
      for (const a of data.actions.filter(a=>!a.void && visible(a.at-origin(data)))) shape("line",{x1:x(a.at-origin(data)),x2:x(a.at-origin(data)),y1:18,y2:270,stroke:a.kind==="refuel"?"#eb8531":"#9175c8","stroke-dasharray":"6 5"});
      for (const d of tracks) {
        const path=slice(d).map((p,j,points)=> (j && p.segment===points[j-1].segment?"L":"M")+x(p.t-origin(d))+" "+y(p.c)).join(" ");
        shape("path",{d:path,stroke:d===data?"#1896cd":"currentColor","stroke-width":3,"stroke-dasharray":d===data?"none":"8 6",fill:"none"});
      }
      plot.append(svg);
      hint.textContent=other&&!overlay ? L("Vzor tento zásah nemá.","No matching event.") :
        L("Oranžová označuje přiložení. Modrá je tato dávka.","Orange marks refuels. Blue is this session.") +
        (overlay ? " · "+L("Čárkovaný vzor","Dashed reference")+" · "+val(overlay.metrics.within_pct,"%")+" · "+val(overlay.batch?.mass_kg," kg")+(overlay.result?.repeat?" ★":""):"");
    }
    selector.onchange=async()=>{
      const key=selector.value;
      other=null;draw();
      if (!key) return;
      try {const d=await request("/expert/"+key); if(key===selector.value && d.profile===data.profile) {other=d;draw();}}
      catch(e){hint.textContent=e.message;}
    };
    alignment.onchange=draw;draw();
  }
  async function refresh(){
    if(!root.open || !id()) return;
    const task=++generation;
    message.textContent=L("Načítám…","Loading…");
    const data=await request("/expert/"+id());
    if(task!==generation || data.id!==id()) return;
    message.textContent="";content.replaceChildren();
    const m=data.metrics;
    el(content,"h3",new Date(data.start).toLocaleString(document.documentElement.lang));
    if(data.uncertain) el(content,"p",L("Neúplný záznam","Incomplete recording"));
    if(data.profile==="smoker"){
      const fields=[
        [L("Zahřátí","Warm-up"),time(data.warmup_s)],[L("V pásmu","In range"),val(m.within_pct,"%")],
        [L("Pokrytí","Coverage"),val(m.coverage_pct,"%")],[L("Chybí","Missing"),time(m.missing_s)],
        [L("Pod / nad pásmem","Below / above band"),time(m.below_s)+" / "+time(m.above_s)],
        [L("Nejdelší výkyv","Longest excursion"), time(m.longest_outside_s)],
        [L("Odchylka","Excursion"),val(m.degree_minutes," °C·min")],[L("Překmit","Overshoot"),val(m.peak_over_c," °C")]];
      if (data.plan) {
        const plan=data.plan;
        el(content,"p",L("Doba podobných povedených dávek","Duration of similar successful batches")+" ("+plan.sources.length+") · "+time(plan.shortest_s)+" – "+time(plan.longest_s));
        const end=field(content,L("Příště chci skončit","Next desired finish"),"end","","datetime-local");
        const start=el(content,"p");
        start.setAttribute("role","status");
        end.oninput=()=>{
          const finish=new Date(end.value).getTime();
          const when=s=>new Date(finish-1000*s).toLocaleString(document.documentElement.lang);
          start.textContent=Number.isFinite(finish) ?
            L("Orientační začátek podle mediánu","Estimated start using the median")+" · "+when(plan.median_s)+
            L(" · podle nejdelší dávky "," · allowing for the longest batch ")+when(plan.longest_s):"";
        };
      } else {
        el(content,"p",L("Čas dalšího uzení odhadnu po třech obdobných dávkách označených k zopakování.","Timing needs three matching batches marked for repeat."));
      }
      const dl=el(content,"dl");dl.className="monitor-facts";
      fields.forEach(([label,value])=>{const box=el(dl,"div");el(box,"dt",label);el(box,"dd",value);});
    }
    if(data.sauna) {
      const s=data.sauna;
      el(content,"p",L("Cíl / zahřátí / pokles / návrat","Goal / warm-up / drop / recovery")+" · "+[val(s.goal," °C"),time(s.reached_s),val(s.loss," °C"),time(s.return_s)].join(" / "));
    }
    if(data.study && data.profile==="smoker") {
      const s=data.study;
      el(content,"p",L("Výzvy / předáno systému / bez akce","Alerts / handed off / unanswered")+" · "+[s.alerts,s.handed_off,s.unanswered].join(" / "));
      el(content,"p",L("Paliva dost / přerušeno","Enough fuel / interrupted")+" · "+s.enough+" / "+s.censored);
      el(content,"p",L("Chyba k mezi / model chladnutí","Error to limit / cooling model")+" · "+val(s.baseline_mae," min")+" / "+val(s.cooling_mae," min"));
      if(data.limits_changed) el(content,"p",L("Meze nebo měření se změnily. Souhrn používá počáteční nastavení.","Limits or sampling changed. Summary uses the initial settings."));
      el(content,"p",s.excluded ? L("Opravený čas nebo zneplatnění vyřadí dávku z učení.","Corrected or void entries exclude this batch from learning.") :
        s.personal_pairs ? L("Chyba odezvy / osobní odhad na zkoušku","Response error / trial personal model")+" ("+s.personal_pairs+") · "+val(s.response_mae," min")+" / "+val(s.personal_mae," min") :
        L("Osobní odhad čeká na podobné dávky s odezvou.","Personal estimate needs more comparable sessions with responses."));
      if(s.horizons.length) el(content,"p",s.horizons.map(h=>h.minute+" min · Δ "+val(h.error_c," °C")).join(" / "));
    }
    comparison(content,data);
    if(data.shared) el(content,"p",new Date(data.shared_at).toLocaleString()+" · "+data.shared);
    const labels={refuel:L("Přiložení","Refuel"),door:L("Dvířka","Door"),enough:L("Paliva je dost","Enough fuel")};
    for (const a of data.actions.slice().reverse()){
      el(content,"h3",(labels[a.kind]||L("Fáze","Phase"))+" · "+time(a.at)+(a.void?L(" · zrušeno"," · void"):""));
      if(a.at!==a.recorded) el(content,"p",L("Zapsáno","Logged")+" · "+time(a.recorded));
      const r=a.effect;
      if(r){
        el(content,"p",[
          r.mixed?L("Další zásah","Mixed"):r.truncated?L("Krátký záznam","Short window"):"",
          r.incomplete?L("Chybí údaje","Incomplete"):"",
          L("Pokles","Drop")+" "+val(r.drop_c," °C"),L("Minimum","Minimum")+" "+time(r.bottom_s),
          L("Začátek růstu","First rise")+" "+time(r.rise_s),L("Návrat","Recovery")+" "+time(r.return_s),
          r.always_in_band?L("V pásmu zůstalo","Stayed in range"):L("Do pásma","Into band")+" "+time(r.band_s),
          L("Cíl","Goal")+" "+time(r.goal_s),L("Překmit","Overshoot")+" "+val(r.overshoot_c," °C"),
          L("Další přiložení","Next refuel")+" "+time(r.next_s)].filter(Boolean).join(" · "));
      }
      if(["refuel","door"].includes(a.kind)) edit(data,a);
    }
    if(data.state==="FINISHED" && data.profile==="smoker") edit(data,null);
    const link=el(content,"a",L("Stáhnout rozbor JSON","Download JSON analysis"));
    link.href="/expert/"+data.id;link.download="expert.json";
  }
  button(root,L("Obnovit","Refresh"),refresh);
  function reload(){content.replaceChildren();refresh().catch(e=>{message.textContent=e.message;});}
  root.ontoggle=reload;
  history?.addEventListener("change",reload);
})();

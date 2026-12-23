PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Setting Panel</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark;--bg:#0f1f1a;--card:#173028;--line:#28493d;--ink:#e3efe9;--dim:#8fb0a2;--accent:#2fb37f;--on:#062017;--red:#ff8a80}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:var(--bg) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='48' height='48' fill='none' stroke='%231c382e'%3E%3Cpath d='M24 4l20 20-20 20L4 24z'/%3E%3Ccircle cx='24' cy='24' r='3'/%3E%3C/svg%3E");color:var(--ink);font:15px/1.5 system-ui,sans-serif;padding:12px 12px calc(90px + env(safe-area-inset-bottom))}
main{max-width:560px;margin:auto}
h1{font:600 21px Georgia,serif;margin:4px 4px 12px;overflow-wrap:anywhere}
.box{background:var(--card);border:1px solid var(--line);border-radius:12px;margin-bottom:12px;overflow:hidden}
.pad{padding:12px}
.row{display:flex;align-items:center;gap:12px;width:100%;padding:13px 14px;border:0;background:none;color:inherit;font:inherit;text-align:left;cursor:pointer}
.row+.row{border-top:1px solid var(--line)}
.row span{flex:1;min-width:0;overflow-wrap:anywhere}
.row small{display:block;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row i{font-style:normal;color:var(--dim)}
.ava{flex:none;width:40px;height:40px;border-radius:50%;background:var(--accent);color:var(--on);display:grid;place-items:center;font-weight:700}
.sw{flex:none;width:44px;height:26px;border-radius:13px;background:var(--dim);position:relative;transition:.2s}
.sw:after{content:"";position:absolute;width:20px;height:20px;top:3px;left:3px;border-radius:50%;background:#fff;transition:.2s}
.sw.on{background:var(--accent)}.sw.on:after{left:21px}
.chat{background:color-mix(in srgb,var(--accent) 18%,var(--bg));border-radius:12px;padding:12px;margin-bottom:12px}
.msg{background:var(--card);border-radius:14px 14px 14px 4px;padding:8px 12px;max-width:92%;overflow-wrap:anywhere}
.file{color:var(--accent);font-weight:600;margin-bottom:6px}
.cap{white-space:pre-wrap}
.cap blockquote{margin:2px 0;padding:2px 8px;border-left:3px solid var(--accent)}
.cap a{color:var(--accent)}
.spoil{background:var(--dim);color:transparent}
.kb{display:flex;gap:4px;margin-top:4px;max-width:92%}
.kb b{flex:1;text-align:center;padding:7px;border-radius:8px;background:var(--card);font-size:13px;overflow:hidden}
.note{color:var(--dim);font-size:13px;margin-top:6px}
input,textarea{width:100%;font:inherit;color:inherit;background:var(--bg);border:1px solid transparent;border-radius:8px;padding:9px 10px;margin-bottom:8px}
textarea{min-height:110px;resize:vertical}
:focus-visible{outline:2px solid var(--accent)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.chip{border:0;border-radius:16px;padding:5px 11px;background:var(--bg);color:inherit;font:13px system-ui;cursor:pointer}
label{display:block;font-weight:600;margin-bottom:4px}
.pair{display:flex;gap:6px}.pair .chip{flex:none;height:38px}
.user{display:flex;gap:12px;align-items:center}.user span{min-width:0;overflow-wrap:anywhere}.user small{display:block;color:var(--dim)}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}.stats .box{color:var(--dim)}.stats b{display:block;font:600 26px Georgia,serif;color:var(--ink)}
.seg{display:flex;gap:6px;margin-bottom:14px}.seg .chip{flex:1;padding:9px}.seg .on{background:var(--accent);color:var(--on)}
.save{position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));max-width:560px;margin:auto;border:0;border-radius:12px;padding:14px;background:var(--accent);color:var(--on);font:600 16px system-ui;cursor:pointer}
.save:disabled{opacity:.5}
#toast{position:fixed;top:10px;left:50%;transform:translateX(-50%);width:max-content;max-width:90%;background:var(--ink);color:var(--card);padding:8px 16px;border-radius:20px;display:none;z-index:9}
</style></head><body>
<main id="app"></main><div id="toast" role="status"></div>
<script>
const tg=window.Telegram.WebApp,app=document.getElementById("app");
tg.ready();tg.expand();
try{tg.setHeaderColor("#0f1f1a");tg.setBackgroundColor("#0f1f1a")}catch(e){}
let channels=[],bot="",me=null,ch=null,view="list",draft={},dirty=false,timer,seq=0,flush=null;
const esc=s=>String(s).replace(/&(?![a-z#0-9]+;)/gi,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
const val=s=>String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/"/g,"&quot;");
const store={get:(k,d)=>{try{return localStorage.getItem(k)??d}catch(e){return d}},set:(k,v)=>{try{localStorage.setItem(k,v)}catch(e){}}};
const sample={name:store.get("n","Blue.Box.S02E07.720p.WEB-DL.Hindi.x264.mkv"),cap:store.get("c","Blue Box S02 E07 Hindi 720p")};
function toast(m){const t=document.getElementById("toast");t.textContent=m;t.style.display="block";clearTimeout(t.h);t.h=setTimeout(()=>t.style.display="none",3000)}
async function api(path,body){
const r=await fetch("/api/"+path,{method:body?"POST":"GET",headers:{"X-Init-Data":tg.initData,"Content-Type":"application/json"},body:body&&JSON.stringify(body)});
const d=await r.json().catch(()=>({}));
if(!r.ok)throw new Error(d.error||"Something went wrong. Try again.");
return d}
function format(s){
let h=esc(s);
h=h.replace(/&lt;(\/?)(b|i|u|s|code|pre|blockquote)(\s+expandable)?&gt;/gi,"<$1$2>");
h=h.replace(/&lt;spoiler&gt;/gi,'<span class="spoil">').replace(/&lt;\/spoiler&gt;/gi,"</span>");
h=h.replace(/&lt;a href=(?:&quot;|')((?:https?|tg):[^'<>]*?)(?:&quot;|')&gt;([\s\S]*?)&lt;\/a&gt;/gi,'<a>$2</a>');
const d=document.createElement("div");d.innerHTML=h;return d.innerHTML}
const previewBox=()=>`<div class="chat"><div class="msg"><div class="file">📄 ${esc(sample.name)}</div><div class="cap" id="cap">Loading preview…</div></div><div id="kb"></div><div class="note" id="note"></div></div>`;
function refresh(){
clearTimeout(timer);const n=++seq;
timer=setTimeout(async()=>{try{
const d=await api(`channel/${ch.id}/preview`,{draft,file_name:sample.name,file_caption:sample.cap});
if(n!==seq||!document.getElementById("cap"))return;
const el=document.getElementById("cap");el.innerHTML=format(d.caption);
const len=el.textContent.length;
document.getElementById("kb").innerHTML=d.buttons.map(r=>`<div class="kb">${r.map(b=>`<b>${esc(b.text||"Button")}</b>`).join("")}</div>`).join("");
document.getElementById("note").textContent=[d.note,len>1024?`Too long: ${len}/1024 characters. Telegram will reject it.`:""].filter(Boolean).join(" ")
}catch(e){toast(e.message)}},350)}
function changed(k,v){draft[k]=v;dirty=true;tg.enableClosingConfirmation();refresh()}
function clean(){dirty=false;draft={};tg.disableClosingConfirmation()}
function go(v){view=v;clean();flush=null;window.scrollTo(0,0);v==="list"?tg.BackButton.hide():tg.BackButton.show();render();if(v==="list")load()}
function back(){
const leave=()=>go(view==="channel"?"list":"channel");
dirty?tg.showConfirm("Discard unsaved changes?",ok=>ok&&leave()):leave()}
tg.BackButton.onClick(back);
const row=(act,title,sub,end="›")=>`<button class="row" data-a="${act}"><span>${title}<small>${sub}</small></span>${end}</button>`;
const sw=on=>`<div class="sw ${on?"on":""}"></div>`;
const words=s=>s.split(/[,\n]+/).map(x=>x.trim()).filter(Boolean);
function render(){
if(view==="list")return renderList();
if(view==="channel")return renderChannel();
const titles={caption:"Caption",block:"Words remover",affix:"Prefix and suffix",replace:"Replace words",urls:"URL buttons"};
app.innerHTML=`<h1>${titles[view]}</h1>${previewBox()}<div class="box pad" id="ed"></div><button class="save" id="save">Save changes</button>`;
editors[view](document.getElementById("ed"));
document.getElementById("save").onclick=save;refresh()}
function renderList(){
app.innerHTML=`${me?`<div class="box pad user"><div class="ava">${esc([...me.name][0])}</div><span><b>${val(me.name)}</b><small>${me.username?"@"+val(me.username)+" · ":""}ID ${me.id}</small></span></div><div class="stats"><div class="box pad"><b>${channels.length}</b>Total channels</div><div class="box pad"><b>${channels.filter(c=>c.has_caption).length}</b>Captions set</div></div>`:""}<h1>Your channels</h1>${channels.length>6?'<input id="q" placeholder="Search channels">':""}<div class="box" id="l"></div><div class="box">${row("add","Add a channel","Make the bot admin in your channel","+")}</div>`;
const fill=q=>{document.getElementById("l").innerHTML=channels.filter(c=>c.title.toLowerCase().includes(q)).map(c=>`<button class="row" data-a="open" data-id="${c.id}"><div class="ava">${esc([...c.title][0]||"#")}</div><span>${esc(c.title)}<small>${c.has_caption?"Caption set":"No caption yet"}</small></span><i>›</i></button>`).join("")||'<div class="pad">No channels to show.</div>'};
fill("");const q=document.getElementById("q");if(q)q.oninput=()=>fill(q.value.toLowerCase())}
function renderChannel(){
const n=words(ch.block_words).length,r=words(ch.replace_words).length,u=ch.url_buttons.flat().length;
app.innerHTML=`<h1>${esc(ch.title)}</h1>${previewBox()}
<details class="box pad"><summary>Test with your own file</summary><p></p><label for="fn">File name</label><input id="fn" value="${val(sample.name)}"><label for="fc">Original caption</label><textarea id="fc">${val(sample.cap)}</textarea></details>
<div class="box">${row("caption","Caption",esc(ch.caption)||"Not set")}${row("block","Words remover",n?n+" blocked":"None")}${row("affix","Prefix and suffix",esc([ch.prefix,ch.suffix].filter(Boolean).join(" · "))||"Not set")}${row("replace","Replace words",r?r+" rules":"None")}${row("urls","URL buttons",u?u+" buttons":"None")}</div>
<div class="box">${row("link_remover","Link and username remover",ch.link_remover?"On":"Off",sw(ch.link_remover))}${row("emoji_remover","Emoji remover",ch.emoji_remover?"On":"Off",sw(ch.emoji_remover))}</div>
<div class="box">${row("reset",'<b style="color:var(--red)">Reset channel settings</b>',"Clears everything except URL buttons")}</div>`;
for(const[id,key,k]of[["fn","name","n"],["fc","cap","c"]])document.getElementById(id).oninput=e=>{sample[key]=e.target.value;store.set(k,e.target.value);if(key==="name")document.querySelector(".file").textContent="📄 "+e.target.value;refresh()};
refresh()}
const editors={
caption(el){
const ph="smart_file_name file_name default_caption file_size title year season episode audio language subtitle quality resolution source vcodec acodec extension empty".split(" ");
const styles={Bold:"b",Italic:"i",Underline:"u",Strike:"s",Mono:"code",Spoiler:"spoiler",Quote:"blockquote",Pre:"pre",Link:"a"};
el.innerHTML=`<textarea id="t" aria-label="Caption template" placeholder="{smart_file_name}">${val(ch.caption)}</textarea><label>Style the selected text</label><div class="chips">${Object.keys(styles).map(k=>`<button class="chip" data-s="${styles[k]}">${k}</button>`).join("")}</div><label>Insert file details</label><div class="chips">${ph.map(p=>`<button class="chip" data-p="${p}">{${p}}</button>`).join("")}</div><div class="note">Leave empty and save to remove the caption.</div>`;
const t=el.querySelector("#t"),put=s=>{t.setRangeText(s,t.selectionStart,t.selectionEnd,"end");changed("caption",t.value);t.focus()};
t.oninput=()=>changed("caption",t.value);
el.onclick=e=>{const{p,s}=e.target.dataset;const sel=t.value.slice(t.selectionStart,t.selectionEnd)||"Text";
if(p)put(`{${p}}`);if(s)put(s==="a"?`<a href="https://">${sel}</a>`:`<${s}>${sel}</${s}>`)}},
affix(el){
el.innerHTML=["prefix","suffix"].map(k=>`<label for="${k}">${k==="prefix"?"Prefix, before the caption":"Suffix, after the caption"}</label><textarea id="${k}">${val(ch[k])}</textarea><div class="seg" data-k="${k}">${[["New line",0],["Same line",1]].map(([n,v])=>`<button class="chip ${!!ch[k+"_inline"]===!!v?"on":""}" aria-pressed="${!!ch[k+"_inline"]===!!v}" data-v="${v}">${n}</button>`).join("")}</div>`).join("");
el.querySelectorAll("textarea").forEach(t=>t.oninput=()=>changed(t.id,t.value));
el.querySelectorAll(".seg button").forEach(b=>b.onclick=()=>{changed(b.parentNode.dataset.k+"_inline",b.dataset.v==="1");for(const x of b.parentNode.children){x.classList.toggle("on",x===b);x.setAttribute("aria-pressed",x===b)}})},
block(el){
let list=words(ch.block_words);
const draw=()=>{el.innerHTML=`<div class="chips">${list.map((w,i)=>`<button class="chip" data-i="${i}" aria-label="Remove ${esc(w)}">${esc(w)} ✕</button>`).join("")||'<span class="note">No blocked words.</span>'}</div><div class="pair"><input id="w" placeholder="Word or phrase, commas for several"><button class="chip" id="add">Add</button></div>`;
const add=()=>{const v=words(el.querySelector("#w").value);if(!v.length)return;list=[...new Set([...list,...v])];changed("block_words",list.join(", "));draw()};
flush=add;el.querySelector("#add").onclick=add;el.querySelector("#w").onkeydown=e=>e.key==="Enter"&&add();
el.querySelectorAll("[data-i]").forEach(b=>b.onclick=()=>{list.splice(b.dataset.i,1);changed("block_words",list.join(", "));draw()})};draw()},
replace(el){
const list=words(ch.replace_words).map(x=>{const m=x.match(/^(\S+)\s+(.*)$/);return m?[m[1],m[2]]:[x,""]});
const push=()=>changed("replace_words",list.filter(p=>p[0]||p[1]).map(p=>p[0].trim()+" "+p[1].trim()).join(", "));
const draw=()=>{el.innerHTML=list.map((p,i)=>`<div class="pair"><input data-i="${i}" data-j="0" value="${val(p[0])}" placeholder="Find one word"><input data-i="${i}" data-j="1" value="${val(p[1])}" placeholder="Replace with"><button class="chip" data-d="${i}" aria-label="Delete rule">✕</button></div>`).join("")+'<button class="chip" id="add">Add rule</button>';
el.querySelectorAll("input").forEach(x=>x.oninput=()=>{let v=x.value.replace(/,/g,"");if(x.dataset.j==="0")v=v.replace(/\s/g,"");x.value=v;list[x.dataset.i][x.dataset.j]=v;push()});
el.querySelectorAll("[data-d]").forEach(b=>b.onclick=()=>{list.splice(b.dataset.d,1);push();draw()});
el.querySelector("#add").onclick=()=>{list.push(["",""]);draw()}};draw()},
urls(el){
const rows=JSON.parse(JSON.stringify(ch.url_buttons));
const push=()=>changed("url_buttons",rows);
const draw=()=>{el.innerHTML=rows.map((r,i)=>`<label>Row ${i+1}</label>${r.map((b,j)=>`<div class="pair"><input data-i="${i}" data-j="${j}" data-k="text" value="${val(b.text)}" placeholder="Button name"><input data-i="${i}" data-j="${j}" data-k="url" value="${val(b.url)}" placeholder="Link"><button class="chip" data-d="${i},${j}" aria-label="Delete button">✕</button></div>`).join("")}<div class="chips"><button class="chip" data-r="${i}">Add button beside</button></div>`).join("")+'<button class="chip" id="add">Add new row</button>';
el.querySelectorAll("input").forEach(x=>x.oninput=()=>{const{i,j,k}=x.dataset;rows[i][j][k]=x.value;push()});
el.querySelectorAll("[data-r]").forEach(b=>b.onclick=()=>{rows[b.dataset.r].push({text:"",url:""});draw()});
el.querySelectorAll("[data-d]").forEach(b=>b.onclick=()=>{const[i,j]=b.dataset.d.split(",");rows[i].splice(j,1);if(!rows[i].length)rows.splice(i,1);push();draw()});
el.querySelector("#add").onclick=()=>{rows.push([{text:"",url:""}]);draw()}};draw()}
};
async function save(){
if(flush)flush();
if(!dirty)return go("channel");
const b=document.getElementById("save");b.disabled=true;
try{ch=await api("channel/"+ch.id,draft);toast("Saved");go("channel")}
catch(e){b.disabled=false;toast(e.message)}}
app.onclick=async e=>{
const b=e.target.closest("[data-a]");if(!b||b.disabled)return;const a=b.dataset.a;
try{
if(a==="add")return tg.openTelegramLink(`https://t.me/${bot}?startchannel=true`);
if(a==="open"){b.disabled=true;ch=await api("channel/"+b.dataset.id);return go("channel")}
if(a==="link_remover"||a==="emoji_remover"){b.disabled=true;ch=await api("channel/"+ch.id,{[a]:!ch[a]});return render()}
if(a==="reset")return tg.showConfirm(`Reset all caption settings for ${ch.title}?`,async ok=>{if(!ok)return;try{ch=await api(`channel/${ch.id}/reset`,{});toast("Settings reset");render()}catch(x){toast(x.message)}});
go(a)
}catch(x){b.disabled=false;toast(x.message)}};
async function load(){
try{const d=await api("channels");channels=d.channels;bot=d.bot;me=d.user;if(view==="list")renderList()}
catch(e){app.innerHTML=`<div class="box pad">${esc(e.message)}</div>`}}
app.innerHTML='<div class="box pad">Loading your channels…</div>';
load();
</script></body></html>"""

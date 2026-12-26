"use strict";
(() => {
const CFG = {apiKey:"AIzaSyAVjuWiu16eAoSMrhP_CDpcOGquDROer0A", authDomain:"marks-f2315.firebaseapp.com", projectId:"marks-f2315", appId:"1:120917301528:web:dc4848bb9e2edcf06b266d"};
const ADMIN = "dRM1wi3GQmbHquKKmt5YdBGwjos2";
const el = (tag, html, cls) => { const e = document.createElement(tag); e.innerHTML = html; if (cls) e.className = cls; return e; };
const hide = (id, on) => $(id).classList.toggle("hidden", on);
["welcome","work","bar"].forEach(i => hide(i, true));
const box = el("div", `<h2>Login</h2><label>Email</label><input id="lvE" type="email"><label>Password</label><input id="lvP" type="password">
  <button class="small" id="lvGo" style="margin-top:10px">Login</button><div id="lvMsg"></div>`, "card");
$("welcome").before(box);
const say = (id, t, err) => $(id).innerHTML = `<div class="msg ${err?"err":"ok"}">${esc(t)}</div>`;
if (typeof firebase === "undefined") return say("lvMsg", "Internet is needed to open the app. Connect and reload.", true);
firebase.initializeApp(CFG);
const auth = firebase.auth(), db = firebase.firestore();
db.enablePersistence().catch(() => {});
const fail = e => note("Not saved online: " + e.message, true);
$("lvGo").onclick = () => auth.signInWithEmailAndPassword($("lvE").value.trim(), $("lvP").value).catch(() => say("lvMsg", "Wrong email or password, or no internet.", true));

// drop anything left from the old file-based page only after the user agrees
if (!store.get("live")){
  const old = Object.values(work).some(b => b.touched);
  if (!old || confirm("This phone has marks from the old file system. Press OK to erase them (only if you have already exported them).")){
    ["setup","work","sedits","hedits"].forEach(store.del); setup = null; work = {}; sedits = {}; hedits = {}; store.set("live", 1);
  } else return say("lvMsg", "Export the old marks using the old page first.", true);
}

let me = null, admin = false, unsub = [], timer = null, dirty = false;
const typing = () => /INPUT|TEXTAREA/.test((document.activeElement||{}).tagName) && $("work").contains(document.activeElement);
const redraw = () => { if (typing()){ dirty = true; return; } dirty = false; if (setup && Object.keys(setup.classes).length) renderAll(); };
document.addEventListener("focusout", () => setTimeout(() => dirty && redraw(), 300));
const C = c => db.collection("classes").doc(c);

auth.onAuthStateChanged(async user => {
  unsub.forEach(f => f()); unsub = [];
  hide("work", true); hide("bar", true); box.classList.toggle("hidden", !!user);
  if (!user){ setup = null; return; }
  try {
    admin = user.uid === ADMIN;
    me = admin ? {name:"Admin"} : (await db.doc("users/"+user.uid).get()).data();
    if (!me) throw new Error("This account is not set up. Ask the admin.");
    await load();
  } catch(e){ box.classList.remove("hidden"); say("lvMsg", e.message, true); }
  logout.classList.remove("hidden");
});
const logout = el("button", "Logout", "alt small hidden");
logout.onclick = () => { ["setup","work","sedits","hedits"].forEach(store.del); auth.signOut().then(() => location.reload()); };
box.before(logout);

async function load(){
  const cfg = (await db.doc("config/school").get()).data();
  if (admin) adminPanel(cfg);
  if (!cfg) { if (!admin) throw new Error("The school data is not uploaded yet."); return; }
  const names = cfg.classList.filter(c => admin || (me.classes[c]||[]).length);
  const pending = (store.get("setup")||{}).classes || {};   // students added while offline
  setup = {...cfg, grade_scale:JSON.parse(cfg.grade_scale), teacher:me.name, created:"live", classes:{}, marks:{}, max:JSON.parse(JSON.stringify(cfg.max)), hpc:{}, photos:{},
           signatures:(await db.doc("config/signatures").get()).data() || {teacher:{}, teacher_name:{}}};
  let hasHpc = false;
  for (const c of names){
    const all = cfg.subjects[c], mine = admin ? all : me.classes[c], ct = admin || (me.classTeacher||[]).includes(c);
    setup.classes[c] = {subjects:mine, all_subjects: ct ? all : mine, students:((pending[c]||{}).students||[]).filter(x => x.isNew).map(x => ({...x, saving:false}))};
    setup.marks[c] = {}; setup.hpc[c] = {}; setup.max[c] = setup.max[c] || {};
    unsub.push(C(c).collection("students").onSnapshot(s => {
      setup.classes[c].students = s.docs.map(d => d.data()).sort((a,b) => a.roll-b.roll)
        .concat(setup.classes[c].students.filter(x => x.isNew)); redraw(); }, fail));
    for (const e of cfg.exams) for (const sub of (ct ? all : mine))
      unsub.push(C(c).collection("marks").doc(e+"__"+sub).onSnapshot(d => {
        if (!d.exists) return; const x = d.data();
        (setup.marks[c][e] = setup.marks[c][e] || {})[sub] = x.marks || {};
        if (x.max) (setup.max[c][e] = setup.max[c][e] || {})[sub] = x.max;
        redraw(); }, fail));
    if (ct){
      hasHpc = true;
      unsub.push(C(c).collection("hpc").onSnapshot(s => { s.forEach(d => { const x = d.data();
        ((setup.hpc[c][x.term] = setup.hpc[c][x.term] || {}))[x.roll] = x.fields; }); redraw(); }, fail));
      const ph = await C(c).collection("photos").get(); setup.photos[c] = {}; ph.forEach(d => setup.photos[c][d.id] = d.data().jpg);
    }
  }
  if (!hasHpc) delete setup.hpc_meta;
  hide("work", !names.length); hide("bar", !names.length);
  ["exportBtn","shareBtn","resetBtn"].forEach(i => hide(i, true));
  if ($("setupFile2")) $("setupFile2").closest(".card").classList.add("hidden");
  if (names.length) start();
  $("who").textContent = "Teacher: " + me.name + "  -  live";
  hide("welcome", true);
}

// ---------- send what was typed to the online database ----------
async function push(){
  if (!setup || !me) return;
  for (const [k,b] of Object.entries(work)){
    if (!b.touched || !setup.classes[b.cls]) continue;
    const mx = b.max ?? baseMax(b.cls,b.exam,b.sub) ?? 100, send = {};
    const base = ((setup.marks[b.cls][b.exam] = setup.marks[b.cls][b.exam] || {})[b.sub] = baseMarks(b.cls,b.exam,b.sub));
    for (const [roll,t] of Object.entries(b.marks)){
      const r = check(t, mx); if (!r.ok) continue;
      if (r.norm !== (base[roll] ?? "")) send[roll] = base[roll] = r.norm;
      delete b.marks[roll];
    }
    if (Object.keys(send).length || mx !== baseMax(b.cls,b.exam,b.sub)){
      (setup.max[b.cls][b.exam] = setup.max[b.cls][b.exam] || {})[b.sub] = mx;
      C(b.cls).collection("marks").doc(b.exam+"__"+b.sub).set({exam:b.exam, subject:b.sub, max:mx, marks:send}, {merge:true}).catch(fail);
    }
    if (!Object.keys(b.marks).length) delete work[k];
  }
  for (const [c,cl] of Object.entries(setup.classes)) for (const st of cl.students.filter(x => x.isNew && !x.saving)){
    const name = effName(c,st).trim(), phone = digits(effPhone(c,st)); if (!nameOk(name) || !phoneOk(phone)) continue;
    st.saving = true;
    let roll = st.roll;
    db.runTransaction(async t => { roll = st.roll; while ((await t.get(C(c).collection("students").doc(String(roll)))).exists) roll++;
      t.set(C(c).collection("students").doc(String(roll)), {roll, name, phone, added:true}); })
    .then(() => { if (roll !== st.roll) moveRolls(c, [[st.roll, roll]]); delete sedits[sk(c,st.roll)]; st.isNew = false; st.roll = roll; st.name = name; st.phone = phone;
      setup.classes[c].students = setup.classes[c].students.filter((x,i,a) => a.findIndex(y => y.roll===x.roll)===i); redraw(); })
    .catch(() => { st.saving = false; });          // offline: tried again at the next change
  }
  for (const s of studentChanges().out){
    const st = setup.classes[s.class].students.find(x => x.roll===s.roll);
    st.name = s.name; st.phone = s.phone; delete sedits[sk(s.class,s.roll)];
    C(s.class).collection("students").doc(String(s.roll)).set({name:s.name, phone:s.phone}, {merge:true}).catch(fail);
  }
  for (const h of hpcChanges().out){
    const t = (setup.hpc[h.class][h.term] = setup.hpc[h.class][h.term] || {});
    t[h.roll] = {...t[h.roll], ...h.fields}; delete hedits[[h.class,h.term,h.roll].join("|")];
    C(h.class).collection("hpc").doc(h.term+"__"+h.roll).set({term:h.term, roll:h.roll, fields:h.fields}, {merge:true}).catch(fail);
  }
  store.set("work", work); store.set("sedits", sedits); store.set("hedits", hedits);
  if (setup && Object.keys(setup.classes).length) updateStatus();
}
const later = () => { clearTimeout(timer); timer = setTimeout(push, 1500); };
["input","click","focusout"].forEach(ev => $("work").addEventListener(ev, later));
window.addEventListener("online", later);

// ---------- admin ----------
function adminPanel(cfg){
  if ($("adm")) return;
  const list = cfg ? cfg.classList : [];
  const a = el("div", `<h2>Admin</h2><label>1. Upload school data (phone_setup_admin.json)</label><input type="file" id="adFile"><div id="adM1"></div>
   <label style="margin-top:14px">2. Add or update a teacher</label><input id="tN" placeholder="Teacher name"><input id="tE" type="email" placeholder="Email"><input id="tP" placeholder="Password (6 or more, new teacher only)">
   <select id="tC">${list.map(c => `<option>${esc(c)}</option>`).join("")}</select><div id="tS"></div>
   <label><input type="checkbox" id="tCT" style="width:auto"> Class teacher of this class</label><button class="small" id="tGo">Save teacher</button><div id="adM2"></div>
   <label style="margin-top:14px">3. Bring data to the PC app</label><button class="small alt" id="adDl">Download marks file</button>`, "card");
  a.id = "adm"; box.after(a);
  const subs = () => $("tS").innerHTML = ((cfg && cfg.subjects[$("tC").value]) || []).map(s => `<label><input type="checkbox" style="width:auto" value="${esc(s)}"> ${esc(s)}</label>`).join("");
  $("tC").onchange = subs; subs();
  $("adFile").onchange = e => e.target.files[0] && upload(e.target.files[0]).catch(x => say("adM1", x.message, true));
  $("tGo").onclick = () => saveTeacher().catch(x => say("adM2", x.message, true));
  $("adDl").onclick = download;
}
async function upload(file){
  const d = JSON.parse(await file.text());
  if (d.type !== "marks_setup" || d.teacher !== "Admin" || !d.hpc_meta) throw new Error("Choose the 'Everything (Admin)' setup file made with the class-teacher box ticked.");
  if (!confirm("Upload? Online marks and students with the same class and roll will be replaced.")) return;
  const names = Object.keys(d.classes);
  say("adM1", "Uploading... keep this page open.");
  await db.doc("config/school").set({school:d.school, exams:d.exams, grade_scale:JSON.stringify(d.grade_scale), pass_percent:d.pass_percent,
    hpc_meta:d.hpc_meta, max:d.max, classList:names, subjects:Object.fromEntries(names.map(c => [c, d.classes[c].all_subjects]))});
  await db.doc("config/signatures").set(d.signatures);
  for (const c of names){
    for (const s of d.classes[c].students) await C(c).collection("students").doc(String(s.roll)).set(s);
    for (const [e,bySub] of Object.entries(d.marks[c])) for (const [sub,marks] of Object.entries(bySub))
      await C(c).collection("marks").doc(e+"__"+sub).set({exam:e, subject:sub, max:d.max[c][e][sub], marks});
    for (const [term,rows] of Object.entries(d.hpc[c])) for (const [roll,fields] of Object.entries(rows))
      await C(c).collection("hpc").doc(term+"__"+roll).set({term, roll:Number(roll), fields});
    for (const [roll,jpg] of Object.entries(d.photos[c])) await C(c).collection("photos").doc(roll).set({jpg});
    say("adM1", c + " uploaded...");
  }
  say("adM1", "Done. Reloading."); setTimeout(() => location.reload(), 1500);
}
async function saveTeacher(){
  const name = $("tN").value.trim(), email = $("tE").value.trim().toLowerCase(), c = $("tC").value;
  const subs = [...$("tS").querySelectorAll("input:checked")].map(i => i.value);
  if (!name || !email || !c || !subs.length) throw new Error("Fill name, email, class and subjects.");
  const found = await db.collection("users").where("email","==",email).get();
  let uid = found.empty ? null : found.docs[0].id;
  if (!uid){                                       // second app so that the admin stays logged in
    const app = firebase.apps.find(x => x.name==="mk") || firebase.initializeApp(CFG, "mk");
    uid = (await app.auth().createUserWithEmailAndPassword(email, $("tP").value)).user.uid;
    await app.auth().signOut();
  }
  const F = firebase.firestore.FieldValue;
  await db.doc("users/"+uid).set({name, email, classes:{[c]:subs}, classTeacher: $("tCT").checked ? F.arrayUnion(c) : F.arrayRemove(c)}, {merge:true});
  say("adM2", `Saved: ${name} - ${c}`);
}
function download(){
  const out = {type:"marks_entry", version:3, teacher:"Online", created:stamp(), entries:[], students:[], new_students:[], hpc:[]};
  for (const [c,cl] of Object.entries(setup ? setup.classes : {})){
    for (const s of cl.students) (s.added ? out.new_students : out.students).push({class:c, roll:s.roll, name:s.name, phone:s.phone||""});
    for (const [e,bySub] of Object.entries(setup.marks[c])) for (const [sub,m] of Object.entries(bySub))
      out.entries.push({class:c, exam:e, subject:sub, max:setup.max[c][e][sub], marks:Object.fromEntries(Object.entries(m).filter(x => x[1] !== ""))});
    for (const [term,rows] of Object.entries(setup.hpc[c])) for (const [roll,fields] of Object.entries(rows)) out.hpc.push({class:c, roll:Number(roll), term, fields});
  }
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(out)])); a.download = "marks_online.json"; document.body.appendChild(a); a.click(); a.remove();
}
})();

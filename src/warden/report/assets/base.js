const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = n => Number(n).toLocaleString("es-ES");
const plural = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many}`;
const sevTag = s => `<span class="sev ${esc(s)}">${esc(s)}</span>`;
const items = a => `<ul>${a.map(x => `<li>${esc(x)}</li>`).join("")}</ul>`;
const kpis = rows => rows.map(([label, v]) => `<div class="kpi"><b>${typeof v === "number" ? fmt(v) : esc(v)}</b><span>${esc(label)}</span></div>`).join("");
function copy(text, btn){
  const old = btn.textContent, done = t => { btn.textContent = t; setTimeout(() => btn.textContent = old, 1600); };
  const fallback = () => {   // el portapapeles moderno puede no estar disponible en ficheros locales
    const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select();
    const ok = document.execCommand("copy"); t.remove(); done(ok ? "Copiado" : "No se pudo copiar"); };
  navigator.clipboard ? navigator.clipboard.writeText(text).then(() => done("Copiado"), fallback) : fallback();
}

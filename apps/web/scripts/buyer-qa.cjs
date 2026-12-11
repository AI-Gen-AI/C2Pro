#!/usr/bin/env node
"use strict";
/*
 * Buyer acceptance, read-only, independent of CI smoke. Run from apps/web:
 *   C2PRO_QA_PROJECT_ID=<id> C2PRO_QA_STORAGE_STATE_JSON=<secret> \
 *     node scripts/buyer-qa.cjs
 * Provision the session secret outside the shell history. Optional:
 * C2PRO_QA_BASE_URL (pilot default; G2-approved https Vercel preview only),
 * C2PRO_QA_STORAGE_STATE (private 0600 file instead of JSON),
 * C2PRO_QA_OUTPUT_DIR (private parent outside the repository),
 * C2PRO_QA_SYNTHETIC=1 ONLY for a G2-designated public synthetic project.
 * Default: completely redact capture content; no raw private screenshots,
 * no traces, no video, no request/response logging, no report file retention.
 * --self-test: isolated, browser-rendered HTML fixture, NOT pilot acceptance.
 */
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("@playwright/test");
const PILOT = "https://c2pro-jv1-uat-aigen.vercel.app";
const TIMEOUT = 15000;
const TASKS = ["P1", "P2", "P3", "P4", "P5"];
const visible = async (l, timeout = TIMEOUT) => {
  try { await l.first().waitFor({ state: "visible", timeout }); return true; }
  catch { return false; }
};
const check = (condition, reason) => { if (!condition) throw new Error(reason); };
const normalize = (s) => s.normalize("NFKC").replace(/[«»]/g, "").replace(/\s+/g, " ").trim();
const safe = (code, reason) => ({ status: code, reason });
const no = (reason) => safe("NO DISPONIBLE", reason);
const fail = (reason) => safe("FALLO", reason);
const ok = (reason) => safe("OK", reason);
function target() {
  const u = new URL(process.env.C2PRO_QA_BASE_URL || PILOT);
  check(u.protocol === "https:" && !u.username && !u.password && u.pathname === "/" &&
    !u.search && !u.hash && (u.origin === PILOT || /^c2pro-[a-z0-9-]+\.vercel\.app$/.test(u.hostname)),
    "Destino no autorizado");
  return u.origin;
}
async function state() {
  if (process.env.C2PRO_QA_STORAGE_STATE_JSON)
    return JSON.parse(process.env.C2PRO_QA_STORAGE_STATE_JSON);
  const filename = process.env.C2PRO_QA_STORAGE_STATE;
  if (!filename) return null;
  const stat = await fs.stat(filename);
  check((stat.mode & 0o077) === 0, "Session file must be private");
  return JSON.parse(await fs.readFile(filename, "utf8"));
}
async function screenshot(page, task, dir, synthetic, result) {
  const filename = path.join(dir, task + ".png");
  if (synthetic) {
    // Even synthetic captures exclude account identity and navigation chrome.
    await page.screenshot({ path: filename, animations: "disabled",
      mask: [page.locator("header,aside,nav,[data-testid='user-menu']")], maskColor: "#4b5563" });
  } else {
    // Fail-closed: do not persist a single private pixel. A fully obscured
    // screen with a safe status overlay is less informative, but publishable.
    const redacted = await page.context().newPage();
    try {
      await redacted.setContent("<main style='font:24px sans-serif;background:#e5e7eb;padding:48px;height:80vh'><h1>C2Pro | " +
        task + "</h1><p>" + result.status + "</p><p>Pantalla contractual ocultada por confidencialidad.</p></main>");
      await redacted.screenshot({ path: filename });
    } finally { await redacted.close(); }
  }
  await fs.chmod(filename, 0o600);
}
async function run(page, origin, project, dir, synthetic) {
  const results = {};
  const root = origin + "/projects/" + project;
  let pending = null, critical = null;
  let blockedWrites = 0;
  // Prevent all business API mutations, even if a future UI changes.
  // P5 supports browser downloads via GET or client-generated blobs only.
  await page.context().route("**/api/**", async route => {
    if (!["GET", "HEAD", "OPTIONS"].includes(route.request().method())) {
      blockedWrites++;
      await route.abort("blockedbyclient");
    } else await route.continue();
  });
  const authLost = () => !page.url().startsWith(root);
  async function go(suffix) {
    const response = await page.goto(root + suffix, { waitUntil: "domcontentloaded", timeout: 30000 });
    if (response && [401,403].includes(response.status())) return false;
    return !authLost();
  }
  async function step(task, fn) {
    try { results[task] = await fn(); }
    catch { results[task] = fail("Comprobación de navegador no superada."); }
    try { await screenshot(page, task, dir, synthetic && !authLost(), results[task]); }
    catch { results[task] = fail("No se pudo conservar una captura segura."); }
  }
  await step("P1", async () => {
    const start = Date.now();
    if (!await go("")) return no("Sesión QA no válida o acceso al proyecto denegado.");
    if (!await visible(page.getByTestId("review-report"))) {
      if (await visible(page.getByTestId("report-empty"), 500)) return no("Informe aún no disponible.");
      return fail("Resumen no muestra el informe de revisión.");
    }
    const report = page.getByTestId("review-report");
    if (await report.getByTestId("report-integrity").isVisible()) return fail("El informe señala resultados incompletos.");
    const controls = report.getByTestId("report-controls").locator("tbody tr");
    if (await controls.count() !== 20) return fail("La matriz no contiene 20 controles EPC.");
    const countText = await report.getByTestId("report-decisions").innerText();
    const m = countText.match(/^\s*(\d+)\s+hallazgo/);
    if (!m) return fail("No hay recuento explícito de decisiones.");
    pending = Number(m[1]);
    const priority = report.getByTestId("report-top-list").locator("li");
    if (await priority.count() < 3) return fail("No hay tres riesgos prioritarios para el ensayo.");
    for (let i=0;i<3;i++) {
      if (!(await priority.nth(i).locator("[data-testid^='report-ask-']").isVisible()))
        return fail("Un riesgo prioritario no muestra qué pedir.");
    }
    critical = priority.filter({hasText:/Gravedad crítica/i}).first();
    if (!await critical.isVisible()) critical = report.locator("[data-testid^='report-group-'] [data-testid^='report-finding-']").filter({hasText:/Gravedad crítica/i}).first();
    if (Date.now()-start>120000) return fail("Carga y lectura técnica superan 120 s.");
    return ok("Tres riesgos con qué pedir y 20 controles visibles; comprensión humana pendiente.");
  });
  await step("P2", async () => {
    if (!critical || !await critical.isVisible()) return no("No hay crítico accesible desde Resumen.");
    // Read quote in memory from the corresponding expanded finding. The text
    // never goes to the URL, report, command line or log.
    const id = await critical.getAttribute("data-testid");
    const expanded = page.locator("[data-testid^='report-group-']").getByTestId(id || "missing");
    const quote = expanded.locator("figure").first();
    if (!await quote.isVisible()) return fail("El primer crítico no ofrece cita de origen.");
    const expected = normalize(await quote.locator("blockquote").innerText());
    const link = critical.getByRole("link", {name:/Ver en el documento/i}).first();
    if (!await link.isVisible()) return fail("El primer crítico no permite abrir evidencia.");
    const href = new URL(await link.getAttribute("href"), origin);
    const expectedPage = href.searchParams.get("page");
    if (href.origin!==origin || !href.pathname.startsWith("/projects/"+project+"/evidence") ||
        !expectedPage || !/^[1-9]\d*$/.test(expectedPage) || !expected ||
        decodeURIComponent(href.href).includes(expected))
      return fail("Enlace de evidencia inválido o sin página.");
    await link.click();
    if (!await visible(page.locator("mark[data-quote-highlight]"),30000))
      return fail("El PDF no muestra cita resaltada.");
    const pageLayer = page.locator('.react-pdf__Page[data-page-number="'+expectedPage+'"]');
    if (!await visible(pageLayer,3000)) return fail("La página renderizada no coincide con la cita.");
    const marks = pageLayer.locator("mark[data-quote-highlight]");
    const marked = normalize((await marks.allTextContents()).join(" "));
    if (!marked || marked.replace(/\s/g,"")!==expected.replace(/\s/g,""))
      return fail("El resaltado no coincide con la cita de origen.");
    return ok("Cita exacta resaltada en la página prevista, en un clic.");
  });
  await step("P3", async () => {
    if (!await go("/review")) return no("Acceso a Revisión no disponible.");
    if (!await visible(page.getByTestId("review-page"))) return fail("Revisión no carga.");
    if (await page.getByTestId("review-target-unavailable").isVisible()) return no("Revisión no accesible.");
    if (await page.locator("[data-testid^='review-findings-error-']").count()) return fail("Error al leer hallazgos.");
    const panels = page.getByRole("region",{name:"Hallazgos de este análisis"});
    if (!await visible(panels, 5000)) {
      if (pending===0 && await page.getByTestId("review-empty").isVisible()) return ok("Cero decisiones pendientes, coherente con Resumen.");
      return no("No hay panel de hallazgos accesible.");
    }
    if (await page.locator("[data-testid^='review-findings-readonly-']").count())
      return fail("El usuario no tiene permisos de decisión.");
    let count=0;
    for (const panel of await panels.all()) {
      const compact=panel.getByTestId("compact-findings-progress");
      if (await compact.isVisible()) {
        const match=(await compact.innerText()).match(/(\d+)\s+sin decisión/i);
        if (!match) return fail("No se puede contar la lista compacta.");
        count+=Number(match[1]);
      } else {
        const badges=panel.locator("[data-testid^='finding-current-']:visible");
        count+=(await badges.allTextContents()).filter(x=>/^\s*(sin decisión|pendiente de decisión|por decidir|pendiente)\s*$/i.test(x)).length;
        if (!(await badges.count()) && pending!==0) return fail("No hay estados individuales verificables.");
      }
    }
    if (pending===null || count!==pending) return fail("El recuento de Revisión no coincide con Resumen.");
    if (count>10) return fail("Más de 10 decisiones pendientes.");
    return ok("Hasta 10 decisiones pendientes, recuento conciliado; tiempo humano pendiente.");
  });
  await step("P4", async () => {
    if (!await go("/alerts")) return no("Acceso a Alertas no disponible.");
    const filter=page.getByLabel("Filtrar por gravedad");
    if (!await visible(filter)) return fail("Filtro de gravedad no disponible.");
    const rows=page.locator("[data-testid^='alert-row-']");
    const sev=page.locator("[data-testid^='alert-severity-']");
    const criticalCount=(await sev.allTextContents()).filter(x=>/cr[ií]tica/i.test(x)).length;
    if (!criticalCount) return no("Sin alertas críticas previas para verificar el filtro.");
    await filter.selectOption("critical");
    await page.waitForFunction(() => {
      const nodes=Array.from(document.querySelectorAll("[data-testid^='alert-severity-']"));
      return nodes.length>0 && nodes.every(n=>/cr[ií]tica/i.test(n.textContent||""));
    },undefined,{timeout:TIMEOUT});
    if (await rows.count()!==criticalCount) return fail("El filtro no conserva exactamente las críticas.");
    return ok("Filtro CRÍTICA conserva únicamente las alertas críticas; decisiones no ejecutadas.");
  });
  await step("P5", async () => {
    if (!await go("")) return no("Acceso a Resumen no disponible.");
    if (!await visible(page.getByTestId("review-report"))) return no("Informe no disponible.");
    const button=page.getByRole("button",{name:/exportar.*(pdf|informe)|descargar.*(pdf|informe)/i}).first();
    const link=page.getByRole("link",{name:/exportar.*(pdf|informe)|descargar.*(pdf|informe)/i}).first();
    const control=await visible(button,2000)?button:link;
    if (!await visible(control,2000)) return no("Exportación aún no disponible.");
    const download=page.waitForEvent("download",{timeout:30000}).catch(()=>null);
    await control.click();
    const file=await download;
    if (!file) return fail("No se obtuvo una descarga real.");
    const stream=await file.createReadStream();
    let prefix=Buffer.alloc(0), size=0;
    for await (const chunk of stream) {
      size+=chunk.length;
      if (prefix.length<8) prefix=Buffer.concat([prefix,chunk]).subarray(0,8);
    }
    await file.delete();
    if (size<100 || !(prefix.toString("ascii").startsWith("%PDF-") ||
      prefix.subarray(0,4).equals(Buffer.from([0x50,0x4b,0x03,0x04]))))
      return fail("La descarga no parece PDF o contenedor Office válido.");
    return ok("Informe descargado y formato básico verificado; archivo eliminado, revisión humana pendiente.");
  });
  if (blockedWrites) results.P5=fail("El navegador intentó mutar API; las solicitudes fueron bloqueadas.");
  return results;
}
async function selfFixture(context) {
  const origin="http://127.0.0.1:17391", project="synthetic";
  const http=require("node:http");
  const base="/projects/"+project;
  const quote="SYNTHETIC clause alpha";
  const items=Array.from({length:3},(_,i)=>'<li data-testid="report-finding-'+i+'">Gravedad crítica <span data-testid="report-ask-'+i+'">Qué pedir: synthetic</span><a href="'+base+'/evidence?page=2">Ver en el documento</a></li>').join("");
  const report='<main data-testid="review-report"><p data-testid="report-decisions">3 hallazgos requieren tu decisión</p><ol data-testid="report-top-list">'+items+'</ol><table data-testid="report-controls"><tbody>'+Array.from({length:20},(_,i)=>'<tr><td>EPC-'+(i+1)+'</td></tr>').join("")+'</tbody></table><div data-testid="report-group-EPC-01"><li data-testid="report-finding-0"><figure><blockquote>'+quote+'</blockquote></figure></li></div><a href="/export" download>Exportar informe PDF</a></main>';
  const review='<main data-testid="review-page"><section aria-label="Hallazgos de este análisis">'+Array.from({length:3},(_,i)=>'<span data-testid="finding-current-'+i+'">Sin decisión</span>').join("")+'</section></main>';
  const alerts='<main><label for="sev">Filtrar por gravedad</label><select id="sev" onchange="document.getElementById(&quot;low&quot;).remove()"><option value="all">Todas</option><option value="critical">Crítica</option></select><div data-testid="alert-row-a"><span data-testid="alert-severity-a">Crítica</span></div><div id="low" data-testid="alert-row-b"><span data-testid="alert-severity-b">Alta</span></div></main>';
  const server=http.createServer((req,res)=>{
    const u=new URL(req.url,origin);
    if(u.pathname==="/export"){res.writeHead(200,{"Content-Type":"application/pdf","Content-Disposition":"attachment; filename=synthetic.pdf"});res.end("%PDF-1.7\n"+"0".repeat(150));return;}
    res.setHeader("Content-Type","text/html; charset=utf-8");
    res.end(u.pathname.endsWith("/review")?review:u.pathname.endsWith("/alerts")?alerts:u.pathname.endsWith("/evidence")?'<div class="react-pdf__Page" data-page-number="2"><mark data-quote-highlight>'+quote+'</mark></div>':report);
  });
  await new Promise((resolve,reject)=>{server.once("error",reject);server.listen(17391,"127.0.0.1",resolve);});
  return {origin,project,close:()=>new Promise(resolve=>server.close(resolve))};
}
async function main() {
  process.umask(0o077);
  const self=process.argv.includes("--self-test");
  const storage=self?null:await state();
  const project=self?"synthetic":process.env.C2PRO_QA_PROJECT_ID;
  if (!self && (!storage || !project || !/^[a-f0-9-]{36}$/i.test(project))) {
    console.log(JSON.stringify({mode:"pilot",results:Object.fromEntries(TASKS.map(x=>[x,no("Falta sesión QA autorizada o proyecto de G2.")]))}));
    process.exitCode=2;return;
  }
  const parent=process.env.C2PRO_QA_OUTPUT_DIR || os.tmpdir();
  const dir=await fs.mkdtemp(path.join(parent,"c2pro-buyer-qa-"));
  await fs.chmod(dir,0o700);
  let browser,fixture;
  try {
    browser=await chromium.launch({headless:true});
    const context=await browser.newContext({viewport:{width:1440,height:1000},acceptDownloads:true,...(storage?{storageState:storage}:{})});
    if(self) fixture=await selfFixture(context);
    const page=await context.newPage();
    page.setDefaultTimeout(TIMEOUT);
    const results=await run(page,self?fixture.origin:target(),project,dir,self||process.env.C2PRO_QA_SYNTHETIC==="1");
    const report={mode:self?"self-test (synthetic DOM; not pilot acceptance)":"pilot",timestamp:new Date().toISOString(),results};
    await fs.writeFile(path.join(dir,"result.json"),JSON.stringify(report,null,2),{mode:0o600});
    const md=["| Prueba | Estado | Motivo |","|---|---|---|",...TASKS.map(k=>"| "+k+" | "+results[k].status+" | "+results[k].reason+" |")].join("\n");
    await fs.writeFile(path.join(dir,"report.md"),md+"\n",{mode:0o600});
    console.log(JSON.stringify(report));
    console.log("Private evidence directory: "+dir);
    if(TASKS.some(k=>results[k].status!=="OK")) process.exitCode=1;
  } finally {if(browser) await browser.close();if(fixture) await fixture.close();}
}
main().catch(()=>{console.error("QA runner unavailable; inspect environment without logging credentials or contract data.");process.exitCode=2;});

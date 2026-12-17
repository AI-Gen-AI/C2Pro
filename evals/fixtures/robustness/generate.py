"""Generate wholly fictional robustness inputs; no external source documents."""
from pathlib import Path
from datetime import datetime
import hashlib
import io
import yaml
import pymupdf as fitz
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from reportlab.lib.pdfencrypt import StandardEncryption
from docx import Document
import xlsxwriter
import openpyxl

ROOT = Path(__file__).resolve().parent
cases = []

def record(name, kind, expected, **facts):
    path = ROOT / name
    cases.append(dict(id=f"ROB-{len(cases)+1:02}", file=name, kind=kind,
                      sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                      expected=dict(outcome=expected, **facts)))

def pdf(name, n, lang="es", scan=(), rotate=False, protected=False):
    scan = set(scan)
    c = canvas.Canvas(str(ROOT/name), pagesize=(595,842), invariant=1,
                      encrypt=StandardEncryption("fixture-only", ownerPassword="fixture-owner") if protected else None)
    for i in range(1,n+1):
        lines = [f"SYNTHETIC TEST - ROBUSTNESS - PAGE {i:03}",
                 ("Contrato ficticio de suministro. Precio total: 1200 EUR." if lang=="es" else
                  "Fictional supply contract. Total price: 1200 EUR."),
                 ("Entrega: 30 dias desde la orden de inicio." if lang=="es" else
                  "Delivery: 30 days from notice to proceed."),
                 f"REF-{i:03}"]
        def draw(target):
            target.setFont("Helvetica", 14)
            for j,line in enumerate(lines):
                target.drawString(48,760-j*28,line)
        if i in scan:
            b=io.BytesIO()
            t=canvas.Canvas(b,pagesize=(595,842),invariant=1)
            draw(t);t.showPage();t.save()
            with fitz.open(stream=b.getvalue(),filetype="pdf") as d:
                pix=d[0].get_pixmap(matrix=fitz.Matrix(2.5,2.5),alpha=False)
                c.drawImage(ImageReader(io.BytesIO(pix.tobytes("png"))),0,0,595,842)
        else:
            draw(c)
        c.showPage()
    c.save()
    if rotate:
        with fitz.open(ROOT/name) as d:
            for page in d: page.set_rotation(90)
            data=d.tobytes()
        (ROOT/name).write_bytes(data)
    with fitz.open(ROOT/name) as d:
        assert len(d)==n
        if protected:
            assert d.needs_pass
        else:
            for i,page in enumerate(d,1):
                assert bool(page.get_text().strip()) == (i not in scan)
                assert page.rotation == (90 if rotate else 0)
    record(name,"contract_pdf","reject_explicitly" if protected else "extract",
           pages=n,language=lang,ocr_pages=sorted(scan),rotation=90 if rotate else 0,
           **({} if protected else dict(price=1200,currency="EUR",relative_delivery_days=30,
              page_markers=[f"REF-{i:03}" for i in range(1,n+1)])))

for lang in ("es","en"):
    for n in (20,100,194): pdf(f"native_{lang}_{n}.pdf",n,lang)
for n in (10,60): pdf(f"scan_{n}.pdf",n,scan=range(1,n+1))
pdf("mixed.pdf",10,scan=range(2,11,2))
pdf("rotated.pdf",10,rotate=True)
(ROOT/"corrupt.pdf").write_bytes(b"%PDF-1.7\nSynthetic intentionally truncated fixture\n")
try:
    fitz.open(ROOT/"corrupt.pdf")
except Exception:
    pass
else:
    raise AssertionError("Corrupt fixture unexpectedly opened")
record("corrupt.pdf","contract_pdf","reject_explicitly",reason="invalid_pdf")
pdf("protected.pdf",2,protected=True)
d=Document()
d.core_properties.author="Synthetic fixture"
d.add_heading("Contrato sintetico de suministro",0)
d.add_paragraph("Precio total: 1200 EUR. Entrega: 30 dias desde la orden de inicio.")
d.save(ROOT/"contract.docx")
assert "1200 EUR" in Document(ROOT/"contract.docx").paragraphs[1].text
record("contract.docx","contract_docx","extract",price=1200,currency="EUR",relative_delivery_days=30)

def workbook(name, sheets, expected, **facts):
    with xlsxwriter.Workbook(ROOT/name) as w:
        w.set_properties({"author":"Synthetic fixture","created":datetime(2020,1,1)})
        header=w.add_format({"bold":True,"bg_color":"#DCE6F1"})
        date=w.add_format({"num_format":"yyyy-mm-dd"})
        for title,rows,merged in sheets:
            s=w.add_worksheet(title);s.set_column(0,5,24)
            if merged: s.merge_range("A1:D1","Presupuesto sintetico",header)
            for r,row in enumerate(rows,int(merged)):
                for col,v in enumerate(row):
                    if isinstance(v,tuple): s.write_formula(r,col,v[0],date if "schedule" in name else None,v[1])
                    elif isinstance(v,datetime): s.write_datetime(r,col,v,date)
                    else: s.write(r,col,v,header if r==int(merged) else None)
    wb=openpyxl.load_workbook(ROOT/name,data_only=True)
    assert len(wb.sheetnames)==len(sheets)
    wb.close()
    record(name,"schedule_xlsx" if name.startswith("schedule") else "budget_xlsx",expected,**facts)

workbook("budget_formulas.xlsx",[("Budget",[["Concepto","Cantidad","Precio EUR","Importe EUR"],["Equipo",2,400,("=B2*C2",800)],["Montaje",4,100,("=B3*C3",400)],["TOTAL","","",("=SUM(D2:D3)",1200)]],False)],"extract",total=1200,currency="EUR",line_items=2)
workbook("budget_merged_multisheet.xlsx",[("Equipos",[["Concepto","Importe EUR"],["Equipo",800]],True),("Servicios",[["Concepto","Importe EUR"],["Montaje",400]],True)],"extract",total=1200,currency="EUR",line_items=2,sheet_count=2)
workbook("budget_minimal.xlsx",[("Budget",[["Concepto","Importe"],["Equipo",800],["Montaje",400]],False)],"extract_with_unknown_currency",total=1200,currency=None,line_items=2)
workbook("budget_mixed_currency.xlsx",[("Budget",[["Concepto","Importe","Moneda"],["Equipo",800,"EUR"],["Montaje",400,"USD"]],False)],"no_unconverted_total",totals_by_currency={"EUR":800,"USD":400})
workbook("schedule_formulas.xlsx",[("Schedule",[["Actividad","Inicio","Fin"],["Montaje",datetime(2027,1,1),("=B2+30",46418)]],False)],"extract",start="2027-01-01",end="2027-01-31")
workbook("schedule_text.xlsx",[("Schedule",[["Actividad","Inicio","Fin"],["Montaje","01/01/2027","31/01/2027"]],False)],"extract",start="2027-01-01",end="2027-01-31",locale="es-ES")
workbook("schedule_relative.xlsx",[("Schedule",[["Actividad","Inicio (dias)","Fin (dias)"],["Montaje",0,30]],False)],"relative_only",start_day=0,end_day=30,absolute_dates=None)
(ROOT/"budget.csv").write_text("Concepto,Importe,Moneda\nEquipo,800,EUR\nMontaje,400,EUR\n",encoding="utf-8")
record("budget.csv","budget_csv","extract_or_explicit_unsupported",total=1200,currency="EUR",line_items=2)
(ROOT/"budget.bc3").write_bytes(("~V|SYNTHETIC|FIEBDC-3/2016|Synthetic fixture|\r\n~C|ROOT##||Presupuesto sintetico|1200|010127|0|\r\n~C|EQ|ud|Equipo|800|010127|0|\r\n~C|MO|ud|Montaje|400|010127|0|\r\n~D|ROOT##|EQ\\1\\1\\MO\\1\\1\\|\r\n").encode("ascii"))
record("budget.bc3","budget_bc3","extract_or_explicit_unsupported",total=1200,currency=None,line_items=2)
assert len(cases)==22
(ROOT/"manifest.yaml").write_text(yaml.safe_dump({"schema":"robustness-fixtures/v1","synthetic":True,"cases":cases,"global_expectations":["terminal outcome; never stuck in PARSING","no invented evidence, dates or currency","no silent page omission","no double counting totals"]},sort_keys=False,allow_unicode=True),encoding="utf-8")
print("Generated and structurally checked",len(cases),"cases")

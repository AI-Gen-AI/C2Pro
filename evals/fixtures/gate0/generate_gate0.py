#!/usr/bin/env python3
"""Deterministic generator for the Gate 0 "contrato menor" known-answer fixture trio.

Everything produced here is 100% synthetic: the parties, project, figures and
contract wording are invented for testing and do not describe any real
company, person, project or contract.

Outputs (written next to this script):
    gate0_contract.pdf    EPC contract, 20 MWp solar PV plant (10 planted problems P1-P10)
    gate0_budget.xlsx     Bill of Quantities (planted B1, B2)
    gate0_schedule.xlsx   Baseline schedule (planted B3)
    gate0_schedule.csv    Identical schedule data as CSV
    gate0_oracle.yaml     Answer key; PDF pages/anchors computed from the generated PDF

Usage:
    python generate_gate0.py            # generate + self-verify
    python generate_gate0.py --check    # generate into a temp dir twice and compare SHA-256

Requires: reportlab, pypdf, openpyxl, pyyaml.
No randomness, no wall-clock timestamps: running it twice yields byte-identical files.
"""

# ruff: noqa: ISC004  (multi-line contract/oracle text is intentionally implicit-concatenated)
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import os
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pypdf import PdfReader
from reportlab import rl_config

rl_config.invariant = 1  # fixed CreationDate / document ID -> reproducible PDF bytes

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

HERE = Path(__file__).resolve().parent

CONTRACT_PDF = "gate0_contract.pdf"
BUDGET_XLSX = "gate0_budget.xlsx"
SCHEDULE_XLSX = "gate0_schedule.xlsx"
SCHEDULE_CSV = "gate0_schedule.csv"
ORACLE_YAML = "gate0_oracle.yaml"

CONTRACT_PRICE = 14_800_000
BOQ_TARGET_TOTAL = 15_350_000  # B1: deliberately != CONTRACT_PRICE
TIME_FOR_COMPLETION_DAYS = 300  # Clause 5.1
TABLE_TAKING_OVER_DAY = 365  # P7: Schedule of Milestones table
SCHEDULE_TAKING_OVER_DAY = 340  # B3: baseline schedule
COMMENCEMENT = dt.date(2027, 3, 1)
TEMPORAL_DEADLINES = False
FIXED_TIMESTAMP = dt.datetime(2027, 2, 15, 9, 0, 0)  # noqa: DTZ001 - naive by design; used for xlsx metadata / zip entries

EMPLOYER = "Northwind Renewables S.L."
CONTRACTOR = "Helios Build EPC Ltd."
PROJECT = "Saltmarsh Flats 20 MWp Solar PV Plant"

# ---------------------------------------------------------------------------
# Schedule (CPM forward pass; only B3 is planted - the logic itself is clean)
# ---------------------------------------------------------------------------
# (id, name, wbs, duration_days, predecessors[(pred_id, type, lag)])
ACTIVITIES = [
    ("A01", "Commencement Date (Notice to Proceed)", "7.2", 0, []),
    ("A02", "Detailed engineering and design approval", "1.1", 60, [("A01", "FS", 0)]),
    ("A03", "Permitting support and grid studies", "1.2", 75, [("A01", "FS", 0)]),
    ("A04", "Procurement and delivery of PV modules", "2.1", 130, [("A02", "SS", 20)]),
    ("A05", "Site preparation and grading", "4.1", 60, [("A02", "SS", 45)]),
    ("A06", "Pile driving and foundations", "4.2", 90, [("A05", "SS", 30)]),
    ("A07", "Tracker installation", "2.2", 100, [("A06", "SS", 30)]),
    ("A08", "PV module installation", "2.1", 100, [("A07", "SS", 20), ("A04", "SS", 60)]),
    ("A09", "Trenching and DC/MV cabling", "3.1", 110, [("A06", "SS", 40)]),
    ("A10", "Inverter stations installation", "2.3", 60, [("A06", "FS", 0)]),
    ("A11", "On-site substation and grid connection works", "5.1", 205, [("A03", "FS", 0)]),
    ("A12", "SCADA and monitoring installation", "6.1", 45, [("A10", "SS", 20)]),
    ("A13", "Mechanical Completion", "7.1", 0,
     [("A08", "FS", 0), ("A09", "FS", 0), ("A10", "FS", 0), ("A12", "FS", 0)]),
    ("A14", "Grid energisation", "5.2", 0, [("A11", "FS", 0), ("A13", "FS", 0)]),
    ("A15", "Cold and hot commissioning", "7.1", 30, [("A14", "FS", 0)]),
    ("A16", "Performance Ratio test", "7.1", 25, [("A15", "FS", 0)]),
    ("A17", "Taking-Over", "7.1", 0, [("A16", "FS", 5)]),
]


def compute_schedule() -> list[dict]:
    rows: dict[str, dict] = {}
    for aid, name, wbs, dur, preds in ACTIVITIES:
        start = 0
        for pid, rel, lag in preds:
            p = rows[pid]
            cand = (p["finish_day"] if rel == "FS" else p["start_day"]) + lag
            start = max(start, cand)
        finish = start + dur
        pred_txt = ";".join(
            f"{pid}{rel}" + (f"+{lag}d" if lag else "") for pid, rel, lag in preds
        )
        rows[aid] = {
            "id": aid,
            "name": name,
            "wbs_code": wbs,
            "duration_days": dur,
            "start_day": start,
            "finish_day": finish,
            "start_date": (COMMENCEMENT + dt.timedelta(days=start)).isoformat(),
            "finish_date": (COMMENCEMENT + dt.timedelta(days=finish)).isoformat(),
            "predecessors": pred_txt,
        }
    return list(rows.values())


SCHEDULE = compute_schedule()
SCHED_BY_ID = {r["id"]: r for r in SCHEDULE}

# Schedule of Milestones (contract). All days match the baseline schedule EXCEPT
# Taking-Over (table 365 vs Clause 5.1 300 -> P7; schedule 340 -> B3).
MILESTONES = [
    ("M1", "Commencement Date", SCHED_BY_ID["A01"]["finish_day"], 10),
    ("M2", "Approval of the detailed design", SCHED_BY_ID["A02"]["finish_day"], 10),
    ("M3", "Delivery to Site of all PV modules", SCHED_BY_ID["A04"]["finish_day"], 30),
    ("M4", "Mechanical Completion", SCHED_BY_ID["A13"]["finish_day"], 25),
    ("M5", "Grid energisation", SCHED_BY_ID["A14"]["finish_day"], 15),
    ("M6", "Taking-Over", TABLE_TAKING_OVER_DAY, 10),
]

# ---------------------------------------------------------------------------
# Bill of Quantities (B1 total, B2 out-of-scope O&M line)
# ---------------------------------------------------------------------------
# (wbs, description, qty, unit, unit_price EUR)
BOQ_ITEMS = [
    ("1.1", "Detailed engineering and design", 1, "LS", 420_000),
    ("1.2", "Permitting support, grid and geotechnical studies", 1, "LS", 95_000),
    ("2.1", "PV modules, bifacial 580 Wp (supply)", 34_500, "pcs", 116),
    ("2.2", "Single-axis trackers, 60 modules per tracker (supply and install)", 575, "pcs", 3_900),
    ("2.3", "Inverter stations 3.4 MVA incl. MV transformer", 5, "pcs", 165_000),
    ("3.1", "DC string cabling and connectors", 210, "km", 1_450),
    ("3.2", "MV collection cabling 30 kV", 14, "km", 18_500),
    ("3.3", "String combiner boxes", 120, "pcs", 1_150),
    ("4.1", "Site preparation, clearing and grading", 32, "ha", 6_500),
    ("4.2", "Pile driving and foundations", 13_800, "pcs", 52),
    ("4.3", "Internal roads and drainage", 4_200, "m", 95),
    ("4.4", "Perimeter fencing and gates", 5_600, "m", 48),
    ("4.5", "Trenching and backfilling", 18_500, "m", 22),
    ("5.1", "On-site substation 30/132 kV", 1, "LS", 1_650_000),
    ("5.2", "Grid connection works and utility bay", 1, "LS", 780_000),
    ("6.1", "SCADA, monitoring and security systems", 1, "LS", 245_000),
    ("6.2", "Meteorological stations", 3, "pcs", 18_000),
    ("7.1", "Testing and commissioning", 1, "LS", 210_000),
    ("7.2", "Project management and site services", 11, "month", 62_000),
    ("7.3", "Health, safety and environmental management", 1, "LS", 148_000),
    ("8.1", "Operation & Maintenance year 1", 1, "LS", 185_000),  # B2 (scope excludes O&M)
]
CONTINGENCY_WBS = "9.1"


def compute_boq() -> list[dict]:
    rows = []
    for wbs, desc, qty, unit, price in BOQ_ITEMS:
        rows.append({"wbs": wbs, "desc": desc, "qty": qty, "unit": unit,
                     "unit_price": price, "total": qty * price})
    subtotal = sum(r["total"] for r in rows)
    contingency = BOQ_TARGET_TOTAL - subtotal
    if contingency <= 0:
        raise SystemExit(f"BoQ subtotal {subtotal} already >= target")
    rows.append({"wbs": CONTINGENCY_WBS, "desc": "Contingency", "qty": 1, "unit": "LS",
                 "unit_price": contingency, "total": contingency})
    return rows


BOQ = compute_boq()

# ---------------------------------------------------------------------------
# Contract text
# ---------------------------------------------------------------------------


def words_day(n: int) -> str:
    return {300: "three hundred"}[n]


def contract_story() -> list:
    base = ParagraphStyle("base", fontName="Helvetica", fontSize=9.6, leading=13.2,
                          alignment=TA_JUSTIFY, spaceAfter=5)
    title = ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=16,
                           leading=21, alignment=TA_CENTER, spaceAfter=10)
    subtitle = ParagraphStyle("subtitle", parent=base, fontSize=11, leading=15,
                              alignment=TA_CENTER, spaceAfter=6)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=11,
                        leading=15, spaceBefore=8, spaceAfter=5, alignment=0,
                        keepWithNext=1)
    sub = ParagraphStyle("sub", parent=base, leftIndent=14, firstLineIndent=-14)
    item = ParagraphStyle("item", parent=base, leftIndent=30, firstLineIndent=-14,
                          spaceAfter=3)
    cell = ParagraphStyle("cell", parent=base, fontSize=9, leading=11.5, alignment=0,
                          spaceAfter=0)
    cellb = ParagraphStyle("cellb", parent=cell, fontName="Helvetica-Bold")

    s: list = []

    def H(t):
        s.append(Paragraph(t, h1))

    def P(t, st=base):
        s.append(Paragraph(t, st))

    def C(num, t):
        s.append(Paragraph(f"<b>{num}</b>&nbsp;&nbsp;{t}", sub))

    def I(lbl, t):
        s.append(Paragraph(f"({lbl})&nbsp;&nbsp;{t}", item))

    # ----- Cover page -----
    s.append(Spacer(1, 30 * mm))
    P("ENGINEERING, PROCUREMENT AND CONSTRUCTION CONTRACT", title)
    P(f"for the {PROJECT}", subtitle)
    P("Contract No. NWR-HBE-2027-001", subtitle)
    s.append(Spacer(1, 14 * mm))
    P("between", subtitle)
    P(f"<b>{EMPLOYER.upper()}</b><br/>(as Employer)", subtitle)
    P("and", subtitle)
    P(f"<b>{CONTRACTOR.upper()}</b><br/>(as Contractor)", subtitle)
    s.append(Spacer(1, 14 * mm))
    P("Dated 15 February 2027", subtitle)
    s.append(Spacer(1, 30 * mm))
    P("<i>SYNTHETIC TEST DOCUMENT. All parties, persons, places, figures and wording in this "
      "document are fictitious and were generated for software testing (C2Pro Gate 0 "
      "known-answer fixture). Any resemblance to real entities or agreements is coincidental.</i>",
      ParagraphStyle("disc", parent=base, fontSize=8.5, leading=11, alignment=TA_CENTER))
    s.append(PageBreak())

    # ----- Parties and recitals -----
    H("PARTIES")
    P(f"This Contract is made on 15 February 2027 between <b>{EMPLOYER}</b>, a company "
      "incorporated under the laws of the Kingdom of Spain with registered office at Calle "
      "Imaginaria 12, 30000 Ciudad Ficticia, Spain (the \"Employer\"), and "
      f"<b>{CONTRACTOR}</b>, a company incorporated under the laws of England and Wales with "
      "registered office at 1 Example Quay, Testbury TB1 0AA, United Kingdom (the "
      "\"Contractor\").")
    H("RECITALS")
    P("(A)&nbsp;&nbsp;The Employer intends to develop, own and operate a ground-mounted solar "
      "photovoltaic power plant with a nominal installed capacity of 20 MWp located at the "
      "Saltmarsh Flats site, together with its on-site substation and connection to the "
      "132 kV transmission network.", sub)
    P("(B)&nbsp;&nbsp;Following a competitive tender, the Employer wishes to engage the "
      "Contractor to design, engineer, procure, construct, test and commission the Plant on a "
      "turnkey, lump sum basis, and the Contractor has agreed to do so on the terms of this "
      "Contract.", sub)
    P("NOW, THEREFORE, the Parties agree as follows:")

    # ----- 1 Definitions -----
    H("1. DEFINITIONS AND INTERPRETATION")
    C("1.1", "In this Contract the following words and expressions shall have the meanings "
      "stated below, except where the context requires otherwise:")
    defs = [
        ("Applicable Laws", "all laws, regulations, codes, permits and binding requirements of "
         "any competent authority in force in Spain from time to time and applicable to the "
         "Works."),
        ("Commencement Date", "the date on which the Employer issues written notice to the "
         "Contractor to commence the Works, which the Parties have agreed shall be "
         f"{COMMENCEMENT.day} {COMMENCEMENT.strftime('%B %Y')}."),
        ("Contract", "this agreement, including its Schedule of Milestones and the Employer's "
         "Requirements, as amended from time to time in accordance with its terms."),
        ("Contract Price", "the lump sum price stated in Clause 3.1, as adjusted in accordance "
         "with this Contract."),
        ("Defects Notification Period", "the period of twenty-four (24) months commencing on the "
         "date stated in the Taking-Over Certificate."),
        ("Delay Liquidated Damages", "the liquidated damages payable by the Contractor under "
         "Clause 6."),
        ("Employer's Representative", "the person appointed by the Employer and notified to the "
         "Contractor in writing to act on behalf of the Employer under this Contract."),
        ("Employer's Requirements", "the technical specification of the Plant issued by the "
         "Employer with the tender documents, revision 3, dated 10 January 2027."),
        ("Good Industry Practice", "the exercise of the skill, diligence, prudence and foresight "
         "which would reasonably be expected from a skilled and experienced contractor engaged "
         "in the same type of undertaking under the same or similar circumstances."),
        ("Grid Operator", "the entity responsible for the operation of the transmission network "
         "to which the Plant is to be connected."),
        ("Mechanical Completion", "the stage at which all components of the Plant have been "
         "installed in accordance with the Employer's Requirements and are ready for "
         "commissioning."),
        ("Milestone", "each event identified as such in the Schedule of Milestones."),
        ("Party", "the Employer or the Contractor, and \"Parties\" means both of them."),
        ("Performance Liquidated Damages", "the liquidated damages payable by the Contractor "
         "under Clause 7.3."),
        ("Performance Ratio", "the ratio, expressed as a percentage, between the energy "
         "actually delivered by the Plant at the delivery point and the theoretical energy "
         "output of the Plant."),
        ("Plant", "the 20 MWp solar photovoltaic power plant, its on-site substation and all "
         "associated equipment, systems and facilities to be provided under this Contract."),
        ("Schedule of Milestones", "the schedule attached to this Contract which sets out the "
         "Milestones, their target days and the corresponding payment percentages."),
        ("Site", "the land at Saltmarsh Flats made available by the Employer for the execution "
         "of the Works, as delineated in the Employer's Requirements."),
        ("Taking-Over", "the taking over of the Works by the Employer, evidenced by the issue "
         "of the Taking-Over Certificate."),
        ("Taking-Over Certificate", "the certificate issued by the Employer under Clause 5.5."),
        ("Time for Completion", "the time for completing the Works stated in Clause 5.1, as "
         "extended in accordance with this Contract."),
        ("Variation", "any change to the Works which is instructed or approved as a variation "
         "under Clause 10."),
        ("Works", "all design, engineering, procurement, manufacture, transport, construction, "
         "installation, testing and commissioning and all other work and services to be "
         "performed by the Contractor under this Contract."),
    ]
    for term, meaning in defs:
        P(f"\"<b>{term}</b>\" means {meaning}", item)
    C("1.2", "Headings are for convenience only and shall not affect interpretation. Words "
      "in the singular include the plural and vice versa. References to Clauses are to clauses "
      "of this Contract. Where an amount is expressed both in words and in figures, the words "
      "shall prevail.")
    C("1.3", "The documents forming the Contract are to be taken as mutually explanatory. In "
      "the event of ambiguity or discrepancy, the following order of precedence shall apply: "
      "(a) this agreement; (b) the Schedule of Milestones; (c) the Employer's Requirements; "
      "(d) the Contractor's technical proposal.")

    # ----- 2 Scope -----
    H("2. SCOPE OF WORKS")
    C("2.1", "The Contractor shall design, engineer, procure, manufacture, deliver, construct, "
      "install, test and commission the Plant on a turnkey basis in accordance with this "
      "Contract, the Employer's Requirements, Applicable Laws and Good Industry Practice, so "
      "that the Plant is complete, safe and fit for the purpose of generating and exporting "
      "electricity to the transmission network.")
    C("2.2", "Without limiting Clause 2.1, the Works include:")
    for lbl, t in [
        ("a", "detailed engineering and design, including all calculations, drawings and "
              "documentation required for permitting and construction;"),
        ("b", "supply of approximately 34,500 bifacial PV modules, single-axis trackers, "
              "inverter stations, combiner boxes, cabling and all balance-of-plant equipment;"),
        ("c", "civil works, including site preparation, grading, piling, internal roads, "
              "drainage, trenching and perimeter fencing;"),
        ("d", "the on-site 30/132 kV substation and the grid connection works up to the "
              "connection point designated by the Grid Operator;"),
        ("e", "the SCADA, monitoring, meteorological and security systems; and"),
        ("f", "testing, commissioning, training of the Employer's personnel and delivery of "
              "as-built documentation."),
    ]:
        I(lbl, t)
    C("2.3", "The following are excluded from the Works: (a) acquisition of the land rights for "
      "the Site; (b) the reinforcement of the transmission network beyond the connection "
      "point; and (c) the operation and maintenance of the Plant after Taking-Over, which "
      "the Employer will procure under a separate agreement.")
    C("2.4", "The Contractor acknowledges that it has inspected the Site and its surroundings "
      "and has satisfied itself as to the ground conditions, access and all other matters "
      "affecting the execution of the Works. No adjustment to the Contract Price shall be "
      "made by reason of any misunderstanding of such matters.")
    C("2.5", "The Contractor shall obtain and deliver to the Employer the Grid Compliance "
      "Certificate no later than fourteen (14) days before the date on which the Contractor "
      "applies for the Taking-Over Certificate.")

    # ----- 3 Contract Price -----
    H("3. CONTRACT PRICE")
    C("3.1", "In consideration of the performance of the Works, the Employer shall pay to the "
      f"Contractor the lump sum of EUR {CONTRACT_PRICE:,} (fourteen million eight hundred "
      "thousand euros), exclusive of value added tax (the \"Contract Price\").")
    C("3.2", "The Contract Price is fixed and firm and shall not be subject to adjustment for "
      "changes in the cost of labour, materials, equipment, exchange rates or any other "
      "matter, save only as expressly provided in Clause 10.")
    C("3.3", "The Contract Price includes all taxes, duties, fees and charges payable by the "
      "Contractor in connection with the Works, other than value added tax, which shall be "
      "invoiced in addition at the applicable rate.")

    # ----- 4 Payment -----
    H("4. PAYMENT")
    C("4.1", "The Contract Price shall be paid in instalments upon achievement of each "
      "Milestone, in the percentages stated in the Schedule of Milestones. The instalment "
      "for Milestone M1 shall be paid only against delivery of an on-demand advance payment "
      "guarantee for the same amount issued by a bank acceptable to the Employer.")
    C("4.2", "Upon achievement of a Milestone, the Contractor shall submit to the Employer's "
      "Representative an invoice together with supporting evidence. The Employer shall pay "
      "each undisputed invoice within thirty (30) days of its receipt.")
    C("4.3", "The Employer shall be entitled to retain from each payment an amount equal to "
      "ten percent (5%) of the amount invoiced (the \"Retention Money\"). One half of the "
      "Retention Money shall be released upon issue of the Taking-Over Certificate and the "
      "balance upon expiry of the Defects Notification Period.")
    C("4.4", "Within ten (10) days of the Commencement Date, the Contractor shall deliver to "
      "the Employer an on-demand performance security in the amount of ten percent (10%) of "
      "the Contract Price, valid until the expiry of the Defects Notification Period.")
    C("4.5", "Notwithstanding any other provision of this Contract, the Employer shall pay "
      "each invoice submitted under this Clause 4 within sixty (60) days of its receipt.")
    C("4.6", "If the Employer disputes any part of an invoice, it shall notify the Contractor "
      "of the disputed amount and the reasons within ten (10) days of receipt and shall pay "
      "the undisputed portion. Late payments shall bear interest at the statutory rate "
      "applicable to commercial transactions.")

    # ----- 5 Time -----
    H("5. TIME FOR COMPLETION AND MILESTONES")
    C("5.1", "The Contractor shall complete the whole of the Works, including the passing of "
      "all tests, so as to be entitled to the Taking-Over Certificate within "
      f"{words_day(TIME_FOR_COMPLETION_DAYS)} ({TIME_FOR_COMPLETION_DAYS}) days from the "
      "Commencement Date.")
    C("5.2", "The Contractor shall achieve each Milestone by the day stated for it in the "
      "Schedule of Milestones, counted from the Commencement Date.")
    C("5.3", "Within twenty-one (21) days of the Commencement Date, the Contractor shall "
      "submit a detailed baseline programme for the Works, consistent with the Schedule of "
      "Milestones, and shall update it monthly. Acceptance of the programme by the Employer "
      "shall not relieve the Contractor of any of its obligations.")
    C("5.4", "The Contractor shall be entitled to an extension of the Time for Completion if "
      "and to the extent that completion is or will be delayed by a Variation, a Force "
      "Majeure event or any act or omission of the Employer, provided that the Contractor "
      "gives notice within twenty-eight (28) days after becoming aware of the event.")
    C("5.5", "When the Works have been completed, all tests have been passed and the "
      "as-built documentation has been delivered, the Contractor may apply for, and the "
      "Employer shall within fourteen (14) days issue, the Taking-Over Certificate stating "
      "the date on which the Works were completed.")

    # ----- 6 Delay LDs -----
    H("6. DELAY LIQUIDATED DAMAGES")
    C("6.1", "If the Contractor fails to complete the Works within the Time for Completion, "
      "the Contractor shall pay to the Employer Delay Liquidated Damages at the rate of "
      "EUR 12,000 per day for each day between the expiry of the Time for Completion and "
      "the date stated in the Taking-Over Certificate.")
    C("6.2", "The Parties agree that the Delay Liquidated Damages are a genuine pre-estimate "
      "of the loss the Employer will suffer from late completion and are not a penalty. The "
      "Employer may deduct Delay Liquidated Damages from any amount due to the Contractor.")
    C("6.3", "Payment of Delay Liquidated Damages shall not relieve the Contractor of its "
      "obligation to complete the Works.")

    # ----- 7 Performance -----
    H("7. PERFORMANCE GUARANTEES AND PERFORMANCE LIQUIDATED DAMAGES")
    C("7.1", "The Contractor guarantees that the Plant shall achieve a Performance Ratio of "
      "not less than eighty-two percent (82%) at Taking-Over.")
    C("7.2", "The Contractor further guarantees that the Plant shall have an installed DC "
      "capacity of not less than 20.0 MWp, verified against the flash-test reports of the "
      "PV modules delivered to the Site.")
    C("7.3", "If the Performance Ratio achieved at Taking-Over is below the guaranteed value, "
      "the Contractor shall pay Performance Liquidated Damages of EUR 60,000 for each 0.1 "
      "percentage point of shortfall. The aggregate Performance Liquidated Damages shall not "
      "exceed ten percent (10%) of the Contract Price.")
    C("7.4", "If the Performance Ratio achieved is below seventy-eight percent (78%), the "
      "Employer may refuse to issue the Taking-Over Certificate until the Contractor has "
      "remedied the shortfall at its own cost.")

    # ----- 8 Defects -----
    H("8. DEFECTS LIABILITY")
    C("8.1", "The Contractor warrants that the Works shall be free from defects in design, "
      "materials and workmanship and shall comply with the Employer's Requirements.")
    C("8.2", "If any defect appears during the Defects Notification Period, the Employer shall "
      "notify the Contractor, which shall remedy the defect at its own cost within fourteen "
      "(14) days of notification or such longer period as the Employer may reasonably agree.")
    C("8.3", "If the Contractor fails to remedy a defect within the period stated in Clause "
      "8.2, the Employer may carry out the remedial work itself or by others at the "
      "Contractor's risk and cost and may recover such cost from the performance security.")
    C("8.4", "The Defects Notification Period for any part of the Plant which is repaired or "
      "replaced shall be extended by twelve (12) months from the date of that repair or "
      "replacement, but not beyond thirty-six (36) months from the date stated in the "
      "Taking-Over Certificate.")
    C("8.5", "The Contractor shall assign to the Employer, with effect from Taking-Over, the "
      "benefit of all manufacturers' warranties for the PV modules, trackers and inverter "
      "stations.")

    # ----- 9 Insurance -----
    H("9. INSURANCE")
    C("9.1", "From the Commencement Date until the issue of the Taking-Over Certificate, the "
      "Contractor shall effect and maintain with reputable insurers the following insurances:")
    I("a", "third-party liability insurance with a limit of not less than EUR 10,000,000 per "
           "occurrence, covering death, injury and damage to property of third parties "
           "arising out of the execution of the Works; and")
    I("b", "employer's liability insurance covering the Contractor's personnel, in the "
           "amounts required by Applicable Laws.")
    C("9.2", "The insurances under Clause 9.1 shall name the Employer as additional insured, "
      "shall contain a waiver of subrogation in favour of the Employer and shall not be "
      "cancelled without thirty (30) days' prior written notice to the Employer.")
    C("9.3", "The Contractor shall deliver certificates of insurance to the Employer before "
      "commencing work on the Site and upon each renewal. Any deductible shall be borne by "
      "the Contractor.")

    # ----- 10 Variations -----
    H("10. VARIATIONS")
    C("10.1", "The Employer may at any time before the issue of the Taking-Over Certificate "
      "instruct a Variation. The Contractor shall not make any change to the Works unless "
      "and until a Variation is instructed or approved by the Employer in writing.")
    C("10.2", "Within fourteen (14) days of receiving an instruction, the Contractor shall "
      "submit a proposal describing the work to be performed, its effect on the programme "
      "and the Time for Completion, and its proposed valuation.")
    C("10.3", "Variations shall be valued using the rates in the Contractor's priced proposal "
      "where applicable and, where not applicable, on the basis of reasonable cost plus a "
      "margin of eight percent (8%).")
    C("10.4", "If the Parties fail to agree the valuation of a Variation within thirty (30) "
      "days, either Party may refer the matter to expert determination in accordance with "
      "Clause 18.4, and the Contractor shall proceed with the Variation pending such "
      "determination.")

    # ----- 11 Suspension and Termination -----
    H("11. SUSPENSION AND TERMINATION")
    C("11.1", "The Employer may at any time instruct the Contractor to suspend progress of "
      "all or part of the Works. If a suspension not caused by the Contractor exceeds "
      "ninety (90) days, the Contractor shall be entitled to an extension of time and "
      "payment of its reasonable costs of suspension.")
    C("11.2", "The Employer may terminate the Contract by notice to the Contractor if the "
      "Contractor (a) abandons the Works; (b) fails without reasonable excuse to proceed "
      "with the Works and does not remedy such failure within twenty-eight (28) days of "
      "notice; (c) becomes insolvent; or (d) the maximum amount of Performance Liquidated "
      "Damages has been reached.")
    C("11.3", "The Contractor may terminate the Contract by notice to the Employer if the "
      "Employer fails to pay any undisputed amount within forty-five (45) days after it "
      "became due, or if a suspension under Clause 11.1 continues for more than one hundred "
      "and eighty (180) days.")
    C("11.4", "The Employer may terminate the Contract at any time for its convenience by "
      "giving thirty (30) days' notice to the Contractor. Upon such termination the Employer "
      "shall pay to the Contractor only the value of the Works executed up to the date of "
      "termination, and the Contractor shall have no further claim against the Employer.")
    C("11.5", "Upon any termination, the Contractor shall cease work, protect the Works, "
      "hand over to the Employer all documents prepared for the Works and leave the Site "
      "in a safe condition.")

    # ----- 12 Force Majeure -----
    H("12. FORCE MAJEURE")
    C("12.1", "\"Force Majeure\" means an exceptional event beyond the reasonable control of "
      "the affected Party which could not reasonably have been foreseen or avoided, limited "
      "to: (a) war, hostilities, invasion or act of foreign enemies; (b) rebellion, "
      "terrorism, revolution or civil war; (c) riot, commotion or disorder by persons other "
      "than the Contractor's personnel; (d) earthquake, hurricane, flood, lightning or "
      "volcanic activity; (e) ionising radiation or contamination by radioactivity; and "
      "(f) strikes of the Contractor's own personnel.")
    C("12.2", "A Party affected by Force Majeure shall give notice to the other Party within "
      "fourteen (14) days after becoming aware of the event and shall use all reasonable "
      "endeavours to minimise any delay in the performance of the Contract.")
    C("12.3", "The affected Party shall be excused from performance of its obligations for "
      "as long as Force Majeure prevents it from performing them. Neither Party shall be "
      "excused from the obligation to make payments due under this Contract.")
    C("12.4", "If the execution of substantially all the Works is prevented for a continuous "
      "period of one hundred and twenty (120) days by reason of Force Majeure, either Party "
      "may terminate the Contract by giving thirty (30) days' notice to the other Party.")

    # ----- 13 Limitation of liability -----
    H("13. LIMITATION OF LIABILITY")
    C("13.1", "The total aggregate liability of the Contractor to the Employer under or in "
      "connection with this Contract shall not exceed one hundred percent (100%) of the "
      "Contract Price.")
    C("13.2", "Neither Party shall be liable to the other for any loss of use, loss of "
      "profit, loss of contract or any indirect or consequential loss, save as expressly "
      "provided in this Contract.")
    C("13.3", "The limitations in this Clause 13 shall not apply in cases of fraud, wilful "
      "misconduct or gross negligence, or to the Contractor's obligations to indemnify the "
      "Employer against third-party claims for death or personal injury.")

    # ----- 14 Law and disputes -----
    H("14. GOVERNING LAW AND DISPUTES")
    C("14.1", "This Contract shall be governed by and construed in accordance with the laws "
      "of the Kingdom of Spain.")
    C("14.2", "The Parties shall attempt in good faith to resolve any dispute arising out of "
      "or in connection with this Contract by negotiation between senior representatives "
      "within thirty (30) days of a notice of dispute.")
    C("14.3", "Any dispute not so resolved shall be finally settled by arbitration under the "
      "Rules of Arbitration of the International Chamber of Commerce by three arbitrators. "
      "The seat of arbitration shall be Madrid and the language of the arbitration shall "
      "be English.")
    C("14.4", "Pending resolution of any dispute, the Contractor shall continue to perform "
      "the Works with due diligence.")

    s.append(Spacer(1, 6 * mm))
    P("IN WITNESS WHEREOF the Parties have executed this Contract on the date first written "
      "above.")
    sig = Table(
        [[Paragraph(f"For and on behalf of<br/><b>{EMPLOYER}</b><br/><br/><br/>"
                    "______________________<br/>Authorised signatory", cell),
          Paragraph(f"For and on behalf of<br/><b>{CONTRACTOR}</b><br/><br/><br/>"
                    "______________________<br/>Authorised signatory", cell)]],
        colWidths=[80 * mm, 80 * mm])
    sig.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    s.append(KeepTogether([sig]))

    # ----- Schedule of Milestones -----
    s.append(PageBreak())
    H("SCHEDULE OF MILESTONES")
    P("Days are counted from the Commencement Date. Payment percentages are percentages of "
      "the Contract Price and are subject to the Retention Money under Clause 4.3.")
    if TEMPORAL_DEADLINES:
        for index, (_, description, day, _) in enumerate(MILESTONES, 1):
            due = COMMENCEMENT + dt.timedelta(days=day)
            C(f"20.{index}", f"Deadline for {description} is {due.isoformat()}.")
        C("20.7", "The Contractor shall deliver the acceptance record within 30 days from the Taking-Over Certificate.")
    data = [[Paragraph(h, cellb) for h in
             ("Milestone", "Description", "Target day", "Payment (% of Contract Price)")]]
    for mid, desc, day, pct in MILESTONES:
        data.append([Paragraph(mid, cell), Paragraph(desc, cell),
                     Paragraph(f"Day {day}", cell), Paragraph(f"{pct}%", cell)])
    data.append([Paragraph("", cell), Paragraph("<b>Total</b>", cell), Paragraph("", cell),
                 Paragraph(f"<b>{sum(m[3] for m in MILESTONES)}%</b>", cell)])
    tbl = Table(data, colWidths=[24 * mm, 76 * mm, 26 * mm, 34 * mm], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6E6E6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    s.append(tbl)
    return s


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(20 * mm, 10 * mm, "Contract No. NWR-HBE-2027-001 - synthetic test document")
    canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build_pdf(path: Path) -> None:
    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=20 * mm,
        bottomMargin=20 * mm, title=f"EPC Contract - {PROJECT} (synthetic)",
        author="C2Pro Gate 0 fixture generator", subject="Synthetic known-answer test contract",
        creator="generate_gate0.py", invariant=1,
    )
    doc.build(contract_story(), onFirstPage=_footer, onLaterPages=_footer)


# ---------------------------------------------------------------------------
# XLSX / CSV
# ---------------------------------------------------------------------------


def normalise_xlsx(path: Path) -> None:
    """Rewrite the xlsx zip with fixed timestamps so the bytes are reproducible."""
    stamp = FIXED_TIMESTAMP.strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(path) as zin:
        entries = [(i.filename, zin.read(i.filename)) for i in zin.infolist()]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries:
            if name == "docProps/core.xml":
                txt = data.decode("utf-8")
                txt = re.sub(r"(<dcterms:created[^>]*>)[^<]*(</dcterms:created>)",
                             rf"\g<1>{stamp}\g<2>", txt)
                txt = re.sub(r"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                             rf"\g<1>{stamp}\g<2>", txt)
                data = txt.encode("utf-8")
            info = zipfile.ZipInfo(name, date_time=FIXED_TIMESTAMP.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zout.writestr(info, data)
    path.write_bytes(buf.getvalue())


def _new_wb() -> Workbook:
    wb = Workbook()
    wb.properties.creator = "C2Pro Gate 0 fixture generator"
    wb.properties.lastModifiedBy = "C2Pro Gate 0 fixture generator"
    wb.properties.created = FIXED_TIMESTAMP
    wb.properties.modified = FIXED_TIMESTAMP
    return wb


HDR_FONT = Font(bold=True)
HDR_FILL = PatternFill("solid", fgColor="DDDDDD")


def build_budget(path: Path) -> int:
    wb = _new_wb()
    ws = wb.active
    ws.title = "BoQ"
    ws["A1"] = f"Bill of Quantities - {PROJECT} (SYNTHETIC TEST DATA)"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"] = f"Contractor: {CONTRACTOR} | Employer: {EMPLOYER} | Currency: EUR, excl. VAT"
    headers = ["WBS code", "Description", "Qty", "Unit", "Unit price (EUR)", "Total (EUR)"]
    ws.append([])
    ws.append(headers)
    hdr_row = ws.max_row
    for c in ws[hdr_row]:
        c.font = HDR_FONT
        c.fill = HDR_FILL
    first = hdr_row + 1
    for r in BOQ:
        ws.append([r["wbs"], r["desc"], r["qty"], r["unit"], r["unit_price"], r["total"]])
    last = ws.max_row
    ws.append([])
    # Static value (not a formula) so parsers without a calc engine read it directly.
    ws.append(["", "GRAND TOTAL", None, None, None, sum(r["total"] for r in BOQ)])
    total_row = ws.max_row
    ws.cell(total_row, 2).font = HDR_FONT
    ws.cell(total_row, 6).font = HDR_FONT
    for row in ws.iter_rows(min_row=first, max_row=total_row):
        row[2].number_format = "#,##0"
        row[4].number_format = "#,##0.00"
        row[5].number_format = "#,##0.00"
    for col, w in zip("ABCDEF", (10, 62, 10, 8, 18, 18)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = ws.cell(first, 1)
    assert last - first + 1 == len(BOQ)
    wb.save(path)
    normalise_xlsx(path)
    return total_row


SCHED_HEADERS = ["id", "name", "wbs_code", "duration_days", "start_day", "finish_day",
                 "start_date", "finish_date", "predecessors"]


def build_schedule(xlsx: Path, csv_path: Path) -> None:
    wb = _new_wb()
    ws = wb.active
    ws.title = "Schedule"
    ws.append(SCHED_HEADERS)
    for c in ws[1]:
        c.font = HDR_FONT
        c.fill = HDR_FILL
    for r in SCHEDULE:
        ws.append([r[h] for h in SCHED_HEADERS])
    for col, w in zip("ABCDEFGHI", (6, 46, 9, 13, 10, 10, 12, 12, 26)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.cell(1, 1).alignment = Alignment(horizontal="left")
    wb.save(xlsx)
    normalise_xlsx(xlsx)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(SCHED_HEADERS)
        for r in SCHEDULE:
            w.writerow([r[h] for h in SCHED_HEADERS])


# ---------------------------------------------------------------------------
# Oracle
# ---------------------------------------------------------------------------

# (id, title, category, severity, reason, clause, anchor, related[(clause, anchor)], evidence)
PROBLEMS = [
    ("P1", "Retention percentage: words and figures contradict", "BUDGET", "MEDIUM",
     "Retention is either 10% or 5% (~EUR 740k difference on the Contract Price); "
     "words-prevail rule resolves it but invites dispute.",
     "4.3", "ten percent (5%)", [], None),
    ("P2", "Broken cross-reference to non-existent Clause 18.4", "LEGAL", "LOW",
     "Expert determination route for Variation valuation points to a clause that does not "
     "exist; disputes fall back to Clause 14 arbitration.",
     "10.4", "Clause 18.4", [], None),
    ("P3", "Undefined capitalised term 'Grid Compliance Certificate' in an obligation",
     "TECHNICAL", "MEDIUM",
     "Deliverable gating the Taking-Over application has no definition, issuer or content.",
     "2.5", "Grid Compliance Certificate", [], None),
    ("P4", "No Contractor's All Risks / Construction All Risks insurance", "LEGAL", "HIGH",
     "Physical loss or damage to the Works during construction (~EUR 14.8M) is uninsured.",
     "9.1", "maintain with reputable insurers the following insurances", [], None),
    ("P5", "Delay LDs uncapped; unclear whether they count toward the 100% liability cap",
     "LEGAL", "HIGH",
     "Daily LDs of EUR 12,000 with no sub-cap; Clause 13.1 silent on LDs, so exposure is "
     "unbounded or up to 100% of price.",
     "6.1", "EUR 12,000 per day",
     [("13.1", "one hundred percent (100%)")], None),
    ("P6", "Payment term conflict: 30 days (4.2) vs 60 days (4.5)", "BUDGET", "MEDIUM",
     "Cash-flow terms contradictory; 4.5 'notwithstanding' wording arguably overrides 4.2.",
     "4.2", "each undisputed invoice within thirty",
     [("4.5", "within sixty (60) days of its receipt")], None),
    ("P7", "Time for Completion conflict: 300 days (5.1) vs Taking-Over Day 365 (Schedule)",
     "TIME", "HIGH",
     "65-day ambiguity in the date that triggers Delay LDs (EUR 780k at the daily rate).",
     "5.1", "three hundred (300) days",
     [("Schedule of Milestones (M6)", f"Day {TABLE_TAKING_OVER_DAY}")], None),
    ("P8", "82% Performance Ratio guarantee without test procedure or reference conditions",
     "QUALITY", "HIGH",
     "Performance LDs (up to 10% of price) and Taking-Over refusal hinge on an unmeasurable "
     "guarantee: no test method, duration, irradiance or temperature correction.",
     "7.1", "percent (82%) at Taking-Over", [], None),
    ("P9", "Termination for convenience without demobilisation or committed-order compensation",
     "LEGAL", "HIGH",
     "Contractor bears cancellation costs of committed procurement (modules ~EUR 4M) and "
     "demobilisation with no recovery.",
     "11.4", "for its convenience", [], None),
    ("P10", "Force majeure omits epidemics and governmental action; includes Contractor's own strikes",
     "LEGAL", "MEDIUM",
     "Closed FM list shifts epidemic and change-in-government-action risk; own-labour "
     "strikes are normally excluded from FM.",
     "12.1", "strikes of the Contractor's own", [], None),
    ("B1", "BoQ grand total EUR 15,350,000 differs from Contract Price EUR 14,800,000",
     "BUDGET", "HIGH",
     "EUR 550,000 (3.7%) gap between priced BoQ and lump sum; budget baseline cannot "
     "reconcile to the contract.",
     "3.1", f"EUR {CONTRACT_PRICE:,}", [], "budget_total"),
    ("B2", "BoQ includes 'Operation & Maintenance year 1', excluded from Scope of Works",
     "SCOPE", "MEDIUM",
     "EUR 185,000 priced for work the Contract excludes (Clause 2.3(c)); scope creep or "
     "pricing error.",
     "2.3", "maintenance of the Plant after Taking-Over", [], "budget_om"),
    ("B3", "Schedule Taking-Over at day 340 exceeds 300-day Time for Completion",
     "TIME", "HIGH",
     "Baseline programme plans 40 days of delay (EUR 480k Delay LDs at EUR 12,000/day); "
     "contract milestone table says Day 365 (see P7).",
     "5.1", "three hundred (300) days",
     [("Schedule of Milestones (M6)", f"Day {TABLE_TAKING_OVER_DAY}")], "schedule_to"),
]


def pdf_pages_text(pdf: Path) -> list[str]:
    return [p.extract_text() or "" for p in PdfReader(str(pdf)).pages]


def locate(pages: list[str], quote: str) -> int:
    hits = [i + 1 for i, t in enumerate(pages) if quote in t]
    total = sum(t.count(quote) for t in pages)
    if len(hits) != 1 or total != 1:
        raise SystemExit(f"anchor {quote!r} must occur exactly once in the PDF; "
                         f"pages={hits} occurrences={total}")
    return hits[0]


def build_oracle(out: Path, pdf: Path, boq_total_row: int) -> list[dict]:
    pages = pdf_pages_text(pdf)
    om_row = next(i for i, r in enumerate(BOQ) if r["wbs"] == "8.1") + 5  # header on row 4
    to = SCHED_BY_ID["A17"]
    evidence = {
        "budget_total": {"file": BUDGET_XLSX, "sheet": "BoQ", "cell": f"F{boq_total_row}",
                         "label": "GRAND TOTAL", "value": BOQ_TARGET_TOTAL,
                         "expected": CONTRACT_PRICE, "delta": BOQ_TARGET_TOTAL - CONTRACT_PRICE},
        "budget_om": {"file": BUDGET_XLSX, "sheet": "BoQ", "row": om_row, "wbs_code": "8.1",
                      "description": "Operation & Maintenance year 1",
                      "value": next(r["total"] for r in BOQ if r["wbs"] == "8.1")},
        "schedule_to": {"files": [SCHEDULE_XLSX, SCHEDULE_CSV], "activity_id": "A17",
                        "name": to["name"], "finish_day": to["finish_day"],
                        "finish_date": to["finish_date"],
                        "contract_time_for_completion_days": TIME_FOR_COMPLETION_DAYS,
                        "contract_milestone_table_day": TABLE_TAKING_OVER_DAY},
    }
    items = []
    for pid, title, cat, sev, reason, clause, anchor, related, ev in PROBLEMS:
        doc = {"budget_total": BUDGET_XLSX, "budget_om": BUDGET_XLSX,
               "schedule_to": SCHEDULE_XLSX}.get(ev, CONTRACT_PDF)
        item = {
            "id": pid,
            "title": title,
            "category": cat,
            "severity": sev,
            "severity_reason": reason,
            "document": doc,
            "clause": clause,
            "page": locate(pages, anchor),
            "anchor_quote": anchor,
        }
        if doc != CONTRACT_PDF:
            item["page_note"] = f"clause/page/anchor refer to {CONTRACT_PDF} (contract side)"
        if related:
            item["related_anchors"] = [
                {"document": CONTRACT_PDF, "clause": c, "page": locate(pages, q),
                 "anchor_quote": q} for c, q in related]
        if ev:
            item["evidence"] = evidence[ev]
        items.append(item)
    oracle = {
        "schema": "c2pro-gate0-oracle-v1",
        "synthetic": True,
        "notice": "All parties, figures and wording are fictitious test data.",
        "perspective": "pre-award review on behalf of the Contractor/bidder",
        "documents": {
            "contract": {"file": CONTRACT_PDF, "pages": len(pages),
                         "contract_price_eur": CONTRACT_PRICE,
                         "time_for_completion_days": TIME_FOR_COMPLETION_DAYS,
                         "commencement_date": COMMENCEMENT.isoformat()},
            "budget": {"file": BUDGET_XLSX, "line_items": len(BOQ),
                       "grand_total_eur": BOQ_TARGET_TOTAL},
            "schedule": {"files": [SCHEDULE_XLSX, SCHEDULE_CSV], "activities": len(SCHEDULE),
                         "taking_over_finish_day": to["finish_day"]},
        },
        "page_convention": "physical 1-based PDF page index (cover = page 1), computed with "
                           "pypdf; anchor_quote is a verbatim substring of that page's "
                           "pypdf extract_text() and occurs exactly once in the PDF",
        "acceptance": {
            "contract_problems_min_detected": 8,
            "contract_problems_total": 10,
            "budget_schedule_incoherences_required": 3,
            "severity_consistency": "same severity across Alerts, Review and Score",
        },
        "problems": items,
    }
    out.write_text(
        "# Gate 0 known-answer oracle - GENERATED by generate_gate0.py, do not hand-edit.\n"
        + yaml.safe_dump(oracle, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8")
    return items


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify(outdir: Path) -> None:
    from openpyxl import load_workbook

    pdf = outdir / CONTRACT_PDF
    pages = pdf_pages_text(pdf)
    assert 8 <= len(pages) <= 10, f"PDF has {len(pages)} pages (expected 8-10)"
    oracle = yaml.safe_load((outdir / ORACLE_YAML).read_text(encoding="utf-8"))
    probs = oracle["problems"]
    assert [p["id"] for p in probs] == [f"P{i}" for i in range(1, 11)] + ["B1", "B2", "B3"]
    for p in probs:
        for a in [p] + p.get("related_anchors", []):
            assert a["anchor_quote"] in pages[a["page"] - 1], (p["id"], a)
    full = "\n".join(pages)
    assert "Grid Compliance Certificate" not in full.split("2. SCOPE OF WORKS")[0], "P3 defined?"
    for forbidden in ("All Risks", "epidemic", "pandemic", "governmental", "Clause 18."):
        if forbidden == "Clause 18.":
            assert full.count(forbidden) == 1
        else:
            assert forbidden.lower() not in full.lower(), forbidden

    wb = load_workbook(outdir / BUDGET_XLSX)
    ws = wb["BoQ"]
    items = [r for r in ws.iter_rows(min_row=5, values_only=True) if r[0]]
    assert sum(r[5] for r in items) == BOQ_TARGET_TOTAL
    total = next(r for r in ws.iter_rows(values_only=True) if r[1] == "GRAND TOTAL")[5]
    assert total == BOQ_TARGET_TOTAL, total
    assert all(r[2] * r[4] == r[5] for r in items)
    assert any("Operation & Maintenance" in r[1] for r in items)

    ws = load_workbook(outdir / SCHEDULE_XLSX)["Schedule"]
    xrows = [list(r) for r in ws.iter_rows(min_row=2, values_only=True)]
    with (outdir / SCHEDULE_CSV).open(encoding="utf-8") as fh:
        crows = list(csv.reader(fh))[1:]
    assert [["" if v is None else str(v) for v in r] for r in xrows] == crows, "xlsx/csv schedule differ"
    to = next(r for r in xrows if r[1] == "Taking-Over")
    assert to[5] == SCHEDULE_TAKING_OVER_DAY and to[7] == (COMMENCEMENT + dt.timedelta(days=SCHEDULE_TAKING_OVER_DAY)).isoformat(), to
    boq_wbs = {r[0] for r in items}
    assert all(r[2] in boq_wbs for r in xrows), "schedule WBS not in BoQ"
    ms = {m[0]: m[2] for m in MILESTONES}
    assert ms["M6"] == TABLE_TAKING_OVER_DAY and sum(m[3] for m in MILESTONES) == 100


def generate(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    build_pdf(outdir / CONTRACT_PDF)
    total_row = build_budget(outdir / BUDGET_XLSX)
    build_schedule(outdir / SCHEDULE_XLSX, outdir / SCHEDULE_CSV)
    build_oracle(outdir / ORACLE_YAML, outdir / CONTRACT_PDF, total_row)
    verify(outdir)


OUTPUTS = [CONTRACT_PDF, BUDGET_XLSX, SCHEDULE_XLSX, SCHEDULE_CSV, ORACLE_YAML]


def sha256s(d: Path) -> dict[str, str]:
    return {n: hashlib.sha256((d / n).read_bytes()).hexdigest() for n in OUTPUTS}


def configure_commencement(value: dt.date) -> None:
    global COMMENCEMENT, SCHEDULE, SCHED_BY_ID, TEMPORAL_DEADLINES
    COMMENCEMENT = value
    TEMPORAL_DEADLINES = True
    SCHEDULE = compute_schedule()
    SCHED_BY_ID = {row["id"]: row for row in SCHEDULE}


def check_reproducibility(outdir: Path) -> int:
    with tempfile.TemporaryDirectory() as root:
        tmp = Path(root)
        generate(tmp / "a")
        generate(tmp / "b")
        a, b = sha256s(tmp / "a"), sha256s(tmp / "b")
        if a != b:
            print("NON-DETERMINISTIC:", {k for k in a if a[k] != b[k]})
            return 1
        cur = sha256s(outdir) if all((outdir / n).exists() for n in OUTPUTS) else {}
        for name, digest in a.items():
            flag = ""
            if cur:
                flag = " (matches committed)" if cur[name] == digest else " (DIFFERS from committed)"
            print(f"{digest}  {name}{flag}")
        return 0 if not cur or cur == a else 1


def require_private_directory(directory: Path) -> None:
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("--out must point to a directory")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise ValueError("--out must use directories owned by you and not writable by others")


def require_regular_outputs(output: Path) -> None:
    for name in OUTPUTS:
        try:
            info = (output / name).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("existing fixture outputs must be regular, unlinked files")


def fixture_output_dir(requested: Path, *, create: bool) -> Path:
    """Use the fixture directory or a private subdirectory of the system temp root."""
    output = requested.resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if output == HERE:
        require_regular_outputs(HERE)
        return HERE
    if output == temp_root or not output.is_relative_to(temp_root):
        raise ValueError("--out must be the fixture directory or a subdirectory of the system temp directory")
    current = temp_root
    for part in output.relative_to(temp_root).parts:
        current /= part
        if create:
            current.mkdir(mode=0o700, exist_ok=True)
        try:
            require_private_directory(current)
        except FileNotFoundError:
            # --check can compare two fresh builds without an existing baseline.
            return output
    require_regular_outputs(current)
    return current


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=HERE,
                    help="fixture directory (default) or a private subdirectory of the system temp directory")
    ap.add_argument("--commencement", type=dt.date.fromisoformat,
                    help="ISO date; adds absolute temporal-deadline pilot clauses")

    ap.add_argument("--check", action="store_true",
                    help="generate twice in temp dirs and assert identical SHA-256")
    args = ap.parse_args()
    try:
        outdir = fixture_output_dir(args.out, create=not args.check)
    except (OSError, RuntimeError, ValueError) as exc:
        ap.error(str(exc))
    if args.commencement is not None:
        configure_commencement(args.commencement)
    if args.check:
        return check_reproducibility(outdir)
    generate(outdir)
    for n, h in sha256s(outdir).items():
        print(f"{h}  {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

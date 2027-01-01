#!/usr/bin/env python3
"""Regenerate the fictional ten-page B12 contract with the API's pinned ReportLab."""

from pathlib import Path

from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

PAGES = (
    (
        "Agreement and scope",
        """The Employer, Fallowglass Test Cooperative, and the Contractor, Lantern Ridge Test Works, agree that the Contractor shall design, procure, install and commission the Fallowglass North Demonstration Solar Park. The Works include the photovoltaic arrays, inverter shelters and all internal connections up to the delivery point. Commercial operation after handover is excluded.

The Contractor shall check the layout, record site conditions and provide the labour, materials and temporary facilities necessary for the Works. Drawings issued by the Employer describe the required outcome and do not transfer responsibility for the Contractor's design.

The agreement, its numbered clauses and its signed amendments constitute the complete agreement. A programme, progress report or delivery receipt does not amend the parties' obligations unless the parties execute a written variation.""",
    ),
    (
        "Contract Price",
        """The lump sum Contract Price is EUR 1,200,000.00, excluding sales tax.

The Contract Price covers the design, equipment, installation, commissioning and handover work described in Clause 1. The Contractor shall submit an itemised application for payment with the relevant certificates. Payment of an application is not acceptance of defective work and does not waive the Employer's inspection rights.

The parties shall record every approved variation separately from the Contract Price stated on this page. An application for payment shall distinguish the portion attributable to the original Works from the portion attributable to a signed variation. Unapproved estimates shall not be treated as earned payment.""",
    ),
    (
        "Customs Reimbursement",
        """The Employer shall reimburse verified customs charges up to USD 25,000.00. That reimbursement is separate from the lump sum.

The Contractor shall submit clearance records and receipts before requesting reimbursement under this clause. The Contractor shall identify the consignment, the date of payment and the amount actually paid. The Employer may reject costs that do not correspond to equipment incorporated into the Works.

A reimbursement is not a variation, is not a component of the Contract Price, and shall not alter the basis for computing delay damages. The parties shall keep the reimbursement in its stated currency and do not agree any exchange rate in this fixture.""",
    ),
    (
        "Notice to Proceed",
        """The Employer shall issue the notice to proceed once access to the site is available. The written notice shall identify the work areas released and the point of contact responsible for site induction. The Contractor shall confirm receipt and identify any area that cannot be entered safely.

The Contractor shall give the Employer its proposed site layout and temporary access plan before bringing heavy vehicles onto the site. The Contractor shall maintain access for emergency services and comply with the restrictions recorded in the site induction pack.

Arrival on site does not itself constitute the written notice to proceed. The Contractor shall document any instructions that affect access and keep them separate from its ordinary progress reports.""",
    ),
    (
        "Design Milestone",
        """The Contractor shall submit the approved drawings no later than 15th March 2027.

The submission shall include the single-line diagram, foundation details and a schedule of the equipment included in the design. The design record shall identify the drawing revision, its issue date and the author responsible for checking the calculations. Drawings supplied only for information shall be labelled as such.

If the Employer identifies an omission, the Contractor shall log the comment and show how it was addressed in the next issue. A review comment does not authorise a change in the scope or the agreed completion obligations. The Contractor shall retain superseded drawings for audit and shall not issue them for construction.""",
    ),
    (
        "Delivery Milestone",
        """The Contractor shall deliver all inverters by April 21, 2027.

The delivery record shall list each equipment identifier, the location of storage and any visible damage. The Contractor shall protect the equipment from weather and maintain storage conditions specified by its manufacturer. The Employer may inspect goods on arrival without accepting them as compliant with the agreement.

The Contractor shall coordinate access with the Employer and provide advance notice of abnormal loads. If any consignment is incomplete, the Contractor shall promptly explain what remains to be delivered and state the latest expected delivery date in its progress report.""",
    ),
    (
        "Completion",
        """The contractual completion date is June 30, 2027.

The Contractor shall request a completion inspection when installation, safety checks and commissioning are complete. The request shall include the as-built drawings, temporary works removal plan, operation instructions and the list of outstanding defects. The Employer shall record the findings of the inspection in writing.

Only a signed amendment may modify the contractual completion date. A date shown in an updated programme is a forecast, not an amendment. If the Contractor expects the Works to finish after the contractual date, it shall explain the reason in its next report and identify the activities affected.""",
    ),
    (
        "Delay Damages",
        """The Contractor shall pay liquidated damages of 0.2% per day of delay, capped at 15% of the Contract Price.

The calculation shall use the Contract Price stated in Clause 2 and shall not include the customs reimbursement in Clause 3. The Employer shall identify the days it relies on and give the Contractor a reasonable opportunity to comment on the calculation before issuing a payment notice.

A forecast in the programme does not by itself establish that a day of delay has occurred. The parties shall distinguish a warning about forecast completion from a notice claiming damages. Any deduction under this clause shall be shown separately in the payment record.""",
    ),
    (
        "Performance Tests and Warranty",
        """The Contractor shall deliver the test report within 30 days after the acceptance certificate.

Before testing, the Contractor shall provide a written test plan and confirm that the instruments have valid calibration records. The plan shall set out the operating conditions, measured values and steps for recording a failed test. Both parties may witness the tests and note any disagreement in the record.

The Contractor shall repair defects notified within the warranty period of 24 months after taking over. A notice shall describe the affected equipment and observed symptoms. The parties shall record the repair, the evidence of retesting and the date on which the equipment returned to service.""",
    ),
    (
        "Insurance and Notices",
        """The Contractor shall maintain insurance for the Works until final acceptance by the Employer.

A notice under this agreement shall be in writing and shall identify the clause under which it is given, the facts relied upon and the response requested. The receiving party shall acknowledge the date of receipt. Ordinary coordination messages are not formal notices unless clearly marked as such.

The parties shall first refer disputes to their appointed representatives for discussion. Each representative shall record the positions of both parties and any matter agreed. A settlement is effective only when recorded in writing and signed by both parties. No notice details or signatures are provided for this fictional contract.""",
    ),
)


def generate(path: Path) -> None:
    width, height = A4
    pdf = Canvas(str(path), pagesize=A4, invariant=1)
    pdf.setTitle("Fallowglass North Demonstration Solar Park - Synthetic EPC Contract")
    for number, (heading, text) in enumerate(PAGES, start=1):
        pdf.setFillColor(colors.HexColor("#23385A"))
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(58, height - 55, "FALLOWGLASS NORTH | ENGINEERING, PROCUREMENT AND CONSTRUCTION")
        pdf.setStrokeColor(colors.HexColor("#B6C4D6"))
        pdf.line(58, height - 68, width - 58, height - 68)
        pdf.setFont("Helvetica-Bold", 22)
        pdf.drawString(58, height - 116, f"Clause {number}: {heading}")
        pdf.setFillColor(colors.black)
        pdf.setFont("Helvetica", 12)
        y = height - 155
        for paragraph in text.split("\n\n"):
            for line in simpleSplit(paragraph, "Helvetica", 12, width - 116):
                pdf.drawString(58, y, line)
                y -= 18
            y -= 11
        if y < 90:
            raise ValueError(f"Clause {number} does not fit on its page")
        pdf.setFillColor(colors.HexColor("#50617B"))
        pdf.setFont("Helvetica", 10)
        pdf.drawString(58, 47, "FICTIONAL TEST FIXTURE | NOT FOR EXECUTION")
        pdf.drawRightString(width - 58, 47, f"{number} / {len(PAGES)}")
        pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    rl_config.useA85 = 0  # Keep compressed streams binary, as in a normal PDF.
    generate(Path(__file__).with_name("epc-en-10-pages.pdf"))

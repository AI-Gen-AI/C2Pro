/**
 * Test Suite ID: TS-FRT-HITL-QUEUE-001
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ReviewItemCard } from './ReviewItemCard';
import type { ReviewItemResponse } from '@/lib/api/generated/models';
import { ImpactLevel } from '@/lib/api/generated/models/impactLevel';
import { ReviewStatus } from '@/lib/api/generated/models/reviewStatus';

const item: ReviewItemResponse = {
  item_id: 'item-1',
  item_type: 'coherence_alert',
  current_status: ReviewStatus.PENDING_REVIEW_REQUIRED,
  confidence: 0.85,
  impact_level: ImpactLevel.HIGH,
  approved_by: null,
  approved_at: null,
  sla_due_date: '2026-12-31T00:00:00Z',
  created_at: '2026-04-09T10:00:00Z',
  item_data: {
    title: 'Budget mismatch requires review',
    summary: 'The detected budget evidence does not match the schedule package.',
    category: 'BUDGET',
    document_id: 'doc-123',
  },
};

describe('ReviewItemCard', () => {
  it('renders a human-readable summary and keeps raw JSON collapsed by default', () => {
    render(
      <ReviewItemCard
        item={item}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(screen.getByText('Budget mismatch requires review')).toBeInTheDocument();
    expect(screen.getByText(/detected budget evidence/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver evidencia' })).toHaveAttribute(
      'href',
      '/projects/project-1/evidence?documentId=doc-123&returnReviewItemId=item-1',
    );
    expect(screen.queryByText(/"document_id"/)).not.toBeInTheDocument();
  });

  it('reveals raw data only from the disclosure', async () => {
    render(
      <ReviewItemCard
        item={item}
        projectId="project-1"
        reviewerIdentityReady
        showTechnicalDetails
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    await userEvent.click(screen.getByTestId('expand-item-1'));
    await userEvent.click(screen.getByText('Datos en bruto'));

    expect(screen.getByText(/"document_id"/)).toBeInTheDocument();
  });
});

// C2PRO P0b HITL review UX hotfix: an analysis_critique review (a real
// LangGraph-gated HITL pause) must show a real decision title, the reason a
// human is in the loop, what the model concluded, and what each action
// means -- not just technical metadata. Object D #5.
const graphGatedItem: ReviewItemResponse = {
  item_id: 'doc-456',
  row_id: 'row-789',
  item_type: 'contract',
  current_status: ReviewStatus.PENDING_REVIEW_REQUIRED,
  confidence: 0,
  impact_level: ImpactLevel.HIGH,
  approved_by: null,
  approved_at: null,
  sla_due_date: '2026-12-31T00:00:00Z',
  created_at: '2026-04-09T10:00:00Z',
  resumable: true,
  item_data: {
    project_id: 'proj-1',
    document_id: 'doc-456',
    document_filename: 'contract_english_only.pdf',
    doc_type: 'contract',
    critique_notes: 'The extracted risk register omits a termination-for-convenience clause.',
    reason:
      'This document was flagged as high impact and requires human review before the analysis can complete.',
    approve_meaning:
      'Continue the analysis using this reviewed result. The document will be marked ANALYZED once processing completes.',
    reject_meaning:
      'Reject this result. The document will require correction or re-analysis before it can be marked ANALYZED.',
  },
};

describe('ReviewItemCard - graph-gated HITL review', () => {
  it('shows a real decision title, reason, model conclusion, and outcome meanings', () => {
    render(
      <ReviewItemCard
        item={graphGatedItem}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(
      screen.getByText('Aprobar el análisis de contract_english_only.pdf'),
    ).toBeInTheDocument();
    // The backend's English reason is never the headline of an analysis review.
    expect(screen.queryByText(/flagged as high impact and requires human review/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Revisa los hallazgos que requieren tu decisión/i)).toBeInTheDocument();
    expect(
      screen.getByText(/termination-for-convenience clause/i),
    ).toBeInTheDocument();
    // The backend's English helper lines are shown in Spanish.
    expect(screen.getByText(/Continúa el análisis con este resultado revisado/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Rechaza este resultado\. El documento requerirá corrección/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Continue the analysis/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Reject this result/i)).not.toBeInTheDocument();
  });

  it('legacy item without critique notes: Spanish reason line, raw backend text only in technical details', async () => {
    const legacy: ReviewItemResponse = {
      ...graphGatedItem,
      item_data: { ...graphGatedItem.item_data, critique_notes: undefined },
    };
    const { unmount } = render(
      <ReviewItemCard
        item={legacy}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByTestId('review-reason-doc-456')).toHaveTextContent(
      'Este análisis requiere tu revisión antes de completarse',
    );
    expect(screen.queryByText(/flagged as high impact/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Continue the analysis/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Continúa el análisis con este resultado revisado/i)).toBeInTheDocument();
    unmount();

    render(
      <ReviewItemCard
        item={legacy}
        projectId="project-1"
        reviewerIdentityReady
        showTechnicalDetails
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.queryByTestId('review-reason-raw-doc-456')).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('expand-doc-456'));
    expect(screen.getByTestId('review-reason-raw-doc-456')).toHaveTextContent(/flagged as high impact/i);
  });

  it('never shows a literal 0% confidence as if it were a real score', () => {
    render(
      <ReviewItemCard
        item={graphGatedItem}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(screen.queryByText(/Confianza 0%/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Confianza: sin evaluar/i)).not.toBeInTheDocument();
  });

  it('distinguishes an explicitly assessed zero from unknown confidence', () => {
    render(
      <ReviewItemCard
        item={{
          ...graphGatedItem,
          item_data: { ...graphGatedItem.item_data, confidence_assessed: true },
        }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(screen.getByText('Confianza 0%')).toBeInTheDocument();
    expect(screen.queryByText('Confianza: sin evaluar')).not.toBeInTheDocument();
  });

  it('hides row_id and other identifiers behind Technical details', async () => {
    render(
      <ReviewItemCard
        item={graphGatedItem}
        projectId="project-1"
        reviewerIdentityReady
        showTechnicalDetails
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(screen.queryByText('row-789')).not.toBeInTheDocument();

    await userEvent.click(screen.getByTestId('expand-doc-456'));

    expect(screen.getByText('row-789')).toBeInTheDocument();
    expect(screen.getByText('Detalles técnicos')).toBeInTheDocument();
  });
});


describe('ReviewItemCard - final decision after individual risks', () => {
  it('keeps Approve all at the foot of the analysis and blocks it until findings are confirmed', () => {
    const onApprove = vi.fn();
    const renderFindings = () => <div data-testid="findings-slot">Individual risks listed first</div>;
    const props = { item: graphGatedItem, projectId: 'project-1', reviewerIdentityReady: true, onApprove, onReject: vi.fn(), renderFindings };
    const { rerender } = render(<ReviewItemCard {...props} finalApprovalReady={false} />);
    const button = screen.getByTestId('approve-doc-456');
    expect(button).toHaveTextContent('Cerrar revisión y aprobar análisis');
    expect(button).toBeDisabled();
    expect(screen.getByTestId('review-final-blocked-doc-456')).toHaveTextContent(/Revisa todos los hallazgos de arriba/i);
    const cardText = screen.getByTestId('review-item-doc-456').textContent ?? '';
    expect(cardText.indexOf('Individual risks listed first')).toBeLessThan(cardText.indexOf('Cerrar revisión y aprobar análisis'));
    rerender(<ReviewItemCard {...props} finalApprovalReady />);
    expect(button).toBeEnabled();
  });
});

describe('ReviewItemCard - progressive disclosure of unverified AI critique', () => {
  it('groups numbered critique notes without inventing proof or individual approval', async () => {
    const notes = [
      '1. MISSING CLAUSE REFERENCES: Clause 5.2 needs traceability.',
      '2. DEFECT RECTIFICATION: The source states Contractor cost within fourteen (14) days.',
    ].join('\n\n');
    render(
      <ReviewItemCard
        item={{
          ...graphGatedItem,
          item_data: { ...graphGatedItem.item_data, critique_notes: notes },
        }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(screen.getByText(/2 observaciones de la crítica de IA sin verificar/i)).toBeInTheDocument();
    expect(screen.getByText(/MISSING CLAUSE REFERENCES/i)).toBeInTheDocument();
    expect(screen.getByText(/DEFECT RECTIFICATION/i)).toBeInTheDocument();
    expect(screen.queryByText(/^Hallazgos verificados$/i)).not.toBeInTheDocument();
    expect(screen.getByText(/^Cerrar revisión y aprobar análisis$/i)).toBeInTheDocument();
    expect(screen.getByText(/evidencia de la fuente original/i)).toBeInTheDocument();
  });
});

// C2PRO #714: decisions are offered only for the exact bound candidate, and an
// ESCALATED review is still awaiting a (senior) human decision.
describe('ReviewItemCard #714 decision readiness', () => {
  it('disables approve/reject and says so while the candidate is not bound yet', async () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    render(
      <ReviewItemCard
        item={{ ...graphGatedItem, decision_ready: false }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={onApprove}
        onReject={onReject}
      />,
    );

    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
    expect(screen.getByTestId('reject-doc-456')).toBeDisabled();
    expect(screen.getByTestId('candidate-preparing-doc-456')).toHaveTextContent(
      /preparando el análisis/i,
    );
    await userEvent.click(screen.getByTestId('approve-doc-456'));
    expect(onApprove).not.toHaveBeenCalled();
  });

  it('offers decisions once the candidate is bound', () => {
    render(
      <ReviewItemCard
        item={{ ...graphGatedItem, decision_ready: true }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByTestId('approve-doc-456')).toBeEnabled();
    expect(screen.queryByTestId('candidate-preparing-doc-456')).not.toBeInTheDocument();
  });

  it('keeps an ESCALATED review actionable', () => {
    render(
      <ReviewItemCard
        item={{ ...graphGatedItem, current_status: ReviewStatus.ESCALATED, decision_ready: true }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByTestId('approve-doc-456')).toBeEnabled();
    expect(screen.getByTestId('reject-doc-456')).toBeEnabled();
  });
});

describe('PQ-HITL-06 review item source navigation', () => {
  it('renders independent source links only when document, revision and clause IDs exist', () => {
    render(
      <ReviewItemCard
        item={{ ...item, item_data: {
          ...item.item_data,
          source_references: [
            { document_id: 'doc-123', revision_id: 'rev-a', clause_id: 'clause-52', clause_code: '5.2' },
            { document_id: 'doc-123', revision_id: 'rev-a', clause_id: 'clause-13', clause_code: '1.3' },
          ],
        } }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByRole('link', { name: 'Ver la cláusula citada §5.2' })).toHaveAttribute(
      'href', '/projects/project-1/evidence?documentId=doc-123&revisionId=rev-a&highlightId=clause-52&returnReviewItemId=item-1',
    );
    expect(screen.getByRole('link', { name: 'Ver la cláusula citada §1.3' })).toHaveAttribute(
      'href', '/projects/project-1/evidence?documentId=doc-123&revisionId=rev-a&highlightId=clause-13&returnReviewItemId=item-1',
    );
    expect(screen.getByRole('link', { name: 'Ver evidencia' })).toBeInTheDocument();
  });

  it('preserves three distinct multi-document §6.1/§6.3/§6.4 source addresses', () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    render(
      <ReviewItemCard
        item={{ ...item, item_data: {
          ...item.item_data,
          critique_notes: 'An unverified critique of §6.1 and §6.4.',
          source_references: [
            { document_id: 'doc-a', revision_id: 'rev-a', clause_id: 'a-61', clause_code: '6.1' },
            { document_id: 'doc-a', revision_id: 'rev-a', clause_id: 'a-63', clause_code: '6.3' },
            { document_id: 'doc-b', revision_id: 'rev-b', clause_id: 'b-64', clause_code: '6.4' },
            { document_id: 'doc-a', revision_id: 'rev-a', clause_id: 'a-61', clause_code: '6.1' },
            { document_id: 'doc-b', revision_id: 'rev-b', clause_code: '6.2' },
            { document_id: 'doc-b', clause_id: 'forged-65', clause_code: '6.5' },
          ],
        } }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={onApprove}
        onReject={onReject}
      />,
    );

    const sourceLinks = screen.getAllByRole('link', { name: /^Ver la cláusula citada §/ });
    expect(sourceLinks).toHaveLength(3);
    expect(sourceLinks.map((link) => link.getAttribute('href'))).toEqual([
      '/projects/project-1/evidence?documentId=doc-a&revisionId=rev-a&highlightId=a-61&returnReviewItemId=item-1',
      '/projects/project-1/evidence?documentId=doc-a&revisionId=rev-a&highlightId=a-63&returnReviewItemId=item-1',
      '/projects/project-1/evidence?documentId=doc-b&revisionId=rev-b&highlightId=b-64&returnReviewItemId=item-1',
    ]);
    // A source link locates a clause; it never turns the prose into a
    // verified finding or executes an HITL decision on navigation.
    expect(screen.queryByRole('link', { name: /§6\.5/ })).not.toBeInTheDocument();
    expect(onApprove).not.toHaveBeenCalled();
    expect(onReject).not.toHaveBeenCalled();
  });

});

// ADR-032: a Budget/Schedule trust candidate is decided only as a source-trust decision.
describe('ReviewItemCard structured-source trust review', () => {
  const structured: ReviewItemResponse = {
    item_id: 'doc-budget',
    row_id: 'row-trust',
    item_type: 'budget',
    current_status: ReviewStatus.PENDING_REVIEW_REQUIRED,
    confidence: 1,
    impact_level: ImpactLevel.MEDIUM,
    approved_by: null,
    approved_at: null,
    sla_due_date: '2026-12-31T00:00:00Z',
    created_at: '2026-11-01T10:00:00Z',
    item_data: { trust_kind: 'structured_source', reason: 'Structured source awaits an explicit human trust decision.' },
    resumable: false,
    decision_ready: true,
    trust_kind: 'structured_source',
    candidate_binding: { artifact_id: 'a-1', artifact_version: 1, artifact_hash: 'f'.repeat(64) },
  };

  it('says exactly what approving a structured source does and does not do', () => {
    render(
      <ReviewItemCard item={structured} projectId="project-1" reviewerIdentityReady onApprove={vi.fn()} onReject={vi.fn()} />,
    );

    expect(screen.getByText('Confiar en la fuente estructurada (Presupuesto)')).toBeInTheDocument();
    expect(screen.getByText(/No aprueba costes, fechas, una línea base del WBS, la salud del proyecto ni la coherencia/i)).toBeInTheDocument();
    expect(screen.getByText(/no se considerará fiable y no se podrá vincular al WBS/i)).toBeInTheDocument();
  });
});

describe('ReviewItemCard - per-finding surface (S5)', () => {
  const pending: ReviewItemResponse = { ...item, row_id: 'row-9', resumable: true, decision_ready: true };

  it('renders the findings surface only for a pending, candidate-bound analysis review', () => {
    const renderFindings = vi.fn(() => <div data-testid="findings-slot" />);
    const props = { projectId: 'project-1', reviewerIdentityReady: true, onApprove: vi.fn(), onReject: vi.fn(), renderFindings };
    const { rerender } = render(<ReviewItemCard item={pending} {...props} />);
    expect(screen.getByTestId('findings-slot')).toBeInTheDocument();

    rerender(<ReviewItemCard item={{ ...pending, trust_kind: 'structured_source' }} {...props} />);
    expect(screen.queryByTestId('findings-slot')).not.toBeInTheDocument();
    rerender(<ReviewItemCard item={{ ...pending, row_id: null }} {...props} />);
    expect(screen.queryByTestId('findings-slot')).not.toBeInTheDocument();
    rerender(<ReviewItemCard item={{ ...pending, decision_ready: false }} {...props} />);
    expect(screen.queryByTestId('findings-slot')).not.toBeInTheDocument();
    rerender(<ReviewItemCard item={{ ...pending, current_status: ReviewStatus.APPROVED }} {...props} />);
    expect(screen.queryByTestId('findings-slot')).not.toBeInTheDocument();
  });
});


describe('ACC-01 review critique disclosure', () => {
  it('does not overwhelm the queue with all seven multiline observations by default', async () => {
    const notes = [
      '2. CLAUSE 5.2 TRUNCATION — Preliminary observation, not validated.',
      '3. DESCRIPTION ACCURACY — Check the computed milestone.',
      '4. DESCRIPTION ACCURACY — Check retention.',
      '5. COMPLETENESS — Consider missing clauses.',
      '6. PLACEHOLDER TOKENS — Verify source.',
      '7. CATEGORY ASSIGNMENT — Check the risk grouping.',
      '8. CONFIDENCE FIELDS — No measured confidence.',
    ].join('\n');
    render(
      <ReviewItemCard
        item={{ ...graphGatedItem, item_data: { ...graphGatedItem.item_data, critique_notes: notes } }}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    const details = screen.getByTestId('critique-disclosure-doc-456');
    expect(details).not.toHaveAttribute('open');
    expect(details.querySelector('summary')).toHaveTextContent('7 observaciones');
    expect(details.querySelector('summary')).toHaveTextContent(/sin verificar/i);
    await userEvent.click(details.querySelector('summary')!);
    expect(details).toHaveAttribute('open');
    expect(screen.getByText(/Check the computed milestone/i)).toBeInTheDocument();
  });
});


describe('ReviewItemCard - G1 source-bound technical WBS', () => {
  it('shows verified analyzed-text quotes, marks fabricated items unverified and blocks only approval', async () => {
    const spec: ReviewItemResponse = {
      ...graphGatedItem,
      item_type: 'technical_spec',
      item_data: {
        ...graphGatedItem.item_data,
        doc_type: 'technical_spec',
        wbs_source_evidence_passed: false,
        wbs_source_evidence_total: 2,
        wbs_source_evidence_verified: 1,
        wbs_source_evidence: [
          {
            code: '1.2',
            name: 'FAT',
            found_in_analysis_text: true,
            source_quote: 'Factory acceptance testing shall be completed',
          },
          {
            code: '1.2.1',
            name: 'Invented pressure test',
            found_in_analysis_text: false,
            source_quote: null,
          },
        ],
      },
    };
    render(
      <ReviewItemCard
        item={spec}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByText('Coincidencias con el texto de origen del WBS: 1/2')).toBeInTheDocument();
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
    expect(screen.getByTestId('reject-doc-456')).not.toBeDisabled();
    await userEvent.click(screen.getByText('Ver las citas de origen del WBS'));
    expect(screen.getByText(/Factory acceptance testing shall be completed/)).toBeInTheDocument();
    expect(screen.getByText(/No hay una cita literal que coincida/)).toBeInTheDocument();
    expect(screen.getByText(/una coincidencia literal en el texto analizado no es una aprobación de fondo/i)).toBeInTheDocument();
  });

  it('keeps the review action available when the pre-HITL WBS citations all match', () => {
    const spec: ReviewItemResponse = {
      ...graphGatedItem,
      item_type: 'technical_spec',
      item_data: {
        ...graphGatedItem.item_data,
        doc_type: 'technical_spec',
        wbs_source_evidence_passed: true,
        wbs_source_evidence_total: 1,
        wbs_source_evidence_verified: 1,
        wbs_source_evidence: [{
          code: '1.2',
          name: 'FAT',
          found_in_analysis_text: true,
          source_quote: 'Factory acceptance testing shall be completed',
        }],
      },
    };
    render(
      <ReviewItemCard
        item={spec}
        projectId="project-1"
        reviewerIdentityReady
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );
    expect(screen.getByTestId('approve-doc-456')).not.toBeDisabled();
    expect(screen.queryByTestId('review-wbs-unverified-doc-456')).not.toBeInTheDocument();
  });
});


describe('A30a review presentation', () => {
  it('hides the disabled critique without relaxing the review gate or showing document severity as finding severity', () => {
    const item = { ...graphGatedItem, approvable: false, item_data: {
      ...graphGatedItem.item_data, n4_coverage: null,
      critique_notes: 'N12 critique disabled (C2PRO_N12_MODE=off): not assessed; human review required.',
    } };
    render(<ReviewItemCard item={item} projectId="project-1" reviewerIdentityReady finalApprovalReady onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(screen.queryByTestId('critique-disclosure-doc-456')).not.toBeInTheDocument();
    expect(screen.getByTestId('review-item-doc-456')).not.toHaveTextContent('C2PRO_N12_MODE=off');
    expect(screen.queryByText('Pendiente de evaluar')).not.toBeInTheDocument();
    expect(screen.queryByText(/Severidad: consultar hallazgos/)).not.toBeInTheDocument();
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
    expect(screen.getByTestId('approve-doc-456')).toHaveTextContent('Cerrar revisión y aprobar análisis');
  });
});

describe('A21 final approval with N4 coverage', () => {
  it('respects backend approvable=false even after all findings are confirmed', () => {
    const onApprove = vi.fn();
    const incomplete = { schema_version: 'n4-coverage-v1', status: 'COMPLETE_WITH_GAPS',
      run_id: 'synthetic-run', source_sha256: 'a'.repeat(64), total_windows: 2,
      examined_windows: 1, gap_windows: [1], gaps: [{ ordinal: 1, resolution: 'OPEN' }] };
    render(<ReviewItemCard item={{ ...graphGatedItem, approvable: false, item_data: { ...graphGatedItem.item_data, n4_coverage: incomplete } }}
      projectId="project-1" reviewerIdentityReady finalApprovalReady onApprove={onApprove} onReject={vi.fn()} />);
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
    expect(screen.getByTestId('reject-doc-456')).toBeEnabled();
    expect(screen.getByText(/Sección 2 de 2 no analizada/i)).toBeInTheDocument();
    expect(onApprove).not.toHaveBeenCalled();
  });

  const waiver = {
    ordinal: 1, resolution: 'CLOSED_MANUALLY', closure_kind: 'HUMAN_WAIVED_GAP',
    closed_reason: 'Synthetic documented exception',
    closed_by: 'b3fb4306-42f3-4f5f-9f8d-1a2b3c4d5e6f',
    closed_at: '2026-12-01T15:00:00.123456+00:00',
  };

  function renderWaiver(
    gaps: Record<string, unknown>[],
    approvable?: boolean | null,
    finalApprovalReady = true,
    wbsEvidencePassed?: boolean,
  ) {
    const coverage = { schema_version: 'n4-coverage-v1', status: 'COMPLETE_WITH_GAPS',
      run_id: 'synthetic-run', source_sha256: 'a'.repeat(64), total_windows: 2,
      examined_windows: 1, gap_windows: [1], gaps };
    const onApprove = vi.fn();
    const itemData = { ...graphGatedItem.item_data, n4_coverage: coverage,
      ...(wbsEvidencePassed === undefined ? {} : {
        doc_type: 'technical_spec', wbs_source_evidence_passed: wbsEvidencePassed,
      }) };
    render(<ReviewItemCard item={{ ...graphGatedItem, approvable, item_data: itemData }}
      projectId="project-1" reviewerIdentityReady finalApprovalReady={finalApprovalReady} onApprove={onApprove} onReject={vi.fn()} />);
    return onApprove;
  }

  it.each([
    [false, true, false],
    [true, false, false],
    [true, true, true],
    [false, false, false],
  ])('displays the waiver with approvable=%s and findings ready=%s (can approve=%s)', async (approvable, findingsReady, canApprove) => {
    const onApprove = renderWaiver([waiver], approvable, findingsReady);
    const record = screen.getByTestId('n4-human-waiver-1');
    expect(record).toHaveTextContent('dispensa humana registrada (no examinada por la IA)');
    expect(record).toHaveTextContent(waiver.closed_reason);
    expect(record).toHaveTextContent(waiver.closed_by);
    expect(record).toHaveTextContent(waiver.closed_at);
    expect(record.querySelector('time')).toHaveAttribute('datetime', waiver.closed_at);
    expect(screen.queryByRole('button', { name: /sección 2.*reintento/i })).not.toBeInTheDocument();
    const approve = screen.getByTestId('approve-doc-456');
    if (canApprove) {
      expect(approve).toBeEnabled();
      expect(screen.queryByTestId('review-final-blocked-doc-456')).not.toBeInTheDocument();
      await userEvent.click(approve);
      expect(onApprove).toHaveBeenCalledTimes(1);
    } else {
      expect(approve).toBeDisabled();
      expect(screen.getByTestId('review-final-blocked-doc-456')).toHaveTextContent(
        approvable ? /revisa todos los hallazgos de arriba/i : /no está disponible según el servidor/i,
      );
      await userEvent.click(approve);
      expect(onApprove).not.toHaveBeenCalled();
    }
    expect(screen.getByTestId('reject-doc-456')).toBeEnabled();
    expect(screen.getByTestId('n4-human-waiver-1')).toBeInTheDocument();
  });

  it.each([false, null, undefined])('respects explicit server veto without N4 coverage (approvable=%s)', async (approvable) => {
    const onApprove = vi.fn();
    render(<ReviewItemCard item={{ ...graphGatedItem, approvable }}
      projectId="project-1" reviewerIdentityReady finalApprovalReady onApprove={onApprove} onReject={vi.fn()} />);
    const approve = screen.getByTestId('approve-doc-456');
    if (approvable === false) {
      expect(approve).toBeDisabled();
    } else {
      expect(approve).toBeEnabled();
    }
    await userEvent.click(approve);
    expect(onApprove).toHaveBeenCalledTimes(approvable === false ? 0 : 1);
  });

  it.each([undefined, null])('does not infer permission when backend approvable=%s', (approvable) => {
    renderWaiver([waiver], approvable);
    expect(screen.getByTestId('n4-human-waiver-1')).toBeInTheDocument();
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
  });

  it.each([false, true])('preserves independent technical_spec WBS evidence gate (passed=%s) with N4 eligible and findings ready', async (passed) => {
    const onApprove = renderWaiver([waiver], true, true, passed);
    const approve = screen.getByTestId('approve-doc-456');
    expect(screen.getByTestId('n4-human-waiver-1')).toBeInTheDocument();
    expect(screen.getByTestId('reject-doc-456')).toBeEnabled();
    if (passed) {
      expect(approve).toBeEnabled();
    } else {
      expect(approve).toBeDisabled();
      expect(screen.getByTestId('review-wbs-unverified-doc-456')).toBeInTheDocument();
    }
    await userEvent.click(approve);
    expect(onApprove).toHaveBeenCalledTimes(passed ? 1 : 0);
  });

  it.each([
    { ...waiver, closure_kind: undefined },
    { ...waiver, resolution: 'OPEN' },
    { ...waiver, closed_reason: '' },
    { ...waiver, closed_by: '' },
    { ...waiver, closed_at: 'invalid' },
  ])('does not certify incomplete or contradictory closure metadata (%j)', (gap) => {
    renderWaiver([gap], false);
    expect(screen.getByTestId('n4-closure-unverified-1')).toBeInTheDocument();
    expect(screen.queryByTestId('n4-human-waiver-1')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /sección 2.*reintento/i })).not.toBeInTheDocument();
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
  });

  it('does not certify duplicate closure projections', () => {
    renderWaiver([waiver, waiver], false);
    expect(screen.getByTestId('n4-closure-unverified-1')).toBeInTheDocument();
    expect(screen.queryByTestId('n4-human-waiver-1')).not.toBeInTheDocument();
    expect(screen.getByTestId('approve-doc-456')).toBeDisabled();
  });
});


describe('A30a end-user view hides technical internals', () => {
  it('does not offer Technical details, Raw data, row IDs or the N12 mode flag by default', () => {
    const item = { ...graphGatedItem, item_data: {
      ...graphGatedItem.item_data,
      critique_notes: 'N12 critique disabled (C2PRO_N12_MODE=off): not assessed; human review required.',
    } };
    render(<ReviewItemCard item={item} projectId="project-1" reviewerIdentityReady onApprove={vi.fn()} onReject={vi.fn()} />);
    const card = screen.getByTestId('review-item-doc-456');
    expect(screen.queryByTestId('expand-doc-456')).not.toBeInTheDocument();
    expect(screen.queryByTestId('detail-doc-456')).not.toBeInTheDocument();
    for (const internal of ['Technical details', 'Raw data', 'Review row ID', 'Resumable workflow', 'row-789', 'C2PRO_N12_MODE', 'N12 critique disabled']) {
      expect(card).not.toHaveTextContent(internal);
    }
  });

  it('presents a null confidence as not evaluated, never as a score', () => {
    const item = { ...graphGatedItem, confidence: null as unknown as number };
    render(<ReviewItemCard item={item} projectId="project-1" reviewerIdentityReady onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(screen.queryByText(/Confianza: sin evaluar/)).not.toBeInTheDocument();
    expect(screen.getByTestId('review-item-doc-456')).not.toHaveTextContent(/NaN|Confidence 0%/);
  });
});

describe('JV1-F1 review card copy', () => {
  it('uses Spanish dates, "Revisar antes de" and a Spanish priority label, never SLA or raw enums', () => {
    render(<ReviewItemCard item={item} projectId="project-1" reviewerIdentityReady onApprove={vi.fn()} onReject={vi.fn()} />);
    const card = screen.getByTestId('review-item-item-1');
    expect(card).toHaveTextContent('Revisar antes de: 31 dic 2026');
    expect(card).toHaveTextContent('Creado: 9 abr 2026');
    expect(card).not.toHaveTextContent(/SLA|Plazo \(/);
    expect(card).not.toHaveTextContent(/\b(HIGH|MEDIUM|LOW|CRITICAL)\b/);
    expect(card).toHaveTextContent('Alta');
  });
});

describe('JV1-F1 "Ver evidencia" link', () => {
  it('carries the page (never the quote text) when the review has it, and keeps the way back', () => {
    const withQuote = { ...item, item_data: { ...item.item_data, page_number: 7, source_quote: 'Texto citado del contrato' } };
    render(<ReviewItemCard item={withQuote} projectId="project-1" reviewerIdentityReady onApprove={vi.fn()} onReject={vi.fn()} />);
    const href = screen.getByRole('link', { name: 'Ver evidencia' }).getAttribute('href') ?? '';
    const url = new URL(href, 'http://x');
    expect(url.pathname).toBe('/projects/project-1/evidence');
    expect(url.searchParams.get('documentId')).toBe('doc-123');
    expect(url.searchParams.get('page')).toBe('7');
    expect(url.searchParams.has('quote')).toBe(false);
    expect(href).not.toContain('Texto');
    expect(url.searchParams.get('returnReviewItemId')).toBe('item-1');
  });
});

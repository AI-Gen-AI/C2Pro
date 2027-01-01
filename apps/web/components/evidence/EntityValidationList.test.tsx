/**
 * PQ-HITL-03: no false "nothing extracted" in an unresolved current view.
 */
import { describe, expect, it, vi } from 'vitest';
import { englishFindings } from '@/src/tests/english-sweep';
import { render, screen } from '@testing-library/react';
import { EntityValidationList } from './EntityValidationList';

describe('EntityValidationList truthful empty state', () => {
  it('does not equate an empty current view with no stored extraction', () => {
    render(
      <EntityValidationList
        entities={[]}
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    );

    expect(
      screen.getByText('No hay cláusulas en la vista de evidencias actual'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/pendiente de revisión o que no se hayan extraído cláusulas/i),
    ).toBeInTheDocument();
    expect(screen.queryByText('No entities found')).not.toBeInTheDocument();
    expect(
      screen.queryByText('No extracted entities available for this document.'),
    ).not.toBeInTheDocument();
  });
});

describe('EntityValidationList counters never invent a pending decision', () => {
  const clause = { id: 'c1', type: 'Clause', text: 'Clause text', confidence: 65, page: 1, approvalResourceType: null, validationStatus: 'pending' as const };
  const stakeholder = { id: 's1', type: 'Stakeholder', text: 'Stakeholder text', confidence: 95, page: 1, approvalResourceType: 'stakeholders', validationStatus: 'pending' as const };

  it('clauses are inspection only: not counted as pending and never approved by the counters', () => {
    render(<EntityValidationList entities={[clause]} onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(screen.getByText('0 pendientes')).toBeInTheDocument();
    expect(screen.getByText('0 aprobados')).toBeInTheDocument();
    expect(screen.getByTestId('stat-inspection-only')).toHaveTextContent('1 solo consulta');
    expect(screen.queryByRole('button', { name: /ir al siguiente pendiente/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^aprobar$/i })).not.toBeInTheDocument();
  });

  it('only entities whose decision can be persisted are pending and actionable', () => {
    render(<EntityValidationList entities={[clause, stakeholder]} onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(screen.getByText('1 pendientes')).toBeInTheDocument();
    expect(screen.getByTestId('stat-inspection-only')).toHaveTextContent('1 solo consulta');
    expect(screen.getAllByRole('button', { name: /^aprobar$/i })).toHaveLength(1);
  });
});

describe('EntityValidationList language sweep', () => {
  it('has no English in the list, the empty state or the loading state', () => {
    const clause = { id: 'c1', type: 'Clause', text: 'Texto', confidence: 65, page: 1, approvalResourceType: null, validationStatus: 'pending' as const };
    const list = render(<EntityValidationList entities={[clause]} onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(englishFindings(list.container)).toEqual([]);
    list.unmount();
    const empty = render(<EntityValidationList entities={[]} onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(englishFindings(empty.container)).toEqual([]);
    empty.unmount();
    const loading = render(<EntityValidationList entities={[]} isLoading onApprove={vi.fn()} onReject={vi.fn()} />);
    expect(englishFindings(loading.container)).toEqual([]);
  });
});

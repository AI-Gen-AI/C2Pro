import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  act, createTestQueryClient, createTestWrapper, fireEvent,
  renderWithProviders, screen, waitFor, within,
} from "@/src/tests/test-utils";
import {
  GovernedWBSChangeSetsPanel,
  governedWbsChangeSetsQueryKey,
  type GovernedWBSLegacyNode,
} from "./GovernedWBSChangeSetsPanel";

const { api, authState, sessionState } = vi.hoisted(() => ({
  api: {
    list: vi.fn(),
    detail: vi.fn(),
    create: vi.fn(),
    command: vi.fn(),
    submit: vi.fn(),
    reopen: vi.fn(),
    withdraw: vi.fn(),
    reject: vi.fn(),
    approve: vi.fn(),
    proposalPreview: vi.fn(),
    proposalCreate: vi.fn(),
    rebase: vi.fn(),
  },
  authState: {
    data: {
      user: {
        id: "user-a",
        role: "user",
        is_active: true,
      },
    },
    isLoading: false,
    isError: false,
  },
  sessionState: {
    orgId: "org-a",
    userId: "user-a",
    isLoaded: true,
  },
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => sessionState,
}));

vi.mock("@/lib/api/generated/authentication/authentication", () => ({
  useGetMeApiV1AuthMeGet: () => authState,
}));

vi.mock("@/lib/api/generated/wbs-governance/wbs-governance", () => ({
  listWbsChangeSetsApiV1ProjectsProjectIdWbsGovernanceChangeSetsGet: api.list,
  getWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdGet: api.detail,
  createWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsPost: api.create,
  executeWbsChangeSetCommandApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdCommandsPost: api.command,
  submitWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdSubmitPost: api.submit,
  reopenWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdReopenPost: api.reopen,
  withdrawWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdWithdrawPost: api.withdraw,
  rejectWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRejectPost: api.reject,
  approveWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdApprovePost: api.approve,
  rebaseWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRebasePost: api.rebase,
  getGetWbsAuthorityApiV1ProjectsProjectIdWbsGovernanceAuthorityGetQueryKey: (projectId: string) => [
    "wbs-authority",
    projectId,
  ],
}));

vi.mock("@/lib/api/generated/wbs-proposals/wbs-proposals", () => ({
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost: api.proposalPreview,
  createWbsFromDeterministicProposalApiV1ProjectsProjectIdWbsProposalsCandidatesPost: api.proposalCreate,
}));

const digest = `sha256:${"a".repeat(64)}`;

const draft = {
  id: "change-draft",
  status: "DRAFT",
  revision: 3,
  title: "Candidate scope",
  submitted_digest: null,
};

const submitted = {
  ...draft,
  id: "change-submitted",
  status: "SUBMITTED",
  revision: 4,
  submitted_revision: 4,
  submitted_digest: digest,
  title: "Submitted scope",
};

function detailFor(changeSet: typeof draft | typeof submitted) {
  return {
    ...changeSet,
    origin: "manual",
    entry_mode: "CHANGE_BASELINE",
    base_baseline_id: "baseline-1",
    description: null,
    submitted_at: changeSet.status === "SUBMITTED" ? "2026-12-03T10:00:00Z" : null,
    submitted_revision: changeSet.status === "SUBMITTED" ? 4 : null,
    decided_at: null,
    decision_reason: null,
    created_at: "2026-12-03T10:00:00Z",
    updated_at: "2026-12-03T10:00:00Z",
    profile_refs: [],
    evidence_refs: [],
    current_digest: digest,
    nodes: [
      {
        node_id: "node-root",
        parent_id: null,
        sort_order: 1,
        code: "1",
        name: "Candidate root",
        control_level: "none",
        decomposition_kind: null,
        dictionary: null,
        origin_kind: "existing",
      },
    ],
    lineage: [],
  };
}

const legacyTree: GovernedWBSLegacyNode[] = [
  { id: "legacy-parent", code: "L", name: "Legacy parent", parentId: null, position: 1 },
  { id: "legacy-child", code: "L.1", name: "Legacy child", parentId: "legacy-parent", position: 1 },
  { id: "legacy-grandchild", code: "L.1.1", name: "Legacy grandchild", parentId: "legacy-child", position: 1 },
];
const emptyFirstBaseline = { ...detailFor(draft), base_baseline_id: null, nodes: [] };
const serverParent = {
  ...detailFor(draft).nodes[0],
  node_id: "legacy-parent", code: "L", name: "Server candidate parent", origin_kind: "adopted_legacy",
};
const serverChild = {
  ...serverParent,
  node_id: "legacy-child", parent_id: "legacy-parent", code: "L.1", name: "Server candidate child",
};

function renderPanel(legacyNodes: GovernedWBSLegacyNode[] = []) {
  return renderWithProviders(
    <GovernedWBSChangeSetsPanel projectId="project-a" legacyNodes={legacyNodes} />,
  );
}

describe("GovernedWBSChangeSetsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.data = { user: { id: "user-a", role: "user", is_active: true } };
    authState.isLoading = false;
    authState.isError = false;
    sessionState.orgId = "org-a";
    sessionState.userId = "user-a";
    sessionState.isLoaded = true;
    api.list.mockResolvedValue([draft]);
    api.detail.mockResolvedValue(detailFor(draft));
    api.create.mockResolvedValue(draft);
    api.command.mockResolvedValue({ revision: 4, node_ids: ["node-new"] });
    api.submit.mockResolvedValue({ submitted_digest: digest });
    api.approve.mockResolvedValue({ snapshot_enqueued: false });
    api.reject.mockResolvedValue({ status: "REJECTED" });
    api.reopen.mockResolvedValue({ status: "DRAFT" });
    api.withdraw.mockResolvedValue({ status: "WITHDRAWN" });
    api.rebase.mockResolvedValue(draft);
  });

  it("explains the imported, approved-source and manual origins on the editable draft", async () => {
    const combined = detailFor(draft);
    const root = combined.nodes[0];
    api.detail.mockResolvedValue({ ...combined, nodes: [
      { ...root, sources: [{ kind: "import", locator: "row:2" }] },
      { ...root, node_id: "node-proposed", name: "Montaje de acero", sources: [{ kind: "schedule", locator: "Cronograma!2" }] },
      { ...root, node_id: "node-manual", name: "Revisión manual", sources: [{ kind: "manual" }] },
    ] });
    renderPanel();
    expect(await screen.findByText("Fila importada: Fila 2")).toBeInTheDocument();
    expect(screen.getByText("Cronograma aprobado: Cronograma!2")).toBeInTheDocument();
    expect(screen.getByText("Añadido manualmente")).toBeInTheDocument();
    expect(api.approve).not.toHaveBeenCalled();
  });

  it("selects an explicitly created proposal draft without submitting or approving it", async () => {
    const selected = { ...draft, id: "proposal-draft", title: "Propuesta inicial · EPC" };
    api.proposalPreview.mockResolvedValue({ digest, proposal: { provider: "deterministic", profile: "epc", nodes: [
      { ref: "parent", name: "Obra y montaje", rationale: "Grupo sintético", work_package: false, origins: [] },
      { ref: "leaf", parent_ref: "parent", name: "Montaje de estructura", rationale: "Alcance sintético", work_package: true,
        origins: [{ family: "schedule", document_id: "schedule-1", revision_id: "schedule-v1", locator: "Cronograma!2" }] },
    ] } });
    api.proposalCreate.mockImplementation(async () => {
      api.list.mockResolvedValue([draft, selected]);
      api.detail.mockResolvedValue(detailFor(selected));
      return { change_set_id: selected.id, revision: 2, status: "DRAFT" };
    });
    renderPanel();
    fireEvent.change(await screen.findByLabelText("Tipo de proyecto"), { target: { value: "epc" } });
    fireEvent.click(screen.getByRole("button", { name: "Generar propuesta" }));
    await screen.findByText("Montaje de estructura");
    expect(api.proposalCreate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Crear borrador para editar" }));
    await screen.findByText("Borrador creado para editar. La WBS aprobada no ha cambiado.");
    await waitFor(() => expect(api.detail).toHaveBeenCalledWith("project-a", selected.id));
    expect(api.proposalCreate).toHaveBeenCalledWith("project-a", { profile: "epc", title: selected.title, expected_digest: digest });
    expect(api.submit).not.toHaveBeenCalled();
    expect(api.approve).not.toHaveBeenCalled();
  });

  it("creates a session-authored draft and edits only its separate candidate with a CAS revision", async () => {
    renderPanel();

    await screen.findByTestId("governed-wbs-candidate-tree");
    expect(screen.getByTestId("governed-wbs-candidate-tree")).toHaveTextContent("Candidate root");
    expect(screen.getByText(/candidate only — not the approved baseline/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("New change set title"), {
      target: { value: "Scope correction" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create draft" }));
    await waitFor(() =>
      expect(api.create).toHaveBeenCalledWith("project-a", { title: "Scope correction" }),
    );
    expect(api.create.mock.calls[0][1]).not.toHaveProperty("actor");
    await screen.findByText(/draft created/i);

    fireEvent.change(screen.getByLabelText("Candidate node code"), { target: { value: "1.1" } });
    fireEvent.change(screen.getByLabelText("Candidate node name"), { target: { value: "Pile cap" } });
    fireEvent.click(screen.getByRole("button", { name: "Add candidate node" }));

    await waitFor(() =>
      expect(api.command).toHaveBeenCalledWith("project-a", "change-draft", {
        expected_revision: 3,
        command: {
          type: "ADD_NODE",
          node: { code: "1.1", name: "Pile cap" },
          parent_id: null,
        },
      }),
    );
    expect(api.command.mock.calls[0][2]).not.toHaveProperty("actor");
    await screen.findByText(/Revision 4/);

    fireEvent.change(screen.getByLabelText("Candidate node code"), { target: { value: "1.2" } });
    fireEvent.change(screen.getByLabelText("Candidate node name"), { target: { value: "Pile cap two" } });
    fireEvent.click(screen.getByRole("button", { name: "Add candidate node" }));
    await waitFor(() =>
      expect(api.command).toHaveBeenLastCalledWith("project-a", "change-draft", {
        expected_revision: 4,
        command: {
          type: "ADD_NODE",
          node: { code: "1.2", name: "Pile cap two" },
          parent_id: null,
        },
      }),
    );
  });

  it("shows submitted digest review only to an active admin and sends the exact reviewed revision and digest", async () => {
    authState.data = { user: { id: "admin-a", role: "admin", is_active: true } };
    api.list.mockResolvedValue([submitted]);
    api.detail.mockResolvedValue(detailFor(submitted));
    renderPanel();

    await screen.findByTestId("governed-wbs-decision-panel");
    fireEvent.click(screen.getByRole("button", { name: "Approve submitted change set" }));

    await waitFor(() =>
      expect(api.approve).toHaveBeenCalledWith("project-a", "change-submitted", {
        expected_revision: 4,
        expected_digest: digest,
      }),
    );
    await screen.findByText(/snapshot pending/i);
  });

  it("keeps viewer and inactive sessions read-only from auth/me rather than Clerk metadata", async () => {
    authState.data = { user: { id: "viewer-a", role: "viewer", is_active: true } };
    renderPanel();
    await screen.findByTestId("governed-wbs-candidate-tree");
    expect(screen.queryByRole("button", { name: "Create draft" })).not.toBeInTheDocument();
    expect(screen.getByText(/read-only from the active session role/i)).toBeInTheDocument();
  });

  it("does not retry a 409 and requires refresh and review", async () => {
    api.command.mockRejectedValueOnce({ response: { status: 409 } });
    renderPanel();
    await screen.findByTestId("governed-wbs-candidate-tree");
    fireEvent.change(screen.getByLabelText("Candidate node code"), { target: { value: "1.1" } });
    fireEvent.change(screen.getByLabelText("Candidate node name"), { target: { value: "Pile cap" } });
    fireEvent.click(screen.getByRole("button", { name: "Add candidate node" }));

    await screen.findByText(/changed on the server/i);
    expect(api.command).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Refresh and review" })).toBeInTheDocument();
  });

  it("offers explicit per-node legacy adoption only for a first-baseline candidate", async () => {
    api.detail.mockResolvedValue({ ...detailFor(draft), base_baseline_id: null });
    renderPanel([{ id: "legacy-node", code: "L.1", name: "Existing legacy work", parentId: null, position: 1 }]);

    await screen.findByTestId("governed-wbs-legacy-adoption");
    expect(screen.getByRole("option", { name: "L.1 — Existing legacy work" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Existing legacy WBS node to adopt"), {
      target: { value: "legacy-node" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Adopt selected legacy node" }));
    await waitFor(() =>
      expect(api.command).toHaveBeenCalledWith("project-a", "change-draft", {
        expected_revision: 3,
        command: {
          type: "ADOPT_LEGACY_NODE",
          legacy_node_id: "legacy-node",
          parent_id: null,
        },
      }),
    );
    expect(screen.getByText(/nothing live changes now/i)).toBeInTheDocument();
  });

  it("keys governed cache state by organization, session user, and project", () => {
    expect(governedWbsChangeSetsQueryKey("org-a", "user-a", "project-a")).not.toEqual(
      governedWbsChangeSetsQueryKey("org-b", "user-a", "project-a"),
    );
    expect(governedWbsChangeSetsQueryKey("org-a", "user-a", "project-a")).not.toEqual(
      governedWbsChangeSetsQueryKey("org-a", "user-b", "project-a"),
    );
  });

  it("does not mislabel an unclassified 403 as a separation-of-duties error", async () => {
    authState.data = { user: { id: "admin-a", role: "admin", is_active: true } };
    api.list.mockResolvedValue([submitted]);
    api.detail.mockResolvedValue(detailFor(submitted));
    api.approve.mockRejectedValueOnce({ response: { status: 403, data: { detail: "tenant policy denied" } } });
    renderPanel();

    await screen.findByTestId("governed-wbs-decision-panel");
    fireEvent.click(screen.getByRole("button", { name: "Approve submitted change set" }));
    await screen.findByText(/denied by the current server authority/i);
    expect(screen.queryByText(/different administrator must decide/i)).not.toBeInTheDocument();
  });

  it("discards a delayed command result after the organization or session user changes", async () => {
    let resolveCommand: ((value: { revision: number; node_ids: string[] }) => void) | undefined;
    api.command.mockImplementationOnce(() => new Promise((resolve) => {
      resolveCommand = resolve;
    }));
    const view = renderPanel();
    await screen.findByTestId("governed-wbs-candidate-tree");
    fireEvent.change(screen.getByLabelText("Candidate node code"), { target: { value: "1.1" } });
    fireEvent.change(screen.getByLabelText("Candidate node name"), { target: { value: "Late node" } });
    fireEvent.click(screen.getByRole("button", { name: "Add candidate node" }));
    await waitFor(() => expect(api.command).toHaveBeenCalledTimes(1));

    sessionState.orgId = "org-b";
    sessionState.userId = "user-b";
    authState.data = { user: { id: "user-b", role: "user", is_active: true } };
    view.rerender(<GovernedWBSChangeSetsPanel projectId="project-a" />);
    resolveCommand?.({ revision: 4, node_ids: ["late-node"] });

    await screen.findByTestId("governed-wbs-candidate-tree");
    expect(screen.getByTestId("governed-wbs-candidate-tree")).toHaveTextContent("Revision 3");
    expect(screen.queryByText(/candidate node added/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add candidate node" })).not.toBeDisabled();
  });

  it("never imports legacy nodes automatically when a first-baseline draft is created", async () => {
    api.detail.mockResolvedValue(emptyFirstBaseline);
    renderPanel(legacyTree);
    await screen.findByTestId("governed-wbs-legacy-adoption");

    fireEvent.change(screen.getByLabelText("New change set title"), {
      target: { value: "First baseline" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create draft" }));
    await screen.findByText(/draft created/i);

    expect(api.command).not.toHaveBeenCalled();
    expect(api.submit).not.toHaveBeenCalled();
    expect(api.approve).not.toHaveBeenCalled();
    expect(screen.getByText(/submit records proposed retirements/i)).toHaveTextContent(
      /will be retired only if an administrator approves the first baseline/i,
    );
  });

  it("adopts the existing structure only on request and shows the server candidate without submitting it", async () => {
    api.detail.mockResolvedValue(emptyFirstBaseline);
    renderPanel(legacyTree.slice(0, 2));
    await screen.findByTestId("governed-wbs-legacy-adoption");
    expect(api.command).not.toHaveBeenCalled();
    api.command
      .mockResolvedValueOnce({ revision: 8, node_ids: ["legacy-parent"] })
      .mockResolvedValueOnce({ revision: 21, node_ids: ["legacy-child"] });
    api.detail.mockResolvedValue({
      ...emptyFirstBaseline, revision: 21, nodes: [serverParent, serverChild],
    });

    fireEvent.click(screen.getByRole("button", { name: "Adopt existing legacy structure" }));

    await waitFor(() => expect(screen.getByTestId("governed-wbs-candidate-tree")).toHaveTextContent("Revision 21"));
    expect(api.command.mock.calls.map((call) => call[2])).toEqual([
      {
        expected_revision: 3,
        command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: "legacy-parent", parent_id: null, position: 1 },
      },
      {
        expected_revision: 8,
        command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: "legacy-child", parent_id: "legacy-parent", position: 1 },
      },
    ]);
    expect(within(screen.getByTestId("governed-wbs-candidate-tree")).getByText(/server candidate child/i)).toBeInTheDocument();
    expect(screen.getByText(/candidate only — not the approved baseline/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Adopt existing legacy structure" })).toBeDisabled();
    expect(api.submit).not.toHaveBeenCalled();
    expect(api.approve).not.toHaveBeenCalled();
  });

  it.each([409, 500])("refreshes the real partial candidate after adoption stops on %s", async (status) => {
    api.detail.mockResolvedValue(emptyFirstBaseline);
    renderPanel(legacyTree);
    await screen.findByTestId("governed-wbs-legacy-adoption");
    api.command
      .mockResolvedValueOnce({ revision: 8, node_ids: ["legacy-parent"] })
      .mockRejectedValueOnce({ response: { status } });
    api.detail.mockResolvedValue({
      ...emptyFirstBaseline, revision: 8, nodes: [serverParent],
    });

    fireEvent.click(screen.getByRole("button", { name: "Adopt existing legacy structure" }));

    await screen.findByText(/any nodes accepted by the server remain in the candidate/i);
    const candidate = screen.getByTestId("governed-wbs-candidate-tree");
    expect(candidate).toHaveTextContent("Revision 8");
    expect(candidate).toHaveTextContent("Server candidate parent");
    expect(candidate).not.toHaveTextContent("Server candidate child");
    expect(api.command).toHaveBeenCalledTimes(2);
    expect(api.command.mock.calls[1][2].expected_revision).toBe(8);
    expect(api.detail).toHaveBeenCalledTimes(2);
    expect(api.submit).not.toHaveBeenCalled();
    expect(api.approve).not.toHaveBeenCalled();
  });

  it.each(["organization", "user", "project", "unmount"] as const)(
    "stops deferred adoption when the %s context ends without processing its old result",
    async (change) => {
      let finish!: (result: { revision: number; node_ids: string[] }) => void;
      const response = new Promise<{ revision: number; node_ids: string[] }>((resolve) => {
        finish = resolve;
      });
      api.command.mockReturnValueOnce(response);
      api.detail.mockResolvedValue(emptyFirstBaseline);
      const queryClient = createTestQueryClient();
      const invalidate = vi.spyOn(queryClient, "invalidateQueries");
      const view = renderWithProviders(
        <GovernedWBSChangeSetsPanel projectId="project-a" legacyNodes={legacyTree} />,
        { wrapper: createTestWrapper({ queryClient }) },
      );
      await screen.findByTestId("governed-wbs-legacy-adoption");
      fireEvent.click(screen.getByRole("button", { name: "Adopt existing legacy structure" }));
      await waitFor(() => expect(api.command).toHaveBeenCalledTimes(1));

      if (change === "unmount") {
        view.unmount();
      } else {
        if (change === "organization") sessionState.orgId = "org-b";
        if (change === "user") {
          sessionState.userId = "user-b";
          authState.data = { user: { id: "user-b", role: "user", is_active: true } };
        }
        api.detail.mockResolvedValue({ ...emptyFirstBaseline, revision: 30 });
        view.rerender(
          <GovernedWBSChangeSetsPanel
            projectId={change === "project" ? "project-b" : "project-a"}
            legacyNodes={legacyTree}
          />,
        );
      }
      await act(async () => {
        finish({ revision: 99, node_ids: ["legacy-parent"] });
        await response;
      });

      expect(api.command).toHaveBeenCalledTimes(1);
      expect(invalidate).not.toHaveBeenCalled();
      expect(api.submit).not.toHaveBeenCalled();
      expect(api.approve).not.toHaveBeenCalled();
      if (change !== "unmount") {
        await waitFor(() => expect(screen.getByTestId("governed-wbs-candidate-tree")).toHaveTextContent("Revision 30"));
        expect(screen.queryByText(/legacy structure adopted into this candidate only/i)).not.toBeInTheDocument();
      }
    },
  );

  it("discards a deferred approval response after unmount before invalidation or success callbacks", async () => {
    let finish!: (result: { snapshot_enqueued: boolean }) => void;
    const response = new Promise<{ snapshot_enqueued: boolean }>((resolve) => {
      finish = resolve;
    });
    authState.data = { user: { id: "admin-a", role: "admin", is_active: true } };
    api.list.mockResolvedValue([submitted]);
    api.detail.mockResolvedValue(detailFor(submitted));
    api.approve.mockReturnValueOnce(response);
    const queryClient = createTestQueryClient();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const view = renderWithProviders(
      <GovernedWBSChangeSetsPanel projectId="project-a" />,
      { wrapper: createTestWrapper({ queryClient }) },
    );
    await screen.findByTestId("governed-wbs-decision-panel");
    fireEvent.click(screen.getByRole("button", { name: "Approve submitted change set" }));
    await waitFor(() => expect(api.approve).toHaveBeenCalledTimes(1));

    view.unmount();
    await act(async () => {
      finish({ snapshot_enqueued: false });
      await response;
    });

    expect(invalidate).not.toHaveBeenCalled();
    expect(api.approve).toHaveBeenCalledTimes(1);
  });
});

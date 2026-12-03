import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import {
  GovernedWBSChangeSetsPanel,
  governedWbsChangeSetsQueryKey,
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

function renderPanel(legacyNodes: Array<{ id: string; code: string; name: string }> = []) {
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
    renderPanel([{ id: "legacy-node", code: "L.1", name: "Existing legacy work" }]);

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
});

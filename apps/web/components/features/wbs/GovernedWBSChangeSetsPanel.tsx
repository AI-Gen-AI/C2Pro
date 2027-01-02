/**
 * Governed WBS change sets are candidates, never a second canonical tree.
 * All writes derive the actor from the authenticated API session; the browser
 * only supplies the typed command and the concurrency material the API needs.
 */
"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useGetMeApiV1AuthMeGet } from "@/lib/api/generated/authentication/authentication";
import {
  approveWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdApprovePost,
  createWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsPost,
  executeWbsChangeSetCommandApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdCommandsPost,
  getGetWbsAuthorityApiV1ProjectsProjectIdWbsGovernanceAuthorityGetQueryKey,
  getWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdGet,
  listWbsChangeSetsApiV1ProjectsProjectIdWbsGovernanceChangeSetsGet,
  rebaseWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRebasePost,
  rejectWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRejectPost,
  reopenWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdReopenPost,
  submitWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdSubmitPost,
  withdrawWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdWithdrawPost,
} from "@/lib/api/generated/wbs-governance/wbs-governance";
import { getGetProjectWbsApiV1ProjectsProjectIdWbsGetQueryKey } from "@/lib/api/generated/projects/projects";
import type {
  MeResponse,
  WBSApplyResponse,
  WBSChangeSetCommandRequest,
  WBSChangeSetDetailResponse,
  WBSChangeSetRevisionResponse,
  WBSChangeSetSummary,
} from "@/lib/api/generated/models";
import { canonicalBaselinesQueryKey } from "./CanonicalWBSBaselinePanel";
import { WBSProposalEntry } from "./WBSProposalEntry";
import { WBSImportEntry } from "./WBSImportEntry";
import { describeSourceRef } from "./wbsImportMessages";
import { LegacyWBSAdoptionControls } from "./LegacyWBSAdoptionControls";
import { adoptLegacyStructure, type GovernedWBSLegacyNode } from "./legacyWbsAdoption";

export type { GovernedWBSLegacyNode } from "./legacyWbsAdoption";

type SessionUser = Pick<MeResponse["user"], "role" | "is_active">;

type OperationState = {
  kind: "success" | "error" | "conflict";
  message: string;
};

export function governedWbsChangeSetsQueryKey(
  orgId: string | null | undefined,
  userId: string | null | undefined,
  projectId: string,
) {
  return ["governed-wbs-change-sets", orgId ?? null, userId ?? null, projectId] as const;
}

function detailQueryKey(
  orgId: string | null | undefined,
  userId: string | null | undefined,
  projectId: string,
  changeSetId: string,
) {
  return ["governed-wbs-change-set", orgId ?? null, userId ?? null, projectId, changeSetId] as const;
}

function currentSessionUser(data: unknown): SessionUser | null {
  if (!data || typeof data !== "object") return null;
  const envelope = data as { user?: unknown; data?: { user?: unknown } };
  const rawUser = envelope.user ?? envelope.data?.user;
  if (!rawUser || typeof rawUser !== "object") return null;
  const user = rawUser as { role?: unknown; is_active?: unknown };
  if (typeof user.role !== "string" || typeof user.is_active !== "boolean") return null;
  return { role: user.role as SessionUser["role"], is_active: user.is_active };
}

function responseStatus(error: unknown): number | null {
  if (!error || typeof error !== "object") return null;
  const response = (error as { response?: unknown }).response;
  if (!response || typeof response !== "object") return null;
  const status = (response as { status?: unknown }).status;
  return typeof status === "number" ? status : null;
}

function forbiddenMessage(error: unknown): string {
  const detail = error && typeof error === "object"
    ? (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
    : null;
  const text = typeof detail === "string" ? detail : "";
  if (/self.?approv|distinct approver|separation of duties/i.test(text)) {
    return "The server rejected self-approval; a different administrator must decide this submitted change set.";
  }
  return "This action was denied by the current server authority.";
}

function shortDigest(digest: string | null): string {
  return digest ? digest.replace(/^sha256:/, "").slice(0, 12) : "unavailable";
}

function candidateParentLabel(node: WBSChangeSetDetailResponse["nodes"][number]): string {
  return `${node.code ?? "(no code)"} — ${node.name}`;
}

const candidateSourceLabels = {
  import: "Fila importada",
  budget: "Presupuesto aprobado",
  schedule: "Cronograma aprobado",
  manual: "Añadido manualmente",
} as const;

export function GovernedWBSChangeSetsPanel({
  projectId,
  legacyNodes = [],
  allowInitialImport = false,
}: {
  projectId: string;
  legacyNodes?: GovernedWBSLegacyNode[];
  allowInitialImport?: boolean;
}) {
  const { orgId, userId, isLoaded } = useAuth();
  const queryClient = useQueryClient();
  const me = useGetMeApiV1AuthMeGet({
    query: {
      enabled: Boolean(isLoaded && userId),
      queryKey: ["auth-me", orgId ?? null, userId ?? null],
    },
  });
  const sessionUser = currentSessionUser(me.data);
  const hasCurrentSessionProfile = Boolean(
    isLoaded && userId && !me.isLoading && !me.isError && sessionUser,
  );
  const canAuthor = Boolean(
    hasCurrentSessionProfile && sessionUser?.is_active &&
      (sessionUser.role === "admin" || sessionUser.role === "user"),
  );
  const canDecide = Boolean(hasCurrentSessionProfile && sessionUser?.is_active && sessionUser.role === "admin");
  const scopeKey = `${orgId ?? "no-org"}:${userId ?? "no-user"}:${projectId}`;
  const listKey = governedWbsChangeSetsQueryKey(orgId, userId, projectId);

  const changeSets = useQuery({
    queryKey: listKey,
    queryFn: () => listWbsChangeSetsApiV1ProjectsProjectIdWbsGovernanceChangeSetsGet(projectId),
    enabled: Boolean(isLoaded && userId && projectId),
    staleTime: 0,
  });
  const [selectedChangeSetId, setSelectedChangeSetId] = useState<string | null>(null);
  const detail = useQuery({
    queryKey: selectedChangeSetId
      ? detailQueryKey(orgId, userId, projectId, selectedChangeSetId)
      : ["governed-wbs-change-set", orgId ?? null, userId ?? null, projectId, null],
    queryFn: () => getWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdGet(
      projectId,
      selectedChangeSetId!,
    ),
    enabled: Boolean(isLoaded && userId && projectId && selectedChangeSetId),
    staleTime: 0,
  });

  const [title, setTitle] = useState("");
  const [nodeCode, setNodeCode] = useState("");
  const [nodeName, setNodeName] = useState("");
  const [parentId, setParentId] = useState("");
  const [legacyNodeId, setLegacyNodeId] = useState("");
  const [selectedNodeId, setSelectedNodeId] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [knownRevision, setKnownRevision] = useState<number | null>(null);
  const [submittedMaterial, setSubmittedMaterial] = useState<{
    changeSetId: string;
    revision: number;
    digest: string;
  } | null>(null);
  const [snapshotPending, setSnapshotPending] = useState(false);
  const [operation, setOperation] = useState<OperationState | null>(null);
  const [busy, setBusy] = useState(false);
  const activeOperationId = useRef<number | null>(null);
  const nextOperationId = useRef(0);
  const contextGeneration = useRef(0);

  useEffect(() => {
    contextGeneration.current += 1;
    activeOperationId.current = null;
    setBusy(false);
    setSelectedChangeSetId(null);
    setTitle("");
    setNodeCode("");
    setNodeName("");
    setParentId("");
    setLegacyNodeId("");
    setSelectedNodeId("");
    setRejectReason("");
    setKnownRevision(null);
    setSubmittedMaterial(null);
    setSnapshotPending(false);
    setOperation(null);
    return () => {
      contextGeneration.current += 1;
      activeOperationId.current = null;
    };
  }, [scopeKey]);

  useEffect(() => {
    const available = changeSets.data ?? [];
    setSelectedChangeSetId((current) => {
      if (current && available.some((changeSet) => changeSet.id === current)) return current;
      return available[0]?.id ?? null;
    });
  }, [changeSets.data]);

  const selected = detail.data;
  useEffect(() => {
    setKnownRevision(null);
    setSubmittedMaterial(null);
    setSnapshotPending(false);
  }, [selectedChangeSetId]);
  useEffect(() => {
    if (selected && (knownRevision === null || selected.revision >= knownRevision)) {
      setKnownRevision(selected.revision);
    }
  }, [knownRevision, selected]);
  const selectedNode = useMemo(
    () => selected?.nodes.find((node) => node.node_id === selectedNodeId) ?? null,
    [selected?.nodes, selectedNodeId],
  );
  const isDraft = selected?.status === "DRAFT";
  const isSubmitted = selected?.status === "SUBMITTED";
  const isStale = selected?.status === "STALE";
  const writableDraft = Boolean(canAuthor && isDraft && selected && !busy);
  const currentRevision = knownRevision ?? selected?.revision ?? null;
  const reviewedSubmission = submittedMaterial?.changeSetId === selected?.id
    ? submittedMaterial
    : selected?.submitted_revision && selected.submitted_digest
      ? {
          changeSetId: selected.id,
          revision: selected.submitted_revision,
          digest: selected.submitted_digest,
        }
      : null;

  async function invalidateGovernedState() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: listKey }),
      selectedChangeSetId
        ? queryClient.invalidateQueries({
            queryKey: detailQueryKey(orgId, userId, projectId, selectedChangeSetId),
          })
        : Promise.resolve(),
      queryClient.invalidateQueries({
        queryKey: getGetProjectWbsApiV1ProjectsProjectIdWbsGetQueryKey(projectId),
      }),
      queryClient.invalidateQueries({
        queryKey: getGetWbsAuthorityApiV1ProjectsProjectIdWbsGovernanceAuthorityGetQueryKey(projectId),
      }),
      queryClient.invalidateQueries({
        queryKey: canonicalBaselinesQueryKey(orgId, userId, projectId),
      }),
    ]);
  }

  async function runOperation<T>(
    successMessage: string,
    request: (isCurrentOwner: () => boolean) => Promise<T>,
    afterSuccess?: (result: T) => OperationState | void,
    refreshOnError = false,
  ) {
    if (activeOperationId.current !== null) return;
    const operationId = ++nextOperationId.current;
    const operationGeneration = contextGeneration.current;
    const isCurrentOwner = () =>
      activeOperationId.current === operationId && contextGeneration.current === operationGeneration;
    activeOperationId.current = operationId;
    setBusy(true);
    setOperation(null);
    try {
      const result = await request(isCurrentOwner);
      if (!isCurrentOwner()) return;
      await invalidateGovernedState();
      if (!isCurrentOwner()) return;
      setOperation(afterSuccess?.(result) ?? { kind: "success", message: successMessage });
    } catch (error) {
      if (!isCurrentOwner()) return;
      if (refreshOnError) {
        await Promise.allSettled([invalidateGovernedState()]);
        if (!isCurrentOwner()) return;
      }
      const partialMessage = refreshOnError
        ? " Any nodes accepted by the server remain in the candidate. Review it before continuing."
        : "";
      if (responseStatus(error) === 409) {
        setOperation({
          kind: "conflict",
          message: "This change set changed on the server. Refresh and review it; no action was retried." + partialMessage,
        });
      } else {
        setOperation({
          kind: "error",
          message: (responseStatus(error) === 403
            ? forbiddenMessage(error)
            : "The governed WBS action did not complete. Review the current change set before trying again.") + partialMessage,
        });
      }
    } finally {
      if (activeOperationId.current === operationId) {
        activeOperationId.current = null;
        if (contextGeneration.current === operationGeneration) setBusy(false);
      }
    }
  }

  function chooseNode(nodeId: string) {
    const node = selected?.nodes.find((candidate) => candidate.node_id === nodeId);
    if (!node) return;
    setSelectedNodeId(node.node_id);
    setNodeCode(node.code ?? "");
    setNodeName(node.name);
    setParentId(node.parent_id ?? "");
  }

  function executeCommand(command: WBSChangeSetCommandRequest["command"], successMessage: string) {
    if (!selected || !writableDraft || currentRevision === null) return;
    void runOperation(
      successMessage,
      () => executeWbsChangeSetCommandApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdCommandsPost(
        projectId,
        selected.id,
        { expected_revision: currentRevision, command },
      ),
      (result) => setKnownRevision(result.revision),
    );
  }

  function adoptExistingLegacyStructure() {
    if (!selected || !writableDraft || selected.base_baseline_id !== null || currentRevision === null) return;
    void runOperation(
      "Legacy structure adopted into this candidate only. Review it before submitting for human approval.",
      (isCurrent) => adoptLegacyStructure({
        legacyNodes,
        candidateNodeIds: selected.nodes.map((node) => node.node_id),
        revision: currentRevision,
        isCurrent,
        execute: (request) =>
          executeWbsChangeSetCommandApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdCommandsPost(
            projectId, selected.id, request,
          ),
      }),
      (result) => { if (result) setKnownRevision(result.revision); },
      true,
    );
  }

  function createDraft() {
    const trimmedTitle = title.trim();
    if (!canAuthor || !trimmedTitle || busy) return;
    void runOperation(
      "Draft created. It is a candidate, not an approved baseline.",
      () => createWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsPost(projectId, { title: trimmedTitle }),
      (created) => {
        setTitle("");
        setSelectedChangeSetId(created.id);
      },
    );
  }

  function addNode() {
    const code = nodeCode.trim();
    const name = nodeName.trim();
    if (!code || !name) {
      setOperation({ kind: "error", message: "Candidate node code and name are both required." });
      return;
    }
    executeCommand(
      { type: "ADD_NODE", node: { code, name }, parent_id: parentId || null },
      "Candidate node added. It remains outside the canonical baseline until approved.",
    );
  }

  function updateNode() {
    if (!selectedNode || !nodeName.trim()) return;
    executeCommand(
      { type: "UPDATE_NODE", node_id: selectedNode.node_id, name: nodeName.trim() },
      "Candidate node name updated.",
    );
  }

  function recodeNode() {
    if (!selectedNode || !nodeCode.trim()) return;
    executeCommand(
      { type: "RECODE_NODE", node_id: selectedNode.node_id, code: nodeCode.trim() },
      "Candidate node code updated.",
    );
  }

  function moveNode() {
    if (!selectedNode) return;
    executeCommand(
      { type: "MOVE_NODE", node_id: selectedNode.node_id, parent_id: parentId || null },
      "Candidate node parent updated.",
    );
  }

  function removeNode() {
    if (!selectedNode) return;
    executeCommand(
      { type: "REMOVE_NODE", node_id: selectedNode.node_id },
      "Candidate node removed.",
    );
  }

  function submitDraft() {
    if (!selected || !writableDraft || currentRevision === null) return;
    void runOperation(
      "Change set submitted for explicit human review.",
      () => submitWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdSubmitPost(
        projectId,
        selected.id,
        { expected_revision: currentRevision },
      ),
      (result) => setSubmittedMaterial({
        changeSetId: result.change_set_id,
        revision: result.submitted_revision,
        digest: result.submitted_digest,
      }),
    );
  }

  function decide(action: "approve" | "reject") {
    if (!selected || !canDecide || !isSubmitted || busy) return;
    if (!reviewedSubmission) {
      setOperation({
        kind: "error",
        message: "Submitted revision or digest is unavailable; this change set cannot be decided safely.",
      });
      return;
    }
    if (action === "reject" && !rejectReason.trim()) {
      setOperation({ kind: "error", message: "A rejection reason is required." });
      return;
    }
    void runOperation<WBSApplyResponse | WBSChangeSetRevisionResponse>(
      action === "approve" ? "Approved and applied." : "Change set rejected with the recorded reason.",
      () => action === "approve"
        ? approveWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdApprovePost(
            projectId,
            selected.id,
            {
              expected_revision: reviewedSubmission.revision,
              expected_digest: reviewedSubmission.digest,
            },
          )
        : rejectWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRejectPost(
            projectId,
            selected.id,
            {
              expected_revision: reviewedSubmission.revision,
              expected_digest: reviewedSubmission.digest,
              reason: rejectReason.trim(),
            },
          ),
      (result) => {
        if (action === "approve" && "snapshot_enqueued" in result) {
          setSnapshotPending(result.snapshot_enqueued === false);
        }
      },
    );
  }

  function refreshAndReview() {
    setOperation(null);
    void invalidateGovernedState();
  }

  const profileUnavailable = !hasCurrentSessionProfile;
  const readOnlyMessage = profileUnavailable
    ? "Governed WBS actions are unavailable until the active session role is verified."
    : "Governed WBS is read-only from the active session role.";

  return (
    <Card data-testid="governed-wbs-change-sets-panel">
      <CardHeader>
        <CardTitle>Governed WBS change sets</CardTitle>
        <p className="text-sm text-muted-foreground">
          Candidate edits are reviewed separately from the approved canonical baseline. WBS never grants cost or date authority.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {!canAuthor ? <p data-testid="governed-wbs-read-only">{readOnlyMessage}</p> : null}
        {operation ? (
          <div
            role="status"
            data-testid="governed-wbs-operation-status"
            className={operation.kind === "error" || operation.kind === "conflict" ? "text-destructive" : "text-muted-foreground"}
          >
            {operation.message}
            {operation.kind === "conflict" ? (
              <Button className="ml-2" type="button" variant="outline" size="sm" onClick={refreshAndReview}>
                Refresh and review
              </Button>
            ) : null}
          </div>
        ) : null}
        {busy ? <p role="status">Applying the requested WBS action…</p> : null}
        {snapshotPending ? (
          <p role="status" data-testid="governed-wbs-snapshot-pending" className="text-muted-foreground">
            Baseline applied; project snapshot pending. Snapshot completion was not claimed.
          </p>
        ) : null}

        {canAuthor && allowInitialImport ? (
          <WBSImportEntry key={scopeKey} projectId={projectId} disabled={busy} onDraftCreated={(id) => {
            setSelectedChangeSetId(id);
            void invalidateGovernedState();
          }} />
        ) : null}

        {canAuthor ? (
          <div className="grid gap-2 rounded border p-3" data-testid="governed-wbs-create-draft">
            <Label htmlFor="governed-wbs-title">New change set title</Label>
            <div className="flex flex-wrap gap-2">
              <Input
                id="governed-wbs-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="Describe the proposed WBS change"
              />
              <Button type="button" onClick={createDraft} disabled={busy || !title.trim()}>
                Create draft
              </Button>
            </div>
          </div>
        ) : null}

        {canAuthor ? (
          <WBSProposalEntry key={scopeKey} projectId={projectId} disabled={busy} onDraftCreated={(id) => {
            setSelectedChangeSetId(id);
            setOperation({ kind: "success", message: "Borrador creado para editar. La WBS aprobada no ha cambiado." });
            void invalidateGovernedState();
          }} />
        ) : null}

        {changeSets.isLoading ? <p>Loading governed change sets…</p> : null}
        {changeSets.isError ? <p role="alert">Change sets could not be loaded.</p> : null}
        {(changeSets.data ?? []).length > 0 ? (
          <div className="flex flex-wrap gap-2" data-testid="governed-wbs-change-set-list">
            {(changeSets.data ?? []).map((changeSet: WBSChangeSetSummary) => (
              <Button
                key={changeSet.id}
                type="button"
                variant={changeSet.id === selectedChangeSetId ? "default" : "outline"}
                onClick={() => setSelectedChangeSetId(changeSet.id)}
                disabled={busy}
              >
                {changeSet.title} · {changeSet.status}
              </Button>
            ))}
          </div>
        ) : changeSets.isSuccess ? (
          <p className="text-sm text-muted-foreground">No governed WBS change sets are open.</p>
        ) : null}

        {detail.isLoading ? <p>Loading selected candidate…</p> : null}
        {detail.isError ? <p role="alert">The selected change set could not be verified.</p> : null}
        {selected ? (
          <section className="space-y-3" aria-label="Selected governed WBS change set">
            <div className="rounded border p-3" data-testid="governed-wbs-candidate-tree">
              <p className="font-medium">Candidate only — not the approved baseline</p>
              <p className="text-xs text-muted-foreground">
                Revision {currentRevision ?? selected.revision} · current digest {shortDigest(selected.current_digest)}
              </p>
              {selected.nodes.length === 0 ? (
                <p className="text-sm text-muted-foreground">This candidate has no nodes yet.</p>
              ) : (
                <ul className="mt-2 space-y-1">
                  {selected.nodes.map((node) => (
                    <li key={node.node_id}>
                      <Button
                        type="button"
                        variant={node.node_id === selectedNodeId ? "secondary" : "ghost"}
                        className="h-auto px-2 py-1 text-left"
                        disabled={!isDraft || !canAuthor || busy}
                        onClick={() => chooseNode(node.node_id)}
                        data-testid={`governed-wbs-candidate-node-${node.node_id}`}
                      >
                        {candidateParentLabel(node)}
                      </Button>
                      {node.sources?.length ? (
                        <ul aria-label="Origen del nodo" className="pl-2 text-xs text-muted-foreground">
                          {node.sources.map((source, index) => (
                            <li key={`${source.kind}:${source.locator}:${index}`} className="break-words">
                              {candidateSourceLabels[source.kind]}
                              {source.locator ? `: ${source.kind === "import" ? describeSourceRef(source.locator) ?? source.locator : source.locator}` : null}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {writableDraft ? (
              <div className="grid gap-3 rounded border p-3" data-testid="governed-wbs-command-form">
                <p className="text-sm text-muted-foreground">
                  Typed candidate commands use revision {currentRevision ?? selected.revision}; every edit is checked by the server.
                </p>
                <div className="grid gap-2 md:grid-cols-3">
                  <div className="grid gap-1">
                    <Label htmlFor="governed-wbs-node-code">Candidate node code</Label>
                    <Input id="governed-wbs-node-code" value={nodeCode} onChange={(event) => setNodeCode(event.target.value)} />
                  </div>
                  <div className="grid gap-1">
                    <Label htmlFor="governed-wbs-node-name">Candidate node name</Label>
                    <Input id="governed-wbs-node-name" value={nodeName} onChange={(event) => setNodeName(event.target.value)} />
                  </div>
                  <div className="grid gap-1">
                    <Label htmlFor="governed-wbs-parent">Candidate parent</Label>
                    <select
                      id="governed-wbs-parent"
                      aria-label="Candidate parent"
                      className="h-9 rounded-md border bg-background px-2 text-sm"
                      value={parentId}
                      onChange={(event) => setParentId(event.target.value)}
                    >
                      <option value="">Top-level candidate</option>
                      {selected.nodes
                        .filter((node) => node.node_id !== selectedNodeId)
                        .map((node) => (
                          <option key={node.node_id} value={node.node_id}>
                            {candidateParentLabel(node)}
                          </option>
                        ))}
                    </select>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" onClick={addNode}>Add candidate node</Button>
                  <Button type="button" variant="outline" onClick={updateNode} disabled={!selectedNode}>Update name</Button>
                  <Button type="button" variant="outline" onClick={recodeNode} disabled={!selectedNode}>Update code</Button>
                  <Button type="button" variant="outline" onClick={moveNode} disabled={!selectedNode}>Move node</Button>
                  <Button type="button" variant="destructive" onClick={removeNode} disabled={!selectedNode}>Remove node</Button>
                  <Button type="button" variant="secondary" onClick={submitDraft}>Submit for review</Button>
                </div>
                {selected.base_baseline_id === null ? (
                  <LegacyWBSAdoptionControls
                    legacyNodes={legacyNodes}
                    candidateNodeIds={selected.nodes.map((node) => node.node_id)}
                    selectedLegacyNodeId={legacyNodeId}
                    onSelect={setLegacyNodeId}
                    onAdoptStructure={adoptExistingLegacyStructure}
                    onAdoptNode={() => executeCommand(
                      { type: "ADOPT_LEGACY_NODE", legacy_node_id: legacyNodeId, parent_id: parentId || null },
                      "Legacy node adopted into this candidate only. It remains live and unchanged until approval.",
                    )}
                  />
                ) : null}
              </div>
            ) : null}

            {isSubmitted ? (
              <div className="grid gap-2 rounded border p-3" data-testid="governed-wbs-decision-panel">
                <p>
                  Submitted revision {reviewedSubmission?.revision ?? "unavailable"} · digest {shortDigest(reviewedSubmission?.digest ?? null)}
                </p>
                {canDecide ? (
                  <>
                    <p className="text-sm text-muted-foreground">
                      Approval and rejection are explicit administrator decisions. The server enforces separation of duties.
                    </p>
                    <Label htmlFor="governed-wbs-reject-reason">Rejection reason</Label>
                    <Textarea
                      id="governed-wbs-reject-reason"
                      value={rejectReason}
                      onChange={(event) => setRejectReason(event.target.value)}
                      placeholder="Required when rejecting"
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" onClick={() => decide("approve")} disabled={busy || !reviewedSubmission}>
                        Approve submitted change set
                      </Button>
                      <Button type="button" variant="destructive" onClick={() => decide("reject")} disabled={busy || !reviewedSubmission || !rejectReason.trim()}>
                        Reject submitted change set
                      </Button>
                    </div>
                  </>
                ) : (
                  <p className="text-sm text-muted-foreground">Only an active administrator may decide a submitted change set.</p>
                )}
              </div>
            ) : null}

            {canAuthor && !busy ? (
              <div className="flex flex-wrap gap-2">
                {isSubmitted ? (
                  <Button type="button" variant="outline" onClick={() => void runOperation("Change set reopened as a draft.", () => reopenWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdReopenPost(projectId, selected.id))}>
                    Reopen change set
                  </Button>
                ) : null}
                {(isDraft || isSubmitted) ? (
                  <Button type="button" variant="outline" onClick={() => void runOperation("Change set withdrawn.", () => withdrawWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdWithdrawPost(projectId, selected.id))}>
                    Withdraw change set
                  </Button>
                ) : null}
                {isStale ? (
                  <Button type="button" variant="outline" onClick={() => void runOperation("A new draft was rebased on the current baseline.", () => rebaseWbsChangeSetApiV1ProjectsProjectIdWbsGovernanceChangeSetsChangeSetIdRebasePost(projectId, selected.id), (rebased) => setSelectedChangeSetId(rebased.id))}>
                    Rebase as new draft
                  </Button>
                ) : null}
              </div>
            ) : null}
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}

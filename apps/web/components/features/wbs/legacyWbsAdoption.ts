import type {
  WBSChangeSetCommandRequest,
  WBSChangeSetCommandResponse,
} from "@/lib/api/generated/models";

export type GovernedWBSLegacyNode = {
  id: string;
  code: string;
  name: string;
  parentId: string | null;
  position: number;
};

function pendingNodes(
  legacyNodes: readonly GovernedWBSLegacyNode[],
  candidateNodeIds: readonly string[],
): GovernedWBSLegacyNode[] {
  const byId = new Map(legacyNodes.map((node) => [node.id, node]));
  const visited = new Set(candidateNodeIds);
  const visiting = new Set<string>();
  const ordered: GovernedWBSLegacyNode[] = [];

  function visit(node: GovernedWBSLegacyNode) {
    if (visited.has(node.id)) return;
    if (visiting.has(node.id)) throw new Error("The legacy hierarchy contains a cycle.");
    visiting.add(node.id);
    if (node.parentId && !visited.has(node.parentId)) {
      const parent = byId.get(node.parentId);
      if (!parent) throw new Error("A legacy parent is unavailable; refresh and review the tree.");
      visit(parent);
    }
    visiting.delete(node.id);
    visited.add(node.id);
    ordered.push(node);
  }

  legacyNodes.forEach(visit);
  return ordered;
}

/**
 * Each command commits independently. Only the server response advances CAS.
 * Cancellation stops the next command; it cannot undo an accepted command.
 */
export async function adoptLegacyStructure({
  legacyNodes,
  candidateNodeIds,
  revision,
  isCurrent,
  execute,
}: {
  legacyNodes: readonly GovernedWBSLegacyNode[];
  candidateNodeIds: readonly string[];
  revision: number;
  isCurrent: () => boolean;
  execute: (request: WBSChangeSetCommandRequest) => Promise<WBSChangeSetCommandResponse>;
}): Promise<{ revision: number } | null> {
  if (!isCurrent()) return null;
  const pending = pendingNodes(legacyNodes, candidateNodeIds);
  for (const node of pending) {
    if (!isCurrent()) return null;
    const response = await execute({
      expected_revision: revision,
      command: {
        type: "ADOPT_LEGACY_NODE",
        legacy_node_id: node.id,
        parent_id: node.parentId,
        position: node.position,
      },
    });
    if (!isCurrent()) return null;
    revision = response.revision;
  }
  return { revision };
}

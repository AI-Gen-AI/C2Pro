import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import type { GovernedWBSLegacyNode } from "./legacyWbsAdoption";

export function LegacyWBSAdoptionControls({
  legacyNodes,
  candidateNodeIds,
  selectedLegacyNodeId,
  onSelect,
  onAdoptNode,
  onAdoptStructure,
}: {
  legacyNodes: readonly GovernedWBSLegacyNode[];
  candidateNodeIds: readonly string[];
  selectedLegacyNodeId: string;
  onSelect: (id: string) => void;
  onAdoptNode: () => void;
  onAdoptStructure: () => void;
}) {
  const adopted = new Set(candidateNodeIds);
  const pendingCount = legacyNodes.filter((node) => !adopted.has(node.id)).length;

  return (
    <div className="grid gap-2 border-t pt-3" data-testid="governed-wbs-legacy-adoption">
      <p className="text-sm text-muted-foreground">
        {pendingCount} existing legacy nodes are not in this candidate. Adopt the
        existing structure to add missing nodes with their current hierarchy.
        Nodes already in the candidate are retained.
      </p>
      <Button
        type="button"
        variant="outline"
        disabled={pendingCount === 0}
        onClick={onAdoptStructure}
      >
        Adopt existing legacy structure
      </Button>
      <Label htmlFor="governed-wbs-legacy-node">Existing legacy WBS node to adopt</Label>
      <select
        id="governed-wbs-legacy-node"
        aria-label="Existing legacy WBS node to adopt"
        className="h-9 rounded-md border bg-background px-2 text-sm"
        value={selectedLegacyNodeId}
        onChange={(event) => onSelect(event.target.value)}
      >
        <option value="">Select an existing live WBS node</option>
        {legacyNodes.map((node) => (
          <option key={node.id} value={node.id} disabled={adopted.has(node.id)}>
            {node.code} — {node.name}
          </option>
        ))}
      </select>
      <Button
        type="button"
        variant="outline"
        disabled={!selectedLegacyNodeId || adopted.has(selectedLegacyNodeId)}
        onClick={onAdoptNode}
      >
        Adopt selected legacy node
      </Button>
      <p className="text-xs text-muted-foreground">
        Submit records proposed retirements for omitted legacy nodes. Those nodes
        will be retired only if an administrator approves the first baseline;
        nothing live changes now.
      </p>
    </div>
  );
}

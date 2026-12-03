import { describe, expect, it, vi } from "vitest";
import type {
  WBSChangeSetCommandRequest,
  WBSChangeSetCommandResponse,
} from "@/lib/api/generated/models";
import { adoptLegacyStructure, type GovernedWBSLegacyNode } from "./legacyWbsAdoption";

const parent: GovernedWBSLegacyNode = {
  id: "legacy-parent", code: "99", name: "Legacy parent", parentId: null, position: 1,
};
const child: GovernedWBSLegacyNode = {
  id: "legacy-child", code: "A", name: "Legacy child", parentId: parent.id, position: 1,
};
const grandchild: GovernedWBSLegacyNode = {
  id: "legacy-grandchild", code: "0", name: "Legacy grandchild", parentId: child.id, position: 1,
};
type Execute = (request: WBSChangeSetCommandRequest) => Promise<WBSChangeSetCommandResponse>;

describe("adoptLegacyStructure", () => {
  it("adopts parents before children using explicit IDs and each server revision as the next CAS", async () => {
    const execute = vi.fn<Execute>()
      .mockResolvedValueOnce({ revision: 11, node_ids: [parent.id] })
      .mockResolvedValueOnce({ revision: 42, node_ids: [child.id] })
      .mockResolvedValueOnce({ revision: 57, node_ids: [grandchild.id] });

    await expect(adoptLegacyStructure({
      legacyNodes: [grandchild, child, parent],
      candidateNodeIds: [],
      revision: 3,
      isCurrent: () => true,
      execute,
    })).resolves.toEqual({ revision: 57 });

    expect(execute.mock.calls.map(([request]) => request)).toEqual([
      {
        expected_revision: 3,
        command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: parent.id, parent_id: null, position: 1 },
      },
      {
        expected_revision: 11,
        command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: child.id, parent_id: parent.id, position: 1 },
      },
      {
        expected_revision: 42,
        command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: grandchild.id, parent_id: child.id, position: 1 },
      },
    ]);
  });

  it("keeps nodes already in the candidate and adopts only missing descendants", async () => {
    const execute = vi.fn<Execute>().mockResolvedValue({ revision: 9, node_ids: [grandchild.id] });
    await adoptLegacyStructure({
      legacyNodes: [grandchild, child, parent],
      candidateNodeIds: [parent.id, child.id],
      revision: 7,
      isCurrent: () => true,
      execute,
    });
    expect(execute).toHaveBeenCalledExactlyOnceWith({
      expected_revision: 7,
      command: { type: "ADOPT_LEGACY_NODE", legacy_node_id: grandchild.id, parent_id: child.id, position: 1 },
    });
  });

  it.each([409, 403, 500])("stops after a %s without retrying or sending the remaining descendants", async (status) => {
    const error = { response: { status } };
    const execute = vi.fn<Execute>()
      .mockResolvedValueOnce({ revision: 11, node_ids: [parent.id] })
      .mockRejectedValueOnce(error);

    await expect(adoptLegacyStructure({
      legacyNodes: [parent, child, grandchild],
      candidateNodeIds: [],
      revision: 3,
      isCurrent: () => true,
      execute,
    })).rejects.toBe(error);

    expect(execute).toHaveBeenCalledTimes(2);
    expect(execute.mock.calls[1][0].expected_revision).toBe(11);
  });

  it("stops the sequence when ownership changes during a deferred response", async () => {
    let current = true;
    let finish!: (response: WBSChangeSetCommandResponse) => void;
    const execute = vi.fn<Execute>().mockImplementationOnce(() => new Promise((resolve) => {
      finish = resolve;
    }));
    const pending = adoptLegacyStructure({
      legacyNodes: [parent, child, grandchild],
      candidateNodeIds: [],
      revision: 3,
      isCurrent: () => current,
      execute,
    });

    expect(execute).toHaveBeenCalledTimes(1);
    current = false;
    finish({ revision: 11, node_ids: [parent.id] });

    await expect(pending).resolves.toBeNull();
    expect(execute).toHaveBeenCalledTimes(1);
  });

  it("sends nothing if ownership has already ended or every legacy node is present", async () => {
    const execute = vi.fn<Execute>();
    await expect(adoptLegacyStructure({
      legacyNodes: [parent, child],
      candidateNodeIds: [],
      revision: 3,
      isCurrent: () => false,
      execute,
    })).resolves.toBeNull();
    await expect(adoptLegacyStructure({
      legacyNodes: [parent, child],
      candidateNodeIds: [parent.id, child.id],
      revision: 8,
      isCurrent: () => true,
      execute,
    })).resolves.toEqual({ revision: 8 });
    expect(execute).not.toHaveBeenCalled();
  });
});

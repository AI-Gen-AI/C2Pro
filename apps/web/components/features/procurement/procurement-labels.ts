import type { PackageSourcingStrategy } from "@/lib/api/generated/models";

export const SOURCING_LABELS: Record<PackageSourcingStrategy, string> = {
  own_supply: "Suministro propio",
  subcontract_with_supply: "Subcontrata con suministro",
  subcontract_installation_only: "Subcontrata solo montaje",
};

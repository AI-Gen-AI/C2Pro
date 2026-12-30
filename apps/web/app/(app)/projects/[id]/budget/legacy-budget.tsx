"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ReconciliationCard } from "@/components/features/budget/ReconciliationCard";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  DollarSign,
  Download,
  Loader2,
  Pencil,
  Plus,
  ScrollText,
  Trash2,
} from "lucide-react";
import {
  useBudget,
  type BudgetAmount,
  type BudgetItem,
  type BudgetItemInput,
} from "@/hooks/useBudget";
import { getDashboardSummary } from "@/lib/api/services/dashboard";
import type { CategoryV2 } from "@/lib/api/contracts";

const emptyForm: BudgetItemInput = { name: "", code: "", amount: 0 };

export default function LegacyBudgetPage() {
  const projectId = useParams<{ id: string }>().id;
  const { orgId, userId, isLoaded } = useAuth();
  const {
    budget,
    isLoading,
    isError,
    error,
    createItem,
    updateItem,
    deleteItem,
    selectedItem,
    setSelectedItem,
    refetch,
  } = useBudget({ projectId });
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [formData, setFormData] = useState<BudgetItemInput>(emptyForm);
  const [actionError, setActionError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [deletingItemId, setDeletingItemId] = useState<string | null>(null);

  useEffect(() => {
    setSelectedItem(null);
    setEditModalOpen(false);
    setCreateModalOpen(false);
    setFormData(emptyForm);
    setActionError(null);
    setIsSaving(false);
    setDeletingItemId(null);
  }, [orgId, userId, projectId, setSelectedItem]);

  const dashboardQuery = useQuery({
    queryKey: [
      "budget-dashboard-summary",
      orgId ?? null,
      userId ?? null,
      projectId,
    ],
    queryFn: () => getDashboardSummary(projectId),
    enabled: Boolean(isLoaded && userId && projectId),
  });
  const currency = budget?.currency ?? null;
  const formatCurrency = (
    amount: BudgetAmount | null,
    itemCurrency?: string | null,
  ) => {
    if (amount == null) return "—";
    const parsedAmount = Number(amount);
    if (!Number.isFinite(parsedAmount)) return "—";
    const formattedAmount = new Intl.NumberFormat("en-US", {
      maximumFractionDigits: 2,
    }).format(parsedAmount);
    const normalizedCurrency = itemCurrency?.trim().toUpperCase();
    if (!normalizedCurrency) return `${formattedAmount} (Moneda desconocida)`;
    try {
      return new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: normalizedCurrency,
        maximumFractionDigits: 2,
      }).format(parsedAmount);
    } catch {
      return `${formattedAmount} (Moneda no reconocida)`;
    }
  };
  const edit = (item: BudgetItem) => {
    const parsedAmount = Number(item.amount);
    setSelectedItem(item);
    setFormData({
      name: item.name,
      code: item.code,
      amount: Number.isFinite(parsedAmount) ? parsedAmount : 0,
    });
    setEditModalOpen(true);
  };
  const save = async () => {
    if (!selectedItem) return;
    setActionError(null);
    setIsSaving(true);
    try {
      await updateItem(selectedItem.id, formData);
      setEditModalOpen(false);
      setSelectedItem(null);
    } catch (cause) {
      setActionError(
        cause instanceof Error
          ? cause.message
          : "No se pudo guardar la partida.",
      );
    } finally {
      setIsSaving(false);
    }
  };
  const create = async () => {
    setActionError(null);
    setIsSaving(true);
    try {
      await createItem(formData);
      setCreateModalOpen(false);
      setFormData(emptyForm);
    } catch (cause) {
      setActionError(
        cause instanceof Error ? cause.message : "No se pudo crear la partida.",
      );
    } finally {
      setIsSaving(false);
    }
  };
  const remove = async (itemId: string) => {
    if (!confirm("¿Seguro que quieres eliminar esta partida del presupuesto?")) return;
    setActionError(null);
    setDeletingItemId(itemId);
    try {
      await deleteItem(itemId);
    } catch (cause) {
      setActionError(
        cause instanceof Error
          ? cause.message
          : "No se pudo eliminar la partida.",
      );
    } finally {
      setDeletingItemId(null);
    }
  };
  const exportCsv = () => {
    if (!budget?.items) return;
    const csv = [
      ["Nombre", "Código", "Importe manual"].join(","),
      ...budget.items.map((item) =>
        [item.name, item.code, item.amount].join(","),
      ),
    ].join("\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `presupuesto-${projectId}.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };
  if (isLoading)
    return (
      <div className="flex items-center justify-center py-24">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  if (isError)
    return (
      <div className="flex flex-col items-center justify-center gap-3 py-24 text-destructive">
        <span>
          {error instanceof Error
            ? error.message
            : "No se pudo cargar el presupuesto."}
        </span>
        <Button variant="outline" onClick={() => refetch()}>
          Reintentar
        </Button>
      </div>
    );
  const items = budget?.items ?? [];
  const sourceLineItems = budget?.source_line_items ?? [];
  const declaredTotals = budget?.declared_totals ?? [];
  const budgetCategory =
    dashboardQuery.data?.categories_v2?.categories.find(
      (category: CategoryV2) => category.category === "BUDGET",
    ) ?? null;
  const sourceHref = (
    documentId: string,
    revisionId: string,
    locator: string,
  ) =>
    `/projects/${encodeURIComponent(projectId)}/evidence?documentId=${encodeURIComponent(documentId)}&revisionId=${encodeURIComponent(revisionId)}&locator=${encodeURIComponent(locator)}`;
  return (
    <div className="space-y-6" data-testid="legacy-budget-page">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">Resumen del presupuesto</h2>
          <p className="text-muted-foreground">
            Partidas manuales y observaciones del documento vigente.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={exportCsv}>
            <Download className="mr-2 h-4 w-4" />
            Exportar CSV
          </Button>
          <Button variant="outline" asChild>
            <Link href={`/projects/${projectId}/report`}>
              <ScrollText className="mr-2 h-4 w-4" />
              Abrir el informe de auditoría
            </Link>
          </Button>
          <Button onClick={() => setCreateModalOpen(true)}>
            <Plus className="mr-2 h-4 w-4" />
            Añadir partida
          </Button>
        </div>
      </div>
      {actionError && !createModalOpen && !editModalOpen && (
        <p
          role="alert"
          className="rounded-md border border-destructive p-3 text-destructive"
        >
          {actionError}
        </p>
      )}
      <div className="grid gap-4 md:grid-cols-3">
        <Card data-testid="total-budget">
          <CardContent className="pt-6">
            <div className="flex items-center gap-2">
              <DollarSign className="h-5 w-5 text-muted-foreground" />
              <span className="text-sm text-muted-foreground">
                Total manual del presupuesto
              </span>
            </div>
            <p className="mt-2 text-2xl font-bold">
              {formatCurrency(budget?.total_budget ?? 0, currency)}
            </p>
          </CardContent>
        </Card>
        <Card data-testid="spent-amount">
          <CardContent className="pt-6">
            <span className="text-sm text-muted-foreground">Gasto real</span>
            <p className="mt-2 text-2xl font-bold">Gasto real desconocido</p>
            <p className="mt-1 text-xs text-muted-foreground">
              No hay ninguna fuente de coste autorizada.
            </p>
          </CardContent>
        </Card>
        <Card data-testid="declared-total">
          <CardContent className="pt-6">
            <span className="text-sm text-muted-foreground">
              Totales declarados en el documento
            </span>
            <p className="mt-2 text-2xl font-bold">{declaredTotals.length}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Observados por revisión; no se suman al total manual.
            </p>
          </CardContent>
        </Card>
      </div>
      <ReconciliationCard category={budgetCategory} />
      <Card>
        <CardHeader>
          <CardTitle>Partidas manuales del presupuesto</CardTitle>
        </CardHeader>
        <CardContent>
          {items.length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Nombre</TableHead>
                  <TableHead>Código</TableHead>
                  <TableHead className="text-right">Importe manual</TableHead>
                  <TableHead className="w-24">Acciones</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell className="font-medium">{item.name}</TableCell>
                    <TableCell>{item.code}</TableCell>
                    <TableCell className="text-right">
                      {formatCurrency(item.amount, currency)}
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Editar ${item.name}`}
                          onClick={() => edit(item)}
                          disabled={deletingItemId === item.id}
                        >
                          <Pencil className="h-4 w-4" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Eliminar ${item.name}`}
                          onClick={() => remove(item.id)}
                          disabled={deletingItemId === item.id}
                        >
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <div className="py-8 text-center text-muted-foreground">
              Todavía no hay partidas manuales. Usa «Añadir partida» para crear la primera.
            </div>
          )}
        </CardContent>
      </Card>
      <Card data-testid="source-budget-observations">
        <CardHeader>
          <CardTitle>Líneas de presupuesto observadas en documentos</CardTitle>
        </CardHeader>
        <CardContent>
          {sourceLineItems.length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Partida</TableHead>
                  <TableHead className="text-right">
                    Importe en el documento
                  </TableHead>
                  <TableHead>Referencia</TableHead>
                  <TableHead>Estado</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sourceLineItems.map((item) => (
                  <TableRow
                    key={`${item.document_id}-${item.revision_id}-${item.source_locator}`}
                  >
                    <TableCell className="font-medium">{item.name}</TableCell>
                    <TableCell className="text-right">
                      {formatCurrency(item.amount, item.currency)}
                    </TableCell>
                    <TableCell>
                      <span>{item.source_locator}</span>
                      <Link
                        className="ml-2 underline"
                        href={sourceHref(
                          item.document_id,
                          item.revision_id,
                          item.source_locator,
                        )}
                      >
                        Ver origen
                      </Link>
                    </TableCell>
                    <TableCell>Observada en documento</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <div className="py-6 text-sm text-muted-foreground">
              Este proyecto no tiene líneas de documento canónico disponibles.
            </div>
          )}
          {declaredTotals.length > 0 && (
            <div className="mt-6 border-t pt-4">
              <h3 className="font-medium">Total declarado en documento</h3>
              <ul className="mt-2 space-y-1 text-sm text-muted-foreground">
                {declaredTotals.map((total) => (
                  <li
                    key={`${total.document_id}-${total.revision_id}-${total.source_locator}`}
                  >
                    {formatCurrency(total.amount, total.currency)} ·{" "}
                    {total.source_locator} ·{" "}
                    <Link
                      className="underline"
                      href={sourceHref(
                        total.document_id,
                        total.revision_id,
                        total.source_locator,
                      )}
                    >
                      Ver origen
                    </Link>{" "}
                    · Observada en documento
                  </li>
                ))}
              </ul>
            </div>
          )}
        </CardContent>
      </Card>
      <BudgetItemDialog
        open={editModalOpen}
        onOpenChange={setEditModalOpen}
        title="Editar partida del presupuesto"
        description="Modifica una partida manual del presupuesto"
        formData={formData}
        setFormData={setFormData}
        onSave={save}
        action="Guardar"
        isSaving={isSaving}
        error={actionError}
      />
      <BudgetItemDialog
        open={createModalOpen}
        onOpenChange={setCreateModalOpen}
        title="Añadir partida del presupuesto"
        description="Crea una partida manual del presupuesto"
        formData={formData}
        setFormData={setFormData}
        onSave={create}
        action="Crear"
        isSaving={isSaving}
        error={actionError}
      />
    </div>
  );
}

function BudgetItemDialog({
  open,
  onOpenChange,
  title,
  description,
  formData,
  setFormData,
  onSave,
  action,
  isSaving,
  error,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  formData: BudgetItemInput;
  setFormData: (data: BudgetItemInput) => void;
  onSave: () => Promise<void>;
  action: string;
  isSaving: boolean;
  error: string | null;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {error && (
          <p
            role="alert"
            className="rounded-md border border-destructive p-3 text-destructive"
          >
            {error}
          </p>
        )}
        <div className="space-y-4">
          <div className="space-y-2">
            <label htmlFor="budget-item-name" className="text-sm font-medium">
              Nombre
            </label>
            <Input
              id="budget-item-name"
              value={formData.name}
              onChange={(event) =>
                setFormData({ ...formData, name: event.target.value })
              }
              disabled={isSaving}
            />
          </div>
          <div className="space-y-2">
            <label htmlFor="budget-item-code" className="text-sm font-medium">
              Código
            </label>
            <Input
              id="budget-item-code"
              value={formData.code}
              onChange={(event) =>
                setFormData({
                  ...formData,
                  code: event.target.value.toUpperCase(),
                })
              }
              placeholder="BUD-001"
              disabled={isSaving}
            />
          </div>
          <div className="space-y-2">
            <label htmlFor="budget-item-amount" className="text-sm font-medium">
              Importe
            </label>
            <Input
              id="budget-item-amount"
              type="number"
              min="0"
              value={formData.amount || ""}
              onChange={(event) =>
                setFormData({
                  ...formData,
                  amount: Number(event.target.value) || 0,
                })
              }
              disabled={isSaving}
            />
          </div>
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={isSaving}
          >
            Cancelar
          </Button>
          <Button
            onClick={() => void onSave()}
            disabled={isSaving || !formData.name || !formData.code}
          >
            {isSaving ? "Guardando…" : action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

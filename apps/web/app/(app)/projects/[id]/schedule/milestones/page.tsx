import { CalendarClock } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";

export default function ProjectMilestonesPage() {
  return (
    <section className="space-y-4" aria-labelledby="milestones-title">
      <h1 id="milestones-title" className="text-3xl font-bold tracking-tight">Hitos y plazos</h1>
      <Card>
        <CardContent className="flex flex-col items-center gap-3 px-6 py-12 text-center">
          <CalendarClock aria-hidden="true" className="size-7 text-muted-foreground" />
          <h2 className="text-base font-semibold">Disponible próximamente</h2>
        </CardContent>
      </Card>
    </section>
  );
}

import { redirect } from "next/navigation";

/**
 * The global evidence page only showed a project selector. Evidence review is per project
 * (/projects/[id]/evidence), so send anyone arriving here to the projects list.
 */
export default function EvidencePage(): never {
  redirect("/projects");
}

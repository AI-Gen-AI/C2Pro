import { redirect } from "next/navigation";

/**
 * The global documents list was an orphan server page that called the API without a token (401).
 * Documents live inside each project, so send anyone arriving here to the projects list.
 */
export default function DocumentsPage(): never {
  redirect("/projects");
}

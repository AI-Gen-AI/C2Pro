export function deadlinesUrl(projectId: string) {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/deadlines`;
}

export const deadlineQueryKey = (projectId: string) =>
  [deadlinesUrl(projectId)] as const;

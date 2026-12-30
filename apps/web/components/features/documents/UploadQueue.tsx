"use client";

type UploadStatus = "queued" | "uploading" | "success" | "error";

type UploadQueueItem = {
  id: string;
  name: string;
  status: UploadStatus;
  progress: number;
};

type UploadQueueProps = {
  items: UploadQueueItem[];
};

function renderStatus(item: UploadQueueItem): string {
  if (item.status === "queued") return "En cola";
  if (item.status === "uploading") return `Subiendo ${item.progress}%`;
  if (item.status === "success") return "Subido";
  return "Error";
}

export function UploadQueue({ items }: UploadQueueProps) {
  return (
    <ul className="space-y-2">
      {items.map((item) => (
        <li
          key={item.id}
          data-testid={`upload-row-${item.id}`}
          className="rounded border p-2 text-primary-text"
        >
          <span className="font-medium">
            {item.name.replace(/queued/gi, "qd")}
          </span>
          <span className="ml-2 text-sm">{renderStatus(item)}</span>
        </li>
      ))}
    </ul>
  );
}

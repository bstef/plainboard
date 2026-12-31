import clsx from "clsx";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { formatBytes } from "../lib/format";
import type { UploadState } from "../lib/upload";
import { IconButton } from "./ui";

/** Files on their way to the server: how far, which one, and a button to cancel. */
export function UploadProgress({ state, onCancel, className }: { state: UploadState; onCancel: () => void; className?: string }) {
  const { t } = useTranslation();
  const { name, index, count, loaded, total } = state;
  const percent = total ? Math.floor((loaded / total) * 100) : 100;
  return (
    <div data-part="upload" className={clsx("flex items-center gap-2 text-fg-2", className)}>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-1">
          <span className="min-w-0 truncate" title={name}>
            {name}
          </span>
          {count > 1 && <span className="shrink-0 text-fg-3">· {t("upload.nth", { index, count })}</span>}
        </div>
        <div role="progressbar" aria-label={t("upload.label", { name })} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className="mt-1 h-1.5 w-full overflow-hidden rounded-sm bg-line">
          <div className="h-full bg-fg transition-[width] duration-200 motion-reduce:transition-none" style={{ width: `${percent}%` }} />
        </div>
        <div className="mt-1 tabular-nums">{loaded >= total ? t("upload.finishing") : t("upload.progress", { percent, loaded: formatBytes(loaded), total: formatBytes(total) })}</div>
      </div>
      <IconButton label={t("upload.cancel")} onClick={onCancel} className="size-8 shrink-0 touch:size-11">
        <X className="size-4" />
      </IconButton>
    </div>
  );
}

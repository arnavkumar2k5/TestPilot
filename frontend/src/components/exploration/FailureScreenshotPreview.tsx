"use client";

import { useState } from "react";

import {
  formatEvidenceFileSize,
  getImageLoadErrorMessage,
  resolveImagePreviewLoadState,
} from "@/components/exploration/executionEvidence";

export interface FailureScreenshotPreviewProps {
  src: string;
  alt: string;
  caption?: string;
  fileSizeBytes?: number | null;
  initialLoadFailed?: boolean;
}

export function FailureScreenshotPreview({
  src,
  alt,
  caption,
  fileSizeBytes = null,
  initialLoadFailed = false,
}: FailureScreenshotPreviewProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const loadState = resolveImagePreviewLoadState(
    src,
    failedSrc,
    initialLoadFailed,
  );

  if (loadState === "error") {
    return (
      <div
        role="status"
        className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs leading-5 text-amber-900"
      >
        {getImageLoadErrorMessage()}
      </div>
    );
  }

  return (
    <figure className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50">
      <div className="flex max-h-96 w-full items-center justify-center bg-slate-100/70 p-2">
        {/* Render persisted backend PNG artifact directly without Next.js image domain proxying for no-store responses. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={src}
          alt={alt}
          loading="lazy"
          decoding="async"
          onError={() => setFailedSrc(src)}
          className="max-h-92 w-auto max-w-full rounded border border-slate-200 bg-white object-contain shadow-xs"
        />
      </div>
      {caption || fileSizeBytes !== null ? (
        <figcaption className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-white px-3 py-2 text-[11px] text-slate-600">
          <span>{caption ?? "Failure screenshot"}</span>
          {fileSizeBytes !== null ? (
            <span className="tabular-nums text-slate-500">
              {formatEvidenceFileSize(fileSizeBytes)}
            </span>
          ) : null}
        </figcaption>
      ) : null}
    </figure>
  );
}

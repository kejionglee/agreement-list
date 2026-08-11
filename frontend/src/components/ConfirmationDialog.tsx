import { useId, useRef } from "react";
import { useModalDialog } from "./modalA11y";

interface ConfirmationDialogProps {
  open: boolean;
  kicker: string;
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function ConfirmationDialog({
  open,
  kicker,
  title,
  description,
  confirmLabel,
  cancelLabel = "Cancel",
  danger = false,
  busy = false,
  onCancel,
  onConfirm,
}: ConfirmationDialogProps) {
  const id = useId();
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement | null>(null);

  useModalDialog({
    open,
    overlayRef,
    dialogRef,
    onRequestClose: onCancel,
    initialFocusRef: cancelRef,
    closeOnEscape: !busy,
  });

  if (!open) return null;

  const titleId = `confirm-title-${id}`;
  const descriptionId = `confirm-description-${id}`;

  return (
    <div ref={overlayRef} className="confirm-backdrop">
      <div
        ref={dialogRef}
        className="confirm-dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
      >
        <span className={`confirm-kicker${danger ? " confirm-kicker-danger" : ""}`}>{kicker}</span>
        <h2 id={titleId}>{title}</h2>
        <p id={descriptionId}>{description}</p>
        <div className="confirm-actions">
          <button ref={cancelRef} type="button" className="btn btn-outline" onClick={onCancel} disabled={busy}>
            {cancelLabel}
          </button>
          <button type="button" className={danger ? "btn btn-danger-solid" : "btn btn-primary"} onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

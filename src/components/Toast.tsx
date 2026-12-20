import { useEffect } from 'react';
import { X } from 'lucide-react';

export interface ToastMessage {
  id: number;
  message: string;
  actionLabel?: string;
  onAction?: () => void;
}

export interface ToastProps {
  toast: ToastMessage | null;
  onDismiss: () => void;
}

export function Toast({ toast, onDismiss }: ToastProps) {
  const toastId = toast?.id;
  const hasAction = Boolean(toast?.actionLabel);

  useEffect(() => {
    if (toastId === undefined) return;
    const timer = window.setTimeout(onDismiss, hasAction ? 6000 : 3500);
    return () => window.clearTimeout(timer);
  }, [toastId, hasAction, onDismiss]);

  if (!toast) return null;

  return (
    <div role="status" className="toast">
      <span className="toast-message">{toast.message}</span>
      {toast.actionLabel ? (
        <button
          type="button"
          className="toast-action"
          onClick={() => {
            toast.onAction?.();
            onDismiss();
          }}
        >
          {toast.actionLabel}
        </button>
      ) : null}
      <button type="button" className="toast-close" aria-label="Dismiss notification" onClick={onDismiss}>
        <X size={14} aria-hidden="true" />
      </button>
    </div>
  );
}

/** A box over the page for doing one thing. Escape or × closes it; clicking outside doesn't, so
 * half-typed work isn't lost by accident. */

import type { ComponentChildren } from 'preact';
import { useEffect, useRef } from 'preact/hooks';

export function Modal({ title, intro, onClose, children }: { title: string; intro?: ComponentChildren; onClose: () => void; children: ComponentChildren }) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = box.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog class="modal" ref={box} aria-labelledby="modal-title"
            onCancel={(e) => {
              if (e.target !== box.current) return;
              e.preventDefault();
              onClose();
            }}>
      <header class="modal__head">
        <div>
          <h2 id="modal-title">{title}</h2>
          {intro && <p class="muted small">{intro}</p>}
        </div>
        <button type="button" class="modal__close" aria-label="Close" onClick={onClose}>×</button>
      </header>
      {children}
    </dialog>
  );
}

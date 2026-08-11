import { useEffect, useRef } from "react";
import type { RefObject } from "react";

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

const modalStack: symbol[] = [];
const inertState = new Map<Element, { count: number; ariaHidden: string | null; inert: boolean }>();
let bodyLockCount = 0;
let previousBodyOverflow = "";
let previousBodyPaddingRight = "";

function lockBodyScroll() {
  if (bodyLockCount === 0) {
    previousBodyOverflow = document.body.style.overflow;
    previousBodyPaddingRight = document.body.style.paddingRight;
    const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth;
    document.body.style.overflow = "hidden";
    if (scrollbarWidth > 0) document.body.style.paddingRight = `${scrollbarWidth}px`;
  }
  bodyLockCount += 1;
}

function unlockBodyScroll() {
  bodyLockCount = Math.max(0, bodyLockCount - 1);
  if (bodyLockCount === 0) {
    document.body.style.overflow = previousBodyOverflow;
    document.body.style.paddingRight = previousBodyPaddingRight;
  }
}

function focusableElements(dialog: HTMLElement) {
  return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR))
    .filter((element) => !element.hidden && element.getAttribute("aria-hidden") !== "true");
}

function acquireInert(element: Element) {
  const current = inertState.get(element);
  if (current) {
    current.count += 1;
    return;
  }
  inertState.set(element, {
    count: 1,
    ariaHidden: element.getAttribute("aria-hidden"),
    inert: element instanceof HTMLElement ? element.inert : false,
  });
  element.setAttribute("aria-hidden", "true");
  if (element instanceof HTMLElement) element.inert = true;
}

function releaseInert(element: Element) {
  const current = inertState.get(element);
  if (!current) return;
  current.count -= 1;
  if (current.count > 0) return;
  if (current.ariaHidden == null) element.removeAttribute("aria-hidden");
  else element.setAttribute("aria-hidden", current.ariaHidden);
  if (element instanceof HTMLElement) element.inert = current.inert;
  inertState.delete(element);
}

interface ModalDialogOptions {
  open: boolean;
  overlayRef: RefObject<HTMLElement>;
  dialogRef: RefObject<HTMLElement>;
  onRequestClose: () => void;
  initialFocusRef?: RefObject<HTMLElement>;
  restoreFocusRef?: RefObject<HTMLElement>;
  closeOnEscape?: boolean;
}

/**
 * Gives an already-rendered dialog complete modal behavior without changing its
 * visual structure. It supports nested dialogs through a small modal stack.
 */
export function useModalDialog({
  open,
  overlayRef,
  dialogRef,
  onRequestClose,
  initialFocusRef,
  restoreFocusRef,
  closeOnEscape = true,
}: ModalDialogOptions) {
  const tokenRef = useRef(Symbol("modal"));
  const closeRef = useRef(onRequestClose);
  const escapeRef = useRef(closeOnEscape);

  useEffect(() => { closeRef.current = onRequestClose; }, [onRequestClose]);
  useEffect(() => { escapeRef.current = closeOnEscape; }, [closeOnEscape]);

  useEffect(() => {
    if (!open) return;

    const token = tokenRef.current;
    const previouslyFocused = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const overlay = overlayRef.current;
    const modalSiblings: Element[] = [];
    let branch: Element | null = overlay ?? null;
    while (branch?.parentElement) {
      const parent = branch.parentElement;
      Array.from(parent.children)
        .filter((element) => element !== branch)
        .forEach((element) => modalSiblings.push(element));
      if (parent === document.body) break;
      branch = parent;
    }

    modalSiblings.forEach(acquireInert);

    modalStack.push(token);
    lockBodyScroll();

    const focusFrame = window.requestAnimationFrame(() => {
      const dialog = dialogRef.current;
      if (!dialog) return;
      const target = initialFocusRef?.current ?? focusableElements(dialog)[0] ?? dialog;
      target.focus({ preventScroll: true });
    });

    const onKeyDown = (event: KeyboardEvent) => {
      if (modalStack[modalStack.length - 1] !== token) return;

      if (event.key === "Escape") {
        if (!escapeRef.current) return;
        event.preventDefault();
        event.stopPropagation();
        closeRef.current();
        return;
      }

      if (event.key !== "Tab") return;
      const dialog = dialogRef.current;
      if (!dialog) return;
      const elements = focusableElements(dialog);
      if (elements.length === 0) {
        event.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }

      const first = elements[0];
      const last = elements[elements.length - 1];
      if (!dialog.contains(document.activeElement)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown, true);

    return () => {
      window.cancelAnimationFrame(focusFrame);
      document.removeEventListener("keydown", onKeyDown, true);
      const stackIndex = modalStack.lastIndexOf(token);
      if (stackIndex !== -1) modalStack.splice(stackIndex, 1);
      modalSiblings.forEach(releaseInert);
      unlockBodyScroll();

      const target = restoreFocusRef?.current ?? previouslyFocused;
      window.requestAnimationFrame(() => {
        if (target?.isConnected) target.focus({ preventScroll: true });
      });
    };
  }, [dialogRef, initialFocusRef, open, overlayRef, restoreFocusRef]);
}

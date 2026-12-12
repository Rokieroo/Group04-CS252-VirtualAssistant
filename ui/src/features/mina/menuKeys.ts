import type { KeyboardEvent } from "react";

const ITEMS = '[role="menuitem"]:not(:disabled), [role="menuitemradio"]:not(:disabled)';

/**
 * Arrow-key movement for a role="menu" popover (WAI-ARIA menu pattern): ArrowDown/ArrowUp
 * move between enabled items and wrap, Home/End jump to the first or last one.
 * Put it on the element with role="menu".
 */
export function moveMenuFocus(event: KeyboardEvent<HTMLElement>) {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const items = [...event.currentTarget.querySelectorAll<HTMLElement>(ITEMS)];
  if (!items.length) return;
  event.preventDefault();
  const at = items.indexOf(document.activeElement as HTMLElement);
  const next = event.key === "Home" ? 0
    : event.key === "End" ? items.length - 1
    : event.key === "ArrowDown" ? (at + 1) % items.length
    : at <= 0 ? items.length - 1 : at - 1;
  items[next].focus();
}

/** When a menu opens, focus its first enabled item so the arrow keys work right away. */
export function focusFirstMenuItem(menu: Element | null | undefined) {
  menu?.querySelector<HTMLElement>(ITEMS)?.focus({ preventScroll: true });
}

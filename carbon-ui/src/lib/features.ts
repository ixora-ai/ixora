/**
 * Hardcoded page gates.
 *
 * Gated pages are hidden from navigation and return 404 when visited
 * directly. These flags are intentionally NOT user-configurable (no env
 * var, no settings toggle) — the page code stays in the tree so a gate
 * can be lifted by flipping the constant here.
 */
export const STUDIO_PAGE_ENABLED = false
export const MEMORY_PAGE_ENABLED = false

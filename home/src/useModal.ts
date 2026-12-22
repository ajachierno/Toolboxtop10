import { useEffect, useRef, type RefObject } from 'react'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([tabindex="-1"]), select:not([disabled]), textarea:not([disabled])'

// Keyboard behavior every pop-up needs: Esc closes it, Tab stays inside it, and closing it puts focus back
// on whatever opened it (or on `fallback` when that is gone, e.g. it was opened with a shortcut).
export function useModal(open: boolean, onClose: () => void, box: RefObject<HTMLElement | null>, fallback: string) {
  const close = useRef(onClose)
  useEffect(() => { close.current = onClose })
  useEffect(() => {
    if (!open) return
    const opener = document.activeElement as HTMLElement | null
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); close.current(); return }
      if (e.key !== 'Tab' || !box.current) return
      const items = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.getClientRects().length > 0)
      if (!items.length) return
      const first = items[0], last = items[items.length - 1], now = document.activeElement
      if (!box.current.contains(now)) { e.preventDefault(); (e.shiftKey ? last : first).focus() }
      else if (e.shiftKey && now === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && now === last) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      const back = opener && opener !== document.body && opener.isConnected ? opener : document.querySelector<HTMLElement>(fallback)
      back?.focus()
    }
  }, [open, box, fallback])
}

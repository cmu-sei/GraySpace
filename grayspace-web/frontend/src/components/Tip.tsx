/** Help for a label, shown on hover or focus: an ⓘ that keeps the explanation out of the page. */
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

interface Box { left: number; top: number; width: number; height: number }
interface Size { width: number; height: number }

const GAP = 6;
const MARGIN = 8;

/** Where the bubble goes: centred above the icon, kept inside the viewport, below when there is no room above. */
export const placeTip = (anchor: Box, bubble: Size, viewport: Size): { left: number; top: number } => {
  const centred = anchor.left + anchor.width / 2 - bubble.width / 2;
  const left = Math.max(MARGIN, Math.min(centred, viewport.width - MARGIN - bubble.width));
  const above = anchor.top - GAP - bubble.height;
  return { left, top: above >= MARGIN ? above : anchor.top + anchor.height + GAP };
};

/** The bubble is on document.body: inside the page, a modal or a scrolling pane would clip it. */
export const Tip: React.FC<{ text: string }> = ({ text }) => {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  const icon = useRef<HTMLSpanElement>(null);
  const bubble = useRef<HTMLSpanElement>(null);

  const place = useCallback(() => {
    if (!icon.current || !bubble.current) return;
    setPos(placeTip(icon.current.getBoundingClientRect(), bubble.current.getBoundingClientRect(),
      { width: window.innerWidth, height: window.innerHeight }));
  }, []);

  useLayoutEffect(() => { if (open) place(); }, [open, text, place]);

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    // Focusing an icon scrolls it into view, so a focused icon's bubble follows it instead
    const onScroll = () => (document.activeElement === icon.current ? place() : close());
    document.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', close);
    };
  }, [open, place]);

  return (
    <span ref={icon} className="gs-tip" tabIndex={0} role="note" aria-label={text}
      onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}>
      ⓘ
      {open && createPortal(
        <span ref={bubble} className="gs-tip-bubble" aria-hidden="true" style={pos}>{text}</span>,
        document.body,
      )}
    </span>
  );
};

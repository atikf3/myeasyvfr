"use client";

/** Drag handle on the right edge of the content column (desktop only). */
export default function ResizeHandle({
  onPointerDown,
  onDoubleClick,
}: Readonly<{
  onPointerDown: (e: React.PointerEvent) => void;
  onDoubleClick: () => void;
}>) {
  return (
    <div
      onPointerDown={onPointerDown}
      onDoubleClick={onDoubleClick}
      className="group hidden w-3 shrink-0 cursor-col-resize self-stretch lg:flex lg:flex-col lg:items-center"
      title="Drag to resize · double-click to reset"
    >
      <div className="h-full w-px bg-[var(--line)]/50 transition-colors group-hover:bg-[var(--accent)]/50 group-active:bg-[var(--accent)]" />
      {/* grip dots */}
      <div className="absolute top-1/2 flex -translate-y-1/2 flex-col gap-[3px] opacity-0 transition-opacity group-hover:opacity-100">
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-1 w-1 rounded-full bg-[var(--accent)]/60" />
        ))}
      </div>
    </div>
  );
}

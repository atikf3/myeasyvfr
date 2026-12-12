"use client";

import type { ReactNode } from "react";

export const labelCls =
  "block text-[11px] font-medium uppercase tracking-wide text-[var(--muted)] mb-1";
export const inputCls =
  "w-full rounded-lg border border-[var(--line)] bg-[var(--panel-2)] px-3 py-2 text-sm text-[var(--ink)] outline-none transition focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/30";

export function Field({
  label,
  hint,
  children,
}: Readonly<{
  label: string;
  hint?: string;
  children: ReactNode;
}>) {
  return (
    <label className="block">
      <span className={labelCls}>{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[10px] text-[var(--muted)]">{hint}</span>}
    </label>
  );
}

export function TextInput(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={`${inputCls} ${props.className ?? ""}`} />;
}

const numToStr = (v: number | null | undefined) =>
  v === null || v === undefined || Number.isNaN(v) ? "" : String(v);

/** Numeric input that reports a parsed number (or null when cleared). */
export function NumberInput({
  value,
  onChange,
  placeholder,
  step,
  min,
  className,
}: Readonly<{
  value: number | null;
  onChange: (v: number | null) => void;
  placeholder?: string;
  step?: number | string;
  min?: number;
  className?: string;
}>) {
  return (
    <input
      type="number"
      inputMode="decimal"
      step={step}
      min={min}
      placeholder={placeholder}
      value={numToStr(value)}
      onChange={(e) =>
        onChange(e.target.value === "" ? null : Number(e.target.value))
      }
      className={`${inputCls} ${className ?? ""}`}
    />
  );
}

export function Card({
  title,
  subtitle,
  children,
}: Readonly<{
  title: string;
  subtitle?: string;
  children: ReactNode;
}>) {
  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--panel)] p-5">
      <div className="mb-4">
        <h2 className="text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
          {title}
        </h2>
        {subtitle && (
          <p className="mt-0.5 text-[11px] text-[var(--muted)]">{subtitle}</p>
        )}
      </div>
      {children}
    </section>
  );
}

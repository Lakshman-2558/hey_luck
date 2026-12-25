import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium tracking-wide transition-colors",
  {
    variants: {
      variant: {
        default: "border-white/[0.14] bg-white/[0.08] text-slate-100",
        purple: "border-indigo-400/25 bg-indigo-500/15 text-indigo-200",
        emerald: "border-emerald-400/25 bg-emerald-500/15 text-emerald-300",
        amber: "border-amber-400/25 bg-amber-500/15 text-amber-200",
        destructive: "border-rose-400/25 bg-rose-500/15 text-rose-200",
        muted: "border-white/[0.12] bg-white/[0.05] text-slate-300",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}

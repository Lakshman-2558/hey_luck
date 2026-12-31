import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl text-sm font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/50 focus-visible:ring-offset-2 focus-visible:ring-offset-[#03070b] disabled:pointer-events-none disabled:opacity-45 active:scale-[0.98]",
  {
    variants: {
      variant: {
        default:
          "border border-[rgba(125,211,252,0.28)] bg-[#0f293a]/90 text-[#f0f9ff] shadow-[0_6px_18px_rgba(2,132,199,0.16)] hover:border-[rgba(125,211,252,0.48)] hover:bg-[#14374e]",
        secondary:
          "bg-[rgba(15,41,58,0.45)] text-[#f0f9ff] border border-[rgba(125,211,252,0.12)] hover:bg-[rgba(15,41,58,0.7)] hover:border-[rgba(125,211,252,0.24)]",
        ghost:
          "text-slate-300 hover:bg-[rgba(15,41,58,0.45)] hover:text-[#f0f9ff]",
        outline:
          "border border-[rgba(125,211,252,0.18)] bg-[rgba(10,26,38,0.45)] text-[#f0f9ff] hover:bg-[rgba(15,41,58,0.6)] hover:border-[rgba(125,211,252,0.3)]",
        destructive:
          "bg-rose-500/80 text-white hover:bg-rose-500 shadow-sm shadow-rose-950/40",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 rounded-lg px-3 text-xs",
        lg: "h-10 rounded-xl px-5",
        icon: "h-9 w-9 rounded-xl",
        "icon-sm": "h-8 w-8 rounded-lg",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      ref={ref}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
);
Button.displayName = "Button";

import clsx from "clsx";

const actionButtonBase =
  "inline-flex items-center justify-center gap-1 rounded-md border-2 px-3 py-1 text-sm font-bold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500 disabled:pointer-events-none disabled:opacity-50";

const actionButtonVariants = {
  default: "border-neutral-500 hover:border-blue-500",
  primary: "border-blue-500 bg-blue-500 text-white hover:border-blue-600 hover:bg-blue-600",
  danger: "border-red-500 text-red-700 hover:bg-red-50",
} as const;

export type ButtonVariant = keyof typeof actionButtonVariants;

export function buttonClass(variant: ButtonVariant = "default"): string {
  return clsx(actionButtonBase, actionButtonVariants[variant]);
}

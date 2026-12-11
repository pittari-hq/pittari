import {
  useEffect,
  useId,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
} from "react";
import { Check, Copy, Loader2, X } from "lucide-react";

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/** The characters \o/ in Geist Mono Black. `size` is the height in pixels. */
export function Logo({ size = 20 }: { size?: number }) {
  return (
    <svg
      width={size * 1.693}
      height={size}
      viewBox="0 0 33.86 20"
      role="img"
      aria-label="surrender.AI"
    >
      <path
        d="M10.6 20H6.88L0 0H3.72ZM23.26 20 30.14 0H33.86L26.98 20Z"
        className="fill-paper"
      />
      <path
        d="M16.93 17.72Q15.12 17.72 13.74 16.92Q12.37 16.12 11.6 14.64Q10.84 13.16 10.84 11.17Q10.84 9.16 11.6 7.69Q12.37 6.21 13.74 5.41Q15.12 4.6 16.93 4.6Q18.74 4.6 20.12 5.41Q21.49 6.21 22.26 7.68Q23.02 9.15 23.02 11.17Q23.02 13.16 22.26 14.64Q21.49 16.12 20.12 16.92Q18.74 17.72 16.93 17.72ZM16.93 14.33Q17.91 14.33 18.42 13.52Q18.93 12.72 18.93 11.15Q18.93 9.58 18.42 8.79Q17.91 8 16.93 8Q15.95 8 15.44 8.79Q14.93 9.58 14.93 11.15Q14.93 12.72 15.44 13.52Q15.95 14.33 16.93 14.33Z"
        className="fill-fit"
      />
    </svg>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "quiet" | "danger";
  size?: "md" | "sm";
  full?: boolean;
  busy?: boolean;
};

export function Button({
  variant = "primary",
  size = "md",
  full,
  busy,
  disabled,
  className,
  children,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      disabled={disabled || busy}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-colors",
        "disabled:opacity-40 disabled:cursor-not-allowed",
        size === "md" ? "h-11 px-5 text-sm" : "h-8 px-3 text-[13px]",
        full && "w-full",
        variant === "primary" && "bg-paper text-ink hover:bg-white",
        variant === "quiet" && "bg-raise text-paper hover:bg-line",
        variant === "danger" && "bg-bad/15 text-bad hover:bg-bad/25",
        className,
      )}
      {...rest}
    >
      {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

/** A text-only action: back links, "sign in instead", demo shortcuts. */
export function TextButton({
  className,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      className={cx(
        "text-[13px] text-mute underline decoration-line underline-offset-4 hover:text-paper hover:decoration-mute transition-colors",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

export function TextField({
  label,
  hint,
  className,
  ...rest
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId();
  return (
    <div className={className}>
      <div className="mb-1.5 flex items-baseline justify-between">
        <label htmlFor={id} className="text-[13px] text-mute">
          {label}
        </label>
        {hint && <span className="text-xs text-dim">{hint}</span>}
      </div>
      <input
        id={id}
        className="h-11 w-full rounded-lg border border-line bg-panel px-3.5 text-sm text-paper placeholder:text-dim focus:border-fit focus:outline-none"
        {...rest}
      />
    </div>
  );
}

export function Checkbox({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  children: ReactNode;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-3 py-2 text-sm">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="peer sr-only"
      />
      <span
        aria-hidden
        className={cx(
          "mt-0.5 flex size-[18px] shrink-0 items-center justify-center rounded-[5px] border transition-colors",
          "peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-fit",
          checked ? "border-fit bg-fit text-ink" : "border-dim bg-transparent",
        )}
      >
        {checked && <Check className="size-3.5" strokeWidth={3} />}
      </span>
      <span className="text-paper">{children}</span>
    </label>
  );
}

export function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cx(
        "relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-40",
        checked ? "bg-fit" : "bg-line",
      )}
    >
      <span
        className={cx(
          "absolute left-0.5 top-0.5 size-5 rounded-full transition-transform",
          checked ? "translate-x-5 bg-ink" : "bg-mute",
        )}
      />
    </button>
  );
}

export function CopyButton({
  text,
  label = "Copy",
  iconOnly,
}: {
  text: string;
  label?: string;
  /** For tight spots such as a command line, where the icon alone is the convention. */
  iconOnly?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard is blocked (insecure origin or denied permission). The text stays selectable.
    }
  };
  return (
    <Button
      variant="quiet"
      size="sm"
      onClick={copy}
      aria-label={iconOnly ? (copied ? "Copied" : label) : undefined}
      className={cx("shrink-0", iconOnly && "w-8 !px-0")}
    >
      {copied ? (
        <Check className="size-3.5 text-ok" aria-hidden />
      ) : (
        <Copy className="size-3.5" aria-hidden />
      )}
      {!iconOnly && (copied ? "Copied" : label)}
    </Button>
  );
}

/** A terminal command the person copies and runs. */
export function Command({ text, wrap }: { text: string; wrap?: boolean }) {
  return (
    <div
      className={cx(
        "flex gap-3 rounded-lg border border-line bg-panel py-1.5 pl-3.5 pr-1.5",
        wrap ? "items-start" : "items-center",
      )}
    >
      <code
        className={cx(
          "min-w-0 flex-1 font-mono text-[13px] text-paper",
          wrap
            ? "flex flex-wrap gap-x-[1ch] py-1.5 leading-relaxed"
            : "overflow-x-auto whitespace-nowrap [scrollbar-width:none]",
        )}
      >
        <span className="select-none text-dim">{wrap ? "$" : "$ "}</span>
        {wrap
          ? // Break only between flags, so a flag never splits from its value.
            text.split(/ (?=--)/).map((part, i) => (
              <span key={i} className="whitespace-nowrap">
                {part}
              </span>
            ))
          : text}
      </code>
      <CopyButton text={text} iconOnly />
    </div>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="text-[13px] text-bad">
      {children}
    </p>
  );
}

export function Title({
  children,
  sub,
}: {
  children: ReactNode;
  sub?: ReactNode;
}) {
  return (
    <div className="mb-7">
      <h1 className="font-display text-[26px] font-semibold leading-[1.15] tracking-[-0.01em] text-paper">
        {children}
      </h1>
      {sub && <p className="mt-2 text-sm text-mute">{sub}</p>}
    </div>
  );
}

/** A panel over the page. Escape, the cross and a click outside all close it. */
export function Dialog({
  title,
  onClose,
  wide,
  children,
}: {
  title: string;
  onClose: () => void;
  wide?: boolean;
  children: ReactNode;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 px-5 py-10"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={cx(
          "max-h-full w-full overflow-y-auto rounded-2xl border border-line bg-ink p-5",
          wide ? "max-w-2xl" : "max-w-md",
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between gap-4">
          <h2 className="font-display text-lg font-semibold text-paper">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            autoFocus
            className="rounded-md p-1.5 text-mute hover:bg-raise hover:text-paper"
          >
            <X className="size-4" aria-hidden />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Loading() {
  return (
    <div
      className="flex justify-center py-24"
      role="status"
      aria-label="Loading"
    >
      <Loader2 className="size-5 animate-spin text-dim" aria-hidden />
    </div>
  );
}

export function errorMessage(err: unknown): string {
  return err instanceof Error && err.message
    ? err.message
    : "We couldn't finish that. Try again.";
}

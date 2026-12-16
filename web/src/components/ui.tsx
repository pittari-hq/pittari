import {
  useEffect,
  useId,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";
import { Check, Copy, X } from "lucide-react";

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/** A P on a grid of squares: four in paper, and the one that completes the bowl. `size` is the height in pixels. */
export function Logo({ size = 20 }: { size?: number }) {
  return (
    <svg
      width={(size * 20) / 31}
      height={size}
      viewBox="0 0 20 31"
      role="img"
      aria-label="Pittari"
    >
      <rect width="9" height="9" rx="2.4" className="fill-paper" />
      <rect x="11" width="9" height="9" rx="2.4" className="fill-paper" />
      <rect y="11" width="9" height="9" rx="2.4" className="fill-paper" />
      <rect y="22" width="9" height="9" rx="2.4" className="fill-paper" />
      <rect x="11" y="11" width="9" height="9" rx="2.4" className="fill-fit" />
    </svg>
  );
}

/**
 * The logo as loading dots: three squares run around the grid, stretch into the P, hold there, and run on.
 * `mono` draws every square in the text color, for use on a button. `size` is the height in pixels.
 */
export function Loader({ size = 28, mono }: { size?: number; mono?: boolean }) {
  const square = mono ? "fill-current" : "fill-paper";
  return (
    <svg
      className="fit-loader shrink-0"
      width={(size * 20) / 31}
      height={size}
      viewBox="0 0 20 31"
      aria-hidden
    >
      <rect y="22" width="9" height="9" rx="2.4" className={square} />
      <rect y="11" width="9" height="9" rx="2.4" className={square} />
      <rect width="9" height="9" rx="2.4" className={square} />
      <rect x="11" width="9" height="9" rx="2.4" className={square} />
      <rect
        x="11"
        y="11"
        width="9"
        height="9"
        rx="2.4"
        className={cx("fit-loader-piece", mono ? "fill-current" : "fill-fit")}
      />
      <rect
        x="11"
        y="22"
        width="9"
        height="9"
        rx="2.4"
        className={cx("fit-loader-extra", square)}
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
      {busy && <Loader size={16} mono />}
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
}: InputHTMLAttributes<HTMLInputElement> & {
  label: string;
  hint?: ReactNode;
}) {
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

export function TextArea({
  label,
  className,
  ...rest
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string }) {
  const id = useId();
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1.5 block text-[13px] text-mute">
        {label}
      </label>
      <textarea
        id={id}
        rows={4}
        className="block w-full resize-y rounded-lg border border-line bg-panel px-3.5 py-2.5 text-sm text-paper placeholder:text-dim focus:border-fit focus:outline-none"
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
export function Command({ text }: { text: string }) {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-line bg-panel py-1.5 pl-3.5 pr-1.5">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap font-mono text-[13px] text-paper [scrollbar-width:none]">
        <span className="select-none text-dim">$ </span>
        {text}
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
  children,
}: {
  title: string;
  onClose: () => void;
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
        className="max-h-full w-full max-w-md overflow-y-auto rounded-2xl border border-line bg-ink p-5"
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

/**
 * Asks before doing something that can't be taken back. `disabled` holds the button back until
 * it's confirmed. What `onConfirm` throws is shown, and the dialog stays open.
 */
export function Confirm({
  title,
  confirm,
  variant = "primary",
  disabled,
  onConfirm,
  onClose,
  children,
}: {
  title: string;
  confirm: string;
  variant?: "primary" | "danger";
  disabled?: boolean;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  children?: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  return (
    <Dialog title={title} onClose={onClose}>
      <form
        className="space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          if (disabled || busy) return;
          setBusy(true);
          setError(null);
          onConfirm().catch((err) => {
            setError(errorMessage(err));
            setBusy(false);
          });
        }}
      >
        {children}
        <ErrorText>{error}</ErrorText>
        <div className="flex gap-2">
          <Button variant="quiet" full onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant={variant}
            full
            busy={busy}
            disabled={disabled}
          >
            {confirm}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Asks before deleting something for good. `disabled` holds the button back until it's confirmed. */
export function ConfirmDelete({
  onDelete,
  ...rest
}: {
  title: string;
  confirm: string;
  disabled?: boolean;
  onDelete: () => Promise<void>;
  onClose: () => void;
  children?: ReactNode;
}) {
  return <Confirm variant="danger" onConfirm={onDelete} {...rest} />;
}

export function Loading() {
  return (
    <div
      className="flex justify-center py-24"
      role="status"
      aria-label="Loading"
    >
      <Loader />
    </div>
  );
}

export function errorMessage(err: unknown): string {
  return err instanceof Error && err.message
    ? err.message
    : "We couldn't finish that. Try again.";
}

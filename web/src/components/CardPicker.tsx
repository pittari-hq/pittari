import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Check, ChevronDown, Search } from "lucide-react";
import type { MyCard } from "../api";
import { agentLine } from "./TaskCard";
import { cx } from "./ui";

/** A search box that drops down the person's own task definitions, to pick one. */
export function CardPicker({
  cards,
  value,
  onChange,
}: {
  cards: MyCard[];
  value: MyCard | null;
  onChange: (card: MyCard | null) => void;
}) {
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  /** What has been typed since it opened. Null shows the picked card and every option. */
  const [query, setQuery] = useState<string | null>(null);
  const [active, setActive] = useState(0);

  const words = (query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  const matches = cards.filter((card) => {
    const text =
      `${card.task.title} ${agentLine(card)} ${card.task.languages.join(" ")}`.toLowerCase();
    return words.every((word) => text.includes(word));
  });

  const close = () => {
    setOpen(false);
    setQuery(null);
  };
  const show = () => {
    if (open) return;
    setActive(
      Math.max(
        0,
        cards.findIndex((c) => c.id === value?.id),
      ),
    );
    setOpen(true);
  };
  const pick = (card: MyCard) => {
    onChange(card);
    close();
  };

  useEffect(() => {
    if (!open) return;
    // It sits at the end of a long page, so the list could open below the fold.
    list.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    const outside = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) close();
    };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);

  useEffect(() => {
    if (open)
      document
        .getElementById(`${id}-${active}`)
        ?.scrollIntoView?.({ block: "nearest" });
  }, [open, active, id]);

  return (
    <div
      ref={root}
      className="relative"
      onBlur={(e) => {
        if (!root.current?.contains(e.relatedTarget as Node | null)) close();
      }}
    >
      <Search
        className="pointer-events-none absolute left-3.5 top-3.5 size-4 text-dim"
        aria-hidden
      />
      <input
        role="combobox"
        aria-label="Choose a task definition"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={
          open && matches[active] ? `${id}-${active}` : undefined
        }
        autoComplete="off"
        spellCheck={false}
        placeholder="Search your task definitions"
        value={query ?? value?.task.title ?? ""}
        onFocus={(e) => {
          e.target.select();
          show();
        }}
        onClick={show}
        onChange={(e) => {
          setOpen(true);
          setQuery(e.target.value);
          setActive(0);
          if (!e.target.value) onChange(null);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            if (!open) return show();
            if (matches.length === 0) return;
            const step = e.key === "ArrowDown" ? 1 : -1;
            setActive((active + step + matches.length) % matches.length);
          } else if (e.key === "Enter" && open) {
            e.preventDefault();
            if (matches[active]) pick(matches[active]);
          } else if (e.key === "Escape" && open) {
            close();
          }
        }}
        className="h-11 w-full truncate rounded-lg border border-line bg-panel pl-10 pr-10 text-sm text-paper placeholder:text-dim focus:border-fit focus:outline-none"
      />
      <ChevronDown
        className={cx(
          "pointer-events-none absolute right-3.5 top-3.5 size-4 text-dim transition-transform",
          open && "rotate-180",
        )}
        aria-hidden
      />
      {open && (
        <div
          ref={list}
          className="absolute inset-x-0 top-full z-20 mt-1.5 max-h-72 scroll-mb-6 overflow-y-auto rounded-xl border border-line bg-panel shadow-xl shadow-black/40"
        >
          {matches.length === 0 && (
            <div className="flex items-center justify-between gap-4 px-4 py-3.5 text-sm text-mute">
              {cards.length === 0 ? (
                <>
                  No task definitions yet
                  <Link to="/" className="text-paper hover:underline">
                    Your profile
                  </Link>
                </>
              ) : (
                "No matching task definitions"
              )}
            </div>
          )}
          <ul
            id={`${id}-list`}
            role="listbox"
            aria-label="Your task definitions"
          >
            {matches.map((card, i) => (
              <li
                key={card.id}
                id={`${id}-${i}`}
                role="option"
                aria-selected={card.id === value?.id}
                // Keeps focus in the search box, so picking doesn't count as leaving it.
                onMouseDown={(e) => e.preventDefault()}
                onMouseMove={() => setActive(i)}
                onClick={() => pick(card)}
                className={cx(
                  "flex cursor-pointer items-center justify-between gap-3 px-4 py-3",
                  i === active && "bg-raise",
                )}
              >
                <span className="min-w-0">
                  <span className="block text-sm text-paper">
                    {card.task.title}
                  </span>
                  <span className="mt-0.5 block text-[13px] text-mute">
                    {agentLine(card)}
                  </span>
                </span>
                {card.id === value?.id && (
                  <Check className="size-4 shrink-0 text-ok" aria-hidden />
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

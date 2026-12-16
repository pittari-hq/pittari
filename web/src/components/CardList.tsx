import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { TaskCard as Card } from "../api";
import { cardPath } from "../lib/routes";
import { TaskCard } from "./TaskCard";

/** Compact cards, in the order given. `linked` makes each one a link to its page. */
export function CardList<T extends Card>({
  cards,
  linked,
  note,
}: {
  cards: T[];
  linked?: boolean;
  /** A small extra at the end of each card, such as its number of requests. */
  note?: (card: T) => ReactNode;
}) {
  return (
    <ul className="space-y-3">
      {cards.map((card) => {
        const row = <TaskCard card={card} size="compact" note={note?.(card)} />;
        return (
          <li key={card.id}>
            {linked ? (
              <Link
                to={cardPath(card.id)}
                className="block rounded-xl [&>article>div]:transition-colors hover:[&>article>div]:border-dim"
              >
                {row}
              </Link>
            ) : (
              row
            )}
          </li>
        );
      })}
    </ul>
  );
}

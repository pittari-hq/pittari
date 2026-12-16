// Edit mode, for local development only (loaded from main.tsx when import.meta.env.DEV).
// A switch at the bottom of the page: with it on, click any text, type, and press Enter.
// The change goes to the dev server (editMode.ts beside vite.config.ts), which writes it to
// the file the text came from. Esc cancels. Styles are inline so nothing here reaches the site's CSS.

const ON_KEY = "pittari-edit-mode";
const ACCENT = "#9aa8ff";
const INK = "#0f1012";

type Reply = { error?: string; count?: number; where?: string[] };

const send = (
  old: string,
  next: string,
  all = false,
): Promise<{ status: number; body: Reply }> =>
  fetch("/__pittari/edit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ old, new: next, all }),
  }).then(async (r) => ({ status: r.status, body: (await r.json()) as Reply }));

const textNodes = (el: Element) => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  while (walker.nextNode()) nodes.push(walker.currentNode as Text);
  return nodes;
};

/** A piece of text the element held when editing began. `gone`: its node has since left the element. */
export interface Piece {
  old: string;
  parent: unknown;
  gone: boolean;
}

/** A piece of text the element holds now. `piece` is the one it began as, when it is the same node. */
export interface Found {
  piece: number | null;
  parent: unknown;
  text: string;
}

const blank = (text: string) => text.trim() === "";

/**
 * What changed, as [old, new] pairs, one for each piece of source text. Typing can merge,
 * split, replace or remove the nodes an element's text came in, so text in a node that is
 * new goes to the piece beside it, and a piece whose node is gone and left no text is "".
 */
export function changes(
  pieces: Piece[],
  found: Found[],
): Array<[string, string]> {
  const owner = found.map((f) => f.piece);
  const beside = (i: number, j: number) =>
    found[j] !== undefined &&
    found[j].parent === found[i].parent &&
    owner[j] !== null;
  const claimed = new Set(owner.filter((k) => k !== null));

  for (let pass = 0; pass < 2; pass++) {
    // Text beside a piece, in the same element, belongs to it.
    for (let i = 0; i < found.length; i++)
      if (owner[i] === null && beside(i, i - 1)) owner[i] = owner[i - 1];
    for (let i = found.length - 1; i >= 0; i--)
      if (owner[i] === null && beside(i, i + 1)) owner[i] = owner[i + 1];
    // Text alone in its element takes the place of a piece that was there and is gone.
    for (let i = 0; i < found.length; i++) {
      if (owner[i] !== null) continue;
      const k = pieces.findIndex(
        (p, k) =>
          p.gone &&
          p.parent === found[i].parent &&
          !blank(p.old) &&
          !claimed.has(k),
      );
      if (k !== -1) claimed.add((owner[i] = k));
    }
  }
  // Anything left goes with the text before it, or after it.
  for (let i = 0; i < found.length; i++)
    if (owner[i] === null && i > 0) owner[i] = owner[i - 1];
  for (let i = found.length - 1; i >= 0; i--)
    if (owner[i] === null && i < found.length - 1) owner[i] = owner[i + 1];

  const now = pieces.map(() => "");
  found.forEach((f, i) => {
    const k = owner[i];
    if (k !== null) now[k] += f.text;
  });

  // A space between two elements is written in the page's code, not its copy. Words typed
  // into it go to the copy beside it.
  pieces.forEach((piece, k) => {
    if (!blank(piece.old) || blank(now[k])) return;
    const near = (j: number) =>
      pieces[j] !== undefined &&
      !blank(pieces[j].old) &&
      pieces[j].parent === piece.parent;
    if (near(k - 1)) now[k - 1] += now[k].trimEnd();
    else if (near(k + 1)) now[k + 1] = now[k].trimStart() + now[k + 1];
    else {
      const j = pieces.findIndex((p) => !blank(p.old));
      if (j !== -1) now[j] = j < k ? now[j] + now[k] : now[k] + now[j];
    }
  });

  const pairs: Array<[string, string]> = [];
  pieces.forEach((piece, k) => {
    const next = now[k].replace(/\u00a0/g, " ");
    if (!blank(piece.old) && next !== piece.old) pairs.push([piece.old, next]);
  });
  return pairs;
}

export function startEditMode() {
  let on = sessionStorage.getItem(ON_KEY) === "1";
  let hovered: HTMLElement | null = null;
  let editing: {
    el: HTMLElement;
    before: Array<{ node: Text; parent: Node | null; old: string }>;
  } | null = null;

  const bar = document.createElement("div");
  bar.style.cssText = `position:fixed;left:50%;transform:translateX(-50%);bottom:16px;z-index:2147483647;display:flex;align-items:center;gap:8px;padding:5px;border-radius:999px;background:#202226;border:1px solid #2b2d32;color:#efede7;font:500 13px/1 system-ui,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.4)`;
  const button = (label: string) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.style.cssText =
      "all:unset;cursor:pointer;padding:8px 12px;border-radius:999px;font:inherit;color:inherit";
    return b;
  };
  const toggle = button("");
  const note = document.createElement("span");
  note.style.cssText = "display:none;padding-right:10px;color:#92949b";
  const yes = button("Change all");
  const no = button("Cancel");
  yes.style.background = ACCENT;
  yes.style.color = INK;
  no.style.background = "rgba(255,255,255,.12)";
  bar.append(toggle, note, yes, no);

  const paint = () => {
    toggle.textContent = on ? "Editing text" : "Edit text";
    toggle.style.background = on ? ACCENT : "transparent";
    toggle.style.color = on ? INK : "inherit";
    toggle.setAttribute("aria-pressed", String(on));
  };
  let noteTimer = 0;
  /** A word or two beside the switch, and with `ask`, the two buttons. */
  const say = (text: string, ask = false, title = "") => {
    window.clearTimeout(noteTimer);
    note.textContent = text;
    note.title = title;
    note.style.display = text ? "inline" : "none";
    yes.style.display = no.style.display = ask ? "inline-block" : "none";
    if (text && !ask) noteTimer = window.setTimeout(() => say(""), 2400);
  };
  say("");
  paint();

  const outline = (el: HTMLElement | null, style: string) => {
    if (el) el.style.outline = style;
  };

  /** The element whose text a click would edit: the one under the pointer, if it holds text of its own. */
  const target = (node: EventTarget | null) => {
    if (!(node instanceof HTMLElement) || bar.contains(node)) return null;
    if (node.closest("input, textarea, select, svg, [contenteditable]"))
      return null;
    return [...node.childNodes].some(
      (n) => n.nodeType === Node.TEXT_NODE && n.nodeValue?.trim(),
    )
      ? node
      : null;
  };

  const stop = () => {
    if (!editing) return;
    editing.el.removeAttribute("contenteditable");
    outline(editing.el, "");
    editing = null;
  };

  /** Reloading puts back whatever was typed and not saved, and shows what was. */
  const reload = () => window.location.reload();

  const commit = async () => {
    if (!editing) return;
    const { el, before } = editing;
    const changed = changes(
      before.map((b) => ({
        old: b.old,
        parent: b.parent,
        gone: !el.contains(b.node),
      })),
      textNodes(el).map((node) => {
        const piece = before.findIndex((b) => b.node === node);
        return {
          piece: piece === -1 ? null : piece,
          parent: node.parentNode,
          text: node.data,
        };
      }),
    );
    stop();
    if (!changed.length) return;

    for (const [old, next] of changed) {
      const { status, body } = await send(old, next);
      if (status === 409) {
        const all = await new Promise<boolean>((resolve) => {
          say(`In ${body.count} places`, true, (body.where ?? []).join("\n"));
          yes.onclick = () => resolve(true);
          no.onclick = () => resolve(false);
        });
        say("");
        if (!all || (await send(old, next, true)).status !== 200)
          return reload();
      } else if (status !== 200) {
        say(
          status === 404 ? "Not editable here" : "Not saved",
          false,
          (body.where ?? []).join("\n"),
        );
        return window.setTimeout(reload, 1200);
      }
    }
    say("Saved");
    window.setTimeout(reload, 350);
  };

  toggle.onclick = () => {
    on = !on;
    sessionStorage.setItem(ON_KEY, on ? "1" : "0");
    outline(hovered, "");
    hovered = null;
    paint();
  };

  document.addEventListener(
    "mouseover",
    (e) => {
      if (!on || editing) return;
      outline(hovered, "");
      hovered = target(e.target);
      outline(hovered, `1px dashed ${ACCENT}`);
    },
    true,
  );

  // With edit mode on, a click edits; it does not follow the link or press the button it lands on.
  document.addEventListener(
    "click",
    (e) => {
      if (!on || (e.target instanceof Node && bar.contains(e.target))) return;
      e.preventDefault();
      e.stopPropagation();
      if (editing?.el.contains(e.target as Node)) return;
      const el = target(e.target);
      if (editing) void commit();
      if (!el) return;
      editing = {
        el,
        before: textNodes(el).map((node) => ({
          node,
          parent: node.parentNode,
          old: node.data,
        })),
      };
      el.setAttribute("contenteditable", "plaintext-only");
      outline(el, `2px solid ${ACCENT}`);
      el.focus();
      const caret = document.caretRangeFromPoint?.(e.clientX, e.clientY);
      if (caret) {
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(caret);
      }
    },
    true,
  );

  document.addEventListener(
    "keydown",
    (e) => {
      if (!editing) return;
      e.stopPropagation();
      if (e.key === "Enter") {
        e.preventDefault();
        void commit();
      } else if (e.key === "Escape") {
        e.preventDefault();
        reload();
      }
    },
    true,
  );
  // A space typed into a button's label would otherwise press the button.
  document.addEventListener(
    "keyup",
    (e) => editing && (e.preventDefault(), e.stopPropagation()),
    true,
  );
  document.addEventListener(
    "focusout",
    (e) => editing && e.target === editing.el && void commit(),
    true,
  );

  document.body.append(bar);
}

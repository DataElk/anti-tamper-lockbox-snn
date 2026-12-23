import { useEffect, useRef, useState } from "react";

type Command = {
  label: string;
  shortcut?: string;
  run: () => void;
  disabled?: boolean;
  checked?: boolean;
};
type Menu = { label: string; items: Command[] };

export function MenuBar({ menus }: { menus: Menu[] }) {
  const bar = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(-1);
  const triggers = useRef<(HTMLButtonElement | null)[]>([]);
  function close() {
    triggers.current[open]?.focus();
    setOpen(-1);
  }
  useEffect(() => {
    if (open < 0) return;
    const outside = (e: PointerEvent) => {
      if (!bar.current?.contains(e.target as Node)) setOpen(-1);
    };
    function blur() {
      setOpen(-1);
    }
    document.addEventListener("pointerdown", outside);
    window.addEventListener("blur", blur);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("blur", blur);
    };
  }, [open]);
  function move(step: number) {
    const items = Array.from(
      bar.current!.querySelectorAll<HTMLButtonElement>(
        "[role=menu] button:enabled",
      ),
    );
    if (!items.length) return;
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    items[
      current < 0
        ? step > 0
          ? 0
          : items.length - 1
        : (current + step + items.length) % items.length
    ].focus();
  }
  return (
    <div
      className="menubar"
      ref={bar}
      role="menubar"
      aria-label="Application"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setOpen(-1);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open >= 0) close();
        else if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
          const index =
            open >= 0
              ? open
              : triggers.current.indexOf(
                  document.activeElement as HTMLButtonElement,
                );
          const next =
            (index + (e.key === "ArrowLeft" ? -1 : 1) + menus.length) %
            menus.length;
          triggers.current[next]?.focus();
          if (open >= 0) setOpen(next);
        } else if (["ArrowUp", "ArrowDown"].includes(e.key)) {
          const step = e.key === "ArrowUp" ? -1 : 1;
          if (open < 0) {
            setOpen(
              triggers.current.indexOf(
                document.activeElement as HTMLButtonElement,
              ),
            );
            requestAnimationFrame(() => move(step));
          } else move(step);
        } else return;
        e.preventDefault();
        e.stopPropagation();
      }}
    >
      {menus.map(({ label, items }, i) => (
        <div key={label} className="menu">
          <button
            ref={(el) => {
              triggers.current[i] = el;
            }}
            role="menuitem"
            aria-haspopup="menu"
            aria-expanded={open === i}
            onMouseEnter={() => {
              if (open >= 0 && open !== i) {
                triggers.current[i]?.focus();
                setOpen(i);
              }
            }}
            onClick={() => setOpen(open === i ? -1 : i)}
          >
            {label}
          </button>
          {open === i && (
            <div className="menu-list" role="menu" aria-label={label}>
              {items.map((item) => (
                <button
                  key={item.label}
                  role={
                    item.checked === undefined ? "menuitem" : "menuitemcheckbox"
                  }
                  aria-checked={item.checked}
                  disabled={item.disabled}
                  onClick={() => {
                    // close menu first so spacebar works for capture
                    setOpen(-1);
                    item.run();
                  }}
                >
                  <span aria-hidden="true">{item.checked ? "✓" : ""}</span>
                  {item.label}
                  <kbd>{item.shortcut}</kbd>
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

export function Help({ close }: { close: () => void }) {
  const panel = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    panel.current?.showModal();
  }, []);
  return (
    <dialog
      className="settings help"
      ref={panel}
      onCancel={close}
      aria-label="Workstation help"
    >
      <header>
        <h2>Workstation help</h2>
        <button className="end" onClick={close}>
          Close
        </button>
      </header>
      <p>
        Drag to orbit the lockbox and scroll to zoom. Hover over either plot for
        synchronized readings. Reset in Device Simulator clears only the local
        preview.
      </p>
      <dl>
        {[
          ["1 / 2", "Live Demo / Dataset Capture"],
          ["Ctrl+K", "Hardware and source settings"],
          ["G", "Toggle golden replay"],
          ["R", "Tare display"],
          ["L", "Toggle Force Locked (host only)"],
          ["Space", "Start or halt capture"],
          ["A / S / D / F", "Knock / slide / pry / saw while paused"],
          ["Backspace", "Discard last take and pause guided capture"],
        ].map(([key, label]) => (
          <div key={key}>
            <dt>{label}</dt>
            <dd>{key}</dd>
          </div>
        ))}
      </dl>
      <p>
        Select the S3 receiver for live samples. A direct C3 dataset port takes
        precedence if selected. With S3 USB connected, Escalate and Yes control
        the desk alarm. Force Locked changes only the host preview.
      </p>
    </dialog>
  );
}

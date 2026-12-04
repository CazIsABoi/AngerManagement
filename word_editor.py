"""Word list window: turn whole pools or single words on/off, search, add your own words, test a sentence."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import slur_detector as sd_mod

BG, PANEL, FG, DIM = "#1e1f24", "#2a2c33", "#e8e8ea", "#9a9ca5"
GREEN, RED = "#3ecf6e", "#eb5757"
ON, OFF = "✔", "✖"   # check mark / cross


class WordListWindow(tk.Toplevel):
    """`app` needs: settings (dict), save_settings(), reload_words(), log."""

    def __init__(self, app, app_dir: Path):
        super().__init__(app.root)
        self.app, self.app_dir = app, app_dir
        self.title("Anger Management - Word list")
        self.configure(bg=BG)
        self.geometry("720x640")
        self.minsize(600, 480)
        self.custom, self.removed = sd_mod.read_word_file(app_dir)
        self.builtin = sd_mod.builtin_lists()

        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)

        # ---- pools
        ttk.Label(f, text="Word pools", style="Head.TLabel").pack(anchor="w")
        ttk.Label(f, text="Turn a whole group on or off. Words in a pool that's off are never caught.",
                  style="Dim.TLabel").pack(anchor="w")
        pf = ttk.Frame(f)
        pf.pack(fill="x", pady=(4, 8))
        self.pool_vars: dict[str, tk.BooleanVar] = {}
        self.pool_checks: dict[str, ttk.Checkbutton] = {}
        pools = self._pools()
        for n, (pid, name) in enumerate(sd_mod.POOLS):
            v = tk.BooleanVar(value=pools[pid])
            self.pool_vars[pid] = v
            cb = ttk.Checkbutton(pf, variable=v, command=lambda p=pid: self._pool_toggled(p))
            cb.grid(row=n // 3, column=n % 3, sticky="w", padx=(0, 18), pady=1)
            self.pool_checks[pid] = cb
        self._label_pools()

        # ---- search
        sf = ttk.Frame(f)
        sf.pack(fill="x", pady=(4, 4))
        ttk.Label(sf, text="Search:").pack(side="left")
        self.v_search = tk.StringVar()
        self.v_search.trace_add("write", lambda *_: self._refresh())
        e = ttk.Entry(sf, textvariable=self.v_search, width=22)
        e.pack(side="left", padx=6)
        e.focus_set()
        ttk.Label(sf, text="Pool:").pack(side="left", padx=(8, 0))
        self.v_pool_filter = tk.StringVar(value="All pools")
        cb = ttk.Combobox(sf, textvariable=self.v_pool_filter, state="readonly", width=20,
                          values=["All pools"] + [n for _, n in sd_mod.POOLS])
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self._refresh())
        self.v_show = tk.StringVar(value="All")
        cb = ttk.Combobox(sf, textvariable=self.v_show, state="readonly", width=6, values=["All", "On", "Off"])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._refresh())
        self.v_mask = tk.BooleanVar(value=False)
        ttk.Checkbutton(sf, text="Hide words", variable=self.v_mask, command=self._refresh).pack(side="right")

        # ---- table
        tf = ttk.Frame(f)
        tf.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tf, columns=("on", "word", "match", "pool"), show="headings", selectmode="extended")
        for c, t, w, anchor in (("on", "On", 46, "center"), ("word", "Word", 200, "w"),
                                ("match", "Matches", 150, "w"), ("pool", "Pool", 170, "w")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=anchor, stretch=c == "word")
        self.tree.tag_configure("off", foreground=DIM)
        self.tree.tag_configure("pooloff", foreground="#5d5f66")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._toggle_selected())
        self.tree.bind("<space>", lambda e: self._toggle_selected())
        self.tree.bind("<Delete>", lambda e: self._delete_selected())
        self.count_label = ttk.Label(f, style="Dim.TLabel")
        self.count_label.pack(anchor="w", pady=(2, 0))

        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=(4, 0))
        ttk.Button(bf, text="Turn on", command=lambda: self._set_selected(True)).pack(side="left")
        ttk.Button(bf, text="Turn off", command=lambda: self._set_selected(False)).pack(side="left", padx=4)
        ttk.Button(bf, text="All shown on", command=lambda: self._set_shown(True)).pack(side="left", padx=(12, 0))
        ttk.Button(bf, text="All shown off", command=lambda: self._set_shown(False)).pack(side="left", padx=4)
        ttk.Button(bf, text="Delete my word", command=self._delete_selected).pack(side="right")
        ttk.Label(f, text="Double-click or press Space to switch a word on/off. Select several with Ctrl/Shift.",
                  style="Dim.TLabel").pack(anchor="w")

        # ---- add
        af = ttk.Frame(f)
        af.pack(fill="x", pady=(10, 0))
        ttk.Label(af, text="Add a word:").pack(side="left")
        self.v_new = tk.StringVar()
        ne = ttk.Entry(af, textvariable=self.v_new, width=20)
        ne.pack(side="left", padx=6)
        ne.bind("<Return>", lambda e: self._add())
        self.v_prefix = tk.BooleanVar(value=False)
        ttk.Checkbutton(af, text="also words that start with it", variable=self.v_prefix).pack(side="left")
        ttk.Button(af, text="Add", command=self._add).pack(side="left", padx=6)

        # ---- test
        xf = ttk.Frame(f)
        xf.pack(fill="x", pady=(10, 0))
        ttk.Label(xf, text="Test a sentence:").pack(side="left")
        self.v_test = tk.StringVar()
        self.v_test.trace_add("write", lambda *_: self._run_test())
        ttk.Entry(xf, textvariable=self.v_test).pack(side="left", fill="x", expand=True, padx=6)
        self.test_label = tk.Label(f, text="Type something to see what would be caught.", bg=BG, fg=DIM,
                                   font=("Segoe UI", 9), anchor="w")
        self.test_label.pack(fill="x", pady=(2, 0))

        bot = ttk.Frame(f)
        bot.pack(fill="x", pady=(10, 0))
        ttk.Button(bot, text="Reset to defaults", command=self._reset).pack(side="left")
        ttk.Button(bot, text="Open text file", command=self._open_file).pack(side="left", padx=6)
        ttk.Button(bot, text="Close", command=self.destroy).pack(side="right")
        self._refresh()

    # ---------------------------------------------------------------- data
    def _pools(self) -> dict[str, bool]:
        s = self.app.settings
        return sd_mod.effective_pools(s["slur_languages"], s["slur_swears"], s.get("word_pools"))

    def _rows(self) -> list[tuple[str, str]]:
        return [(p, w) for p, ws in self.builtin.items() for w in ws] + [("custom", w) for w in self.custom]

    def _label_pools(self) -> None:
        for pid, name in sd_mod.POOLS:
            words = self.custom if pid == "custom" else self.builtin.get(pid, [])
            on = sum(1 for w in words if w not in self.removed)
            self.pool_checks[pid].configure(text=f"{name} ({on}/{len(words)})")

    def _save(self) -> None:
        try:
            sd_mod.write_word_file(self.app_dir, self.custom, self.removed)
        except OSError as e:
            messagebox.showerror("Word list", f"Couldn't save the word list:\n{e}", parent=self)
            return
        self.app.save_settings()
        self.app.reload_words()
        self._label_pools()
        self._run_test()

    # ---------------------------------------------------------------- table
    def _display(self, w: str) -> str:
        return sd_mod.mask(w.rstrip("*")) + ("*" if w.endswith("*") else "") if self.v_mask.get() else w

    def _refresh(self) -> None:
        q = self.v_search.get().strip().lower()
        pool_name = self.v_pool_filter.get()
        show = self.v_show.get()
        pools = self._pools()
        self.tree.delete(*self.tree.get_children())
        shown = 0
        for pool, w in self._rows():
            name = sd_mod.POOL_NAMES.get(pool, pool)
            if pool_name != "All pools" and name != pool_name:
                continue
            if q and q not in w:
                continue
            on = w not in self.removed
            if (show == "On" and not on) or (show == "Off" and on):
                continue
            match = f"starts with \"{self._display(w)[:-1]}\"" if w.endswith("*") else "exact word"
            tag = "pooloff" if not pools.get(pool) else ("" if on else "off")
            self.tree.insert("", "end", iid=f"{pool}|{w}", values=(ON if on else OFF, self._display(w), match, name), tags=(tag,))
            shown += 1
        active = len(sd_mod.active_entries(self.app_dir, pools))
        self.count_label.configure(text=f"Showing {shown} words. {active} are active (word on and its pool on).")

    def _selected_words(self) -> list[tuple[str, str]]:
        return [tuple(i.split("|", 1)) for i in self.tree.selection()]

    def _apply(self, words: list[tuple[str, str]], on: bool) -> None:
        for _, w in words:
            if on:
                self.removed.discard(w)
            else:
                self.removed.add(w)
        sel = self.tree.selection()
        self._save()
        self._refresh()
        keep = [i for i in sel if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
            self.tree.see(keep[0])

    def _toggle_selected(self) -> None:
        words = self._selected_words()
        if words:
            self._apply(words, any(w in self.removed for _, w in words))

    def _set_selected(self, on: bool) -> None:
        self._apply(self._selected_words(), on)

    def _set_shown(self, on: bool) -> None:
        self._apply([tuple(i.split("|", 1)) for i in self.tree.get_children()], on)

    # ---------------------------------------------------------------- pools
    def _pool_toggled(self, pid: str) -> None:
        s = self.app.settings
        overrides = dict(s.get("word_pools") or {})
        overrides[pid] = self.pool_vars[pid].get()
        defaults = sd_mod.default_pools(s["slur_languages"], s["slur_swears"])
        s["word_pools"] = {k: v for k, v in overrides.items() if defaults.get(k) != v}   # store only real changes
        self._save()
        self._refresh()

    def _reset(self) -> None:
        if not messagebox.askyesno("Word list", "Turn every built-in word back on and reset the pools to match your "
                                   "languages? Your own words are kept.", parent=self):
            return
        self.removed = {w for w in self.removed if w in self.custom}
        self.app.settings["word_pools"] = {}
        pools = self._pools()
        for pid, v in self.pool_vars.items():
            v.set(pools[pid])
        self._save()
        self._refresh()

    # ---------------------------------------------------------------- custom words
    def _add(self) -> None:
        w = self.v_new.get().strip().lower().rstrip("*")
        if not w or " " in w or w.startswith(("-", "#")):
            messagebox.showinfo("Word list", "Type a single word (no spaces).", parent=self)
            return
        entry = w + "*" if self.v_prefix.get() else w
        if entry in self.custom or any(entry in ws for ws in self.builtin.values()):
            self.removed.discard(entry)   # already known: just make sure it's on
        else:
            self.custom.append(entry)
        if not self.pool_vars["custom"].get():
            self.pool_vars["custom"].set(True)
            self._pool_toggled("custom")
        self.v_new.set("")
        self.v_search.set("")
        self._save()
        self._refresh()
        iid = next((i for i in self.tree.get_children() if i.endswith("|" + entry)), None)
        if iid:
            self.tree.selection_set(iid)
            self.tree.see(iid)

    def _delete_selected(self) -> None:
        mine = [w for p, w in self._selected_words() if p == "custom"]
        if not mine:
            messagebox.showinfo("Word list", "Only your own words (pool \"My words\") can be deleted. "
                                "Turn built-in words off instead.", parent=self)
            return
        for w in mine:
            if w in self.custom:
                self.custom.remove(w)
            self.removed.discard(w)
        self._save()
        self._refresh()

    def _open_file(self) -> None:
        import os
        try:
            os.startfile(str(self.app_dir / sd_mod.WORD_FILE))  # type: ignore[attr-defined]
        except Exception:
            pass
        if messagebox.askokcancel("Word list", "Edit and save the text file, then click OK to reload it.", parent=self):
            self.custom, self.removed = sd_mod.read_word_file(self.app_dir)
            self.app.reload_words()
            self._label_pools()
            self._refresh()

    # ---------------------------------------------------------------- test
    def _run_test(self) -> None:
        text = self.v_test.get()
        if not text.strip():
            self.test_label.configure(text="Type something to see what would be caught.", fg=DIM)
            return
        m = sd_mod.WordMatcher(sd_mod.active_entries(self.app_dir, self._pools()))
        hits = m.find(text)
        if hits:
            shown = ", ".join(sd_mod.mask(h) if self.v_mask.get() else h for h in hits)
            self.test_label.configure(text=f"Would be caught: {shown}", fg=RED)
        else:
            self.test_label.configure(text="Nothing would be caught.", fg=GREEN)

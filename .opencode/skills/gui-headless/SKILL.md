---
name: Headless GUI Test
description: Drive the tkinter app without a visible window to test download and PDF flows
---

Pattern:

- `app = App()`, then `app.withdraw()`.
- Set the relevant `tk.StringVar` / `BooleanVar` values directly.
- Call `app._start()`, then `app.worker.join()`.
- Call `app._drain_queue()`.
- Assert on `app.status_var.get()` and the log widget text (tag strings
  `ok` / `fail` / `skip`).

Rules:

- Never call `mainloop()` in a test.
- Join the worker before draining, or assertions race the queue.
- Restore changed defaults (save dir, card backs, Cricut) after the test.

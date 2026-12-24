"""Interactive timeline with background inspection and read-only AI investigation."""

from __future__ import annotations

import io
from pathlib import Path

from rich.console import Console
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)
from textual.worker import get_current_worker

from chronos.agent.archaeologist import AgentError, investigate
from chronos.agent.commands import render_report
from chronos.agent.config import load_settings
from chronos.agent.tools import InvestigationTools
from chronos.security.redactor import redact_text
from chronos.storage.db import get_db_path
from chronos.tui.timeline import (
    TimelineData,
    TimelineEntry,
    inspect_entry,
    load_timeline,
)


class TimelineItem(ListItem):
    def __init__(self, entry: TimelineEntry) -> None:
        self.entry = entry
        label = f"{entry.timestamp:%m-%d %H:%M}  {entry.label}"
        super().__init__(
            Label(Text(label, style="red" if entry.kind == "failure" else ""))
        )


class TimelineList(ListView):
    BINDINGS = [("home", "first", "First"), ("end", "last", "Latest")]

    def action_first(self) -> None:
        if self.children:
            self.index = 0

    def action_last(self) -> None:
        if self.children:
            self.index = len(self.children) - 1


class ChronosApp(App[None]):
    TITLE = "Chronos · Development timeline"
    CSS = """
    #body { height: 1fr; }
    #timeline-pane { width: 38%; min-width: 26; border-right: solid $primary; }
    #timeline-title { height: 1; text-style: bold; padding: 0 1; }
    #timeline { height: 1fr; }
    #timeline ListItem { height: auto; min-height: 2; padding: 0 1; }
    #timeline Label { width: 1fr; }
    #inspector { width: 1fr; }
    #note { height: auto; max-height: 3; color: $text-muted; padding: 0 1; }
    #diff-content, #env-content { height: auto; padding: 1 2; }
    #chat-log { height: 1fr; }
    #ask-row { height: 3; }
    #question { width: 1fr; }
    #ask { width: 10; min-width: 10; }
    #ai-status { height: auto; max-height: 3; color: $text-muted; }
    TabPane { padding: 0 1; }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("a", "focus_question", "Ask AI"),
    ]

    def __init__(
        self, *, db_path: Path | None = None, repo: Path | None = None
    ) -> None:
        super().__init__()
        self.database = (db_path or get_db_path()).expanduser().resolve()
        self.repo = repo.expanduser().resolve() if repo else None
        self.entries: list[TimelineEntry] = []
        self.selected: TimelineEntry | None = None
        self.asking = False
        self._generation = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Loading timeline…", id="note", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="timeline-pane"):
                yield Static("Timeline · ↑/↓ to inspect", id="timeline-title")
                yield TimelineList(id="timeline")
            with TabbedContent(id="inspector"):
                with TabPane("Diffs", id="diffs"):
                    with VerticalScroll():
                        yield Static(
                            "Select a timeline entry.", id="diff-content", markup=False
                        )
                with TabPane("Env Drift", id="env"):
                    with VerticalScroll():
                        yield Static(
                            "Select a snapshot to inspect its environment.",
                            id="env-content",
                            markup=False,
                        )
                with TabPane("Ask AI", id="ai"):
                    yield RichLog(
                        id="chat-log", wrap=True, markup=False, highlight=False
                    )
                    yield Static(
                        "Ask about the selected entry. "
                        "Suggested fixes are never executed here.",
                        id="ai-status",
                        markup=False,
                    )
                    with Horizontal(id="ask-row"):
                        yield Input(
                            placeholder="Why did this start failing?",
                            id="question",
                            max_length=10000,
                        )
                        yield Button("Ask", id="ask", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self.action_refresh()
        self.query_one("#timeline", ListView).focus()

    def action_refresh(self) -> None:
        self._generation += 1
        self._load(self._generation)

    @work(thread=True, exclusive=True, group="load")
    def _load(self, generation: int) -> None:
        worker = get_current_worker()
        try:
            data = load_timeline(self.database, self.repo)
        except Exception:
            data = TimelineData(
                [],
                "Unable to read the timeline. Check database schema and permissions.",
            )
        if not worker.is_cancelled:
            self.call_from_thread(self._apply_timeline, generation, data)

    async def _apply_timeline(self, generation: int, data: TimelineData) -> None:
        if generation != self._generation:
            return
        selected_key = self.selected.key if self.selected else None
        self.workers.cancel_group(self, "inspection")
        self.entries = data.entries
        self.selected = None
        timeline = self.query_one("#timeline", ListView)
        await timeline.clear()
        await timeline.extend(TimelineItem(entry) for entry in self.entries)
        self.query_one("#note", Static).update(Text(data.note))
        if self.entries:
            timeline.index = next(
                (
                    index
                    for index, entry in enumerate(self.entries)
                    if entry.key == selected_key
                ),
                len(self.entries) - 1,
            )
        else:
            self.query_one("#diff-content", Static).update("No entry selected.")
            self.query_one("#env-content", Static).update(
                "No recorded environment to inspect."
            )

    @on(ListView.Highlighted, "#timeline")
    def select_entry(self, event: ListView.Highlighted) -> None:
        if not isinstance(event.item, TimelineItem):
            return
        self.selected = event.item.entry
        self.query_one("#diff-content", Static).update("Loading comparison…")
        self.query_one("#env-content", Static).update("Loading environment…")
        self._inspect(self.selected)

    @work(thread=True, exclusive=True, group="inspection")
    def _inspect(self, entry: TimelineEntry) -> None:
        worker = get_current_worker()
        try:
            diff_text, env_text = inspect_entry(self.database, entry)
        except Exception:
            diff_text, env_text = (
                "Unable to inspect this entry. Refresh the timeline and retry.",
                "Environment unavailable.",
            )
        if not worker.is_cancelled:
            self.call_from_thread(self._show_inspection, entry.key, diff_text, env_text)

    def _show_inspection(self, key: str, diff_text: str, env_text: str) -> None:
        if self.selected and self.selected.key == key:
            self.query_one("#diff-content", Static).update(Text(diff_text))
            self.query_one("#env-content", Static).update(Text(env_text))

    def action_focus_question(self) -> None:
        self.query_one("#inspector", TabbedContent).active = "ai"
        self.query_one("#question", Input).focus()

    @on(Input.Submitted, "#question")
    @on(Button.Pressed, "#ask")
    def submit_question(self) -> None:
        question_input = self.query_one("#question", Input)
        question = question_input.value.strip()
        if not question or self.asking:
            return
        self.asking = True
        question_input.value = ""
        question_input.disabled = True
        self.query_one("#ask", Button).disabled = True
        self.query_one("#chat-log", RichLog).write(
            Text(f"You: {redact_text(question)}", style="bold")
        )
        self.query_one("#ai-status", Static).update(
            "Investigating… You can continue browsing the timeline."
        )
        self._ask(question, self.selected)

    @work(thread=True, exclusive=True, group="ai")
    def _ask(self, question: str, selected: TimelineEntry | None) -> None:
        worker = get_current_worker()
        try:
            settings = load_settings()
            repo = self.repo or (selected.repo if selected else None)
            if selected:
                question = (
                    f"Selected {selected.kind} at {selected.timestamp.isoformat()}, "
                    f"snapshot {selected.snapshot_id or 'unknown'}.\n"
                    f"Question: {question}"
                )
            report = investigate(
                question,
                tools=InvestigationTools(db_path=self.database, repo=repo),
                settings=settings,
                on_model=lambda model: self._model_notice(redact_text(model)),
                cancelled=lambda: worker.is_cancelled,
            )
            output = io.StringIO()
            render_report(report, Console(file=output, width=90, color_system=None))
            answer = output.getvalue()
        except AgentError as exc:
            answer = f"Investigation failed: {exc}"
        except Exception:
            answer = (
                "Investigation unavailable. "
                "Check your model configuration and collected data."
            )
        if not worker.is_cancelled:
            self.call_from_thread(self._show_answer, answer)

    def _model_notice(self, model: str) -> None:
        if not get_current_worker().is_cancelled:
            self.call_from_thread(self._set_model_notice, model)

    def _set_model_notice(self, model: str) -> None:
        self.query_one("#ai-status", Static).update(Text(f"Investigating with {model}"))

    def _show_answer(self, answer: str) -> None:
        self.query_one("#chat-log", RichLog).write(Text(answer))
        self.query_one("#ai-status", Static).update(
            "Investigation complete. Suggested fixes were not executed."
        )
        self.asking = False
        self.query_one("#question", Input).disabled = False
        self.query_one("#ask", Button).disabled = False

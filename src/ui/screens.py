"""
Pantallas adicionales para la interfaz (formularios, resultados).
"""
import asyncio
import re
from pathlib import Path

from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.containers import Grid, ItemGrid, Vertical
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import Static, Button, DirectoryTree, Input, ProgressBar, RichLog

from src.executor import SudoPasswordRequired


class AptOutput(Message):
    def __init__(self, line: str) -> None:
        super().__init__()
        self.line = line


class PackageOperationScreen(ModalScreen[list[tuple[str, str]] | None]):
    """Mantiene la autenticación, la salida y el progreso APT dentro de la TUI."""

    DEFAULT_CSS = """
    PackageOperationScreen {
        align: center middle;
    }
    PackageOperationScreen > Vertical {
        width: 94%;
        height: 90%;
        background: $surface;
        border: round $primary;
        padding: 0 1;
    }
    PackageOperationScreen RichLog {
        height: 1fr;
    }
    PackageOperationScreen ProgressBar {
        width: 100%;
    }
    PackageOperationScreen ProgressBar Bar {
        width: 1fr;
    }
    PackageOperationScreen ItemGrid Button {
        width: 100%;
        min-width: 0;
    }
    """
    BINDINGS = [
        Binding("escape", "close_operation", "Volver"),
        Binding("ctrl+q", "close_operation", show=False, priority=True),
    ]

    def __init__(self, module, action: str, params: dict) -> None:
        super().__init__()
        self.module = module
        self.operation = action
        self.params = params
        self.running = True
        self.waiting_for_password = False

    def compose(self):
        title = self.module.actions[self.operation]["description"]
        if self.operation == "install":
            title = f"Instalando {self.params['paquete']}"
        with Vertical():
            yield Static(title, markup=False)
            yield Static("Iniciando APT…", id="apt_status", markup=False)
            yield ProgressBar(show_eta=False, id="apt_progress")
            yield RichLog(id="apt_output", wrap=True, max_lines=3000)
            field = Input(placeholder="Contraseña de sudo", password=True, id="apt_password")
            field.display = False
            yield field
            with ItemGrid(min_column_width=13):
                field_button = Button("Autenticar", id="apt_authenticate", compact=True)
                field_button.display = False
                yield field_button
                yield Button("Volver", id="apt_close", disabled=True, compact=True)

    def on_mount(self) -> None:
        self._execute()

    @work(description="Operación APT")
    async def _execute(self, password: str | None = None) -> None:
        try:
            result = await asyncio.to_thread(
                self.module.execute_action, self.operation,
                {**self.params, "sudo_password": password,
                 "view_output": lambda line: self.post_message(AptOutput(line))},
            )
        except SudoPasswordRequired:
            self.waiting_for_password = True
            status = "Introduce tu contraseña de sudo."
        except (OSError, RuntimeError, ValueError) as error:
            self.query_one("#apt_output", RichLog).write(Text(str(error)))
            status = "APT terminó con errores."
            self.query_one("#apt_progress", ProgressBar).display = False
        else:
            if self.operation == "search":
                self.dismiss(self.module.search_results(result))
                return
            status = result
            self.query_one("#apt_progress", ProgressBar).update(total=100, progress=100)
        self.running = False
        self.query_one("#apt_status", Static).update(status)
        self.query_one("#apt_close", Button).disabled = False
        if self.waiting_for_password:
            field = self.query_one("#apt_password", Input)
            field.display = True
            self.query_one("#apt_authenticate", Button).display = True
            field.focus()

    def on_apt_output(self, event: AptOutput) -> None:
        line = event.line
        progress = re.match(r"^(dlstatus|pmstatus):.*?:([0-9]+(?:\.[0-9]+)?):(.*)$", line)
        if progress:
            if self.running:
                phase = "Descarga" if progress[1] == "dlstatus" else (
                    "Actualización" if self.operation == "update" else "Instalación"
                )
                self.query_one("#apt_status", Static).update(f"{phase} · {progress[3].strip()}")
                self.query_one("#apt_progress", ProgressBar).update(
                    total=100, progress=min(99, float(progress[2])),
                )
        elif line and self.operation != "search" and line != "sudo: a password is required":
            self.query_one("#apt_output", RichLog).write(Text(line))

    def _authenticate(self) -> None:
        if not self.waiting_for_password:
            return
        field = self.query_one("#apt_password", Input)
        password = field.value
        if not password:
            return
        field.clear()
        field.display = False
        self.waiting_for_password = False
        self.running = True
        self.query_one("#apt_authenticate", Button).display = False
        self.query_one("#apt_close", Button).disabled = True
        self.query_one("#apt_status", Static).update("Autenticando con sudo…")
        self._execute(password)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "apt_password":
            self._authenticate()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "apt_authenticate":
            self._authenticate()
        elif event.button.id == "apt_close":
            self.action_close_operation()

    def action_close_operation(self) -> None:
        if not self.running:
            self.dismiss(None)


class PathPicker(ModalScreen[str | None]):
    """Explora archivos o directorios locales desde un formulario."""

    DEFAULT_CSS = """
    PathPicker {
        align: center middle;
    }
    PathPicker > Vertical {
        width: 90%;
        height: 85%;
        background: $surface;
        border: round $primary;
        padding: 0 1;
    }
    PathPicker DirectoryTree {
        height: 1fr;
    }
    PathPicker ItemGrid Button {
        width: 100%;
        min-width: 0;
    }
    """
    BINDINGS = [("escape", "cancel_picker", "Cancelar")]

    def __init__(self, *, directory: bool) -> None:
        super().__init__()
        self.directory = directory
        self.selected_directory: Path | None = None

    def compose(self):
        with Vertical():
            yield Static("Selecciona una carpeta" if self.directory else "Selecciona un archivo")
            yield DirectoryTree("/", id="picker_tree")
            with ItemGrid(min_column_width=15):
                if self.directory:
                    yield Button("Elegir carpeta", id="choose_directory", disabled=True, compact=True)
                yield Button("Cancelar", id="cancel_picker", compact=True)

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        if not self.directory:
            self.dismiss(str(event.path))

    def on_directory_tree_directory_selected(self, event: DirectoryTree.DirectorySelected) -> None:
        if self.directory:
            self.selected_directory = event.path
            self.query_one("#choose_directory", Button).disabled = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "choose_directory" and self.selected_directory is not None:
            self.dismiss(str(self.selected_directory))
        elif event.button.id == "cancel_picker":
            self.dismiss(None)

    def action_cancel_picker(self) -> None:
        self.dismiss(None)


class ConfirmSiteDeletion(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmSiteDeletion { align: center middle; }
    ConfirmSiteDeletion > Vertical {
        width: 90%;
        max-width: 60;
        height: auto;
        padding: 1;
        border: round $error;
        background: $surface;
    }
    ConfirmSiteDeletion ItemGrid Button { width: 100%; min-width: 0; }
    """
    BINDINGS = [("escape", "cancel", "Cancelar")]

    def __init__(self, site: str) -> None:
        super().__init__()
        self.site = site

    def compose(self):
        with Vertical():
            yield Static(f"¿Eliminar la configuración de {self.site}?", markup=False)
            with ItemGrid(min_column_width=14):
                yield Button("Cancelar", id="cancel_site_deletion", compact=True)
                yield Button("Eliminar", id="confirm_site_deletion", variant="error", compact=True)

    def on_mount(self) -> None:
        self.query_one("#cancel_site_deletion").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm_site_deletion")

    def action_cancel(self) -> None:
        self.dismiss(False)


class ConfirmScreen(Screen):
    """Pantalla de confirmacion para acciones destructivas."""

    def __init__(self, message: str, on_confirm, on_cancel):
        super().__init__()
        self.message = message
        self.on_confirm = on_confirm
        self.on_cancel = on_cancel

    def compose(self):
        yield Static(self.message, id="confirm_message")
        with Grid(id="confirm_buttons"):
            yield Button("Si", variant="error", id="btn_yes")
            yield Button("No", variant="primary", id="btn_no")

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "btn_yes":
            self.on_confirm()
            self.dismiss(True)
        else:
            self.on_cancel()
            self.dismiss(False)

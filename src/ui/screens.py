"""
Pantallas adicionales para la interfaz (formularios, resultados).
"""
from pathlib import Path

from textual.containers import Grid, ItemGrid, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Static, Button, DirectoryTree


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
